"""
驾驶负荷感知的注意力仲裁器 (AttentionGatekeeper)：
- 基于 WorldStateBlackboard 的 `cognitive_load` (low / medium / high) 与 `quiet_mode` 进行三级中断仲裁：
  * P0 (高危暗冰/长下坡安全保命): 穿透静默与急弯高负荷，高负荷下强制 <30 字极简口令；
  * P1 (海拔跃升缺氧/连续驾驶疲劳关怀): 遇到急弯高负荷自动挂起进入待播池，俟出弯回落至平稳窗口再温和切入；
  * P2 (景观共鸣/跨天共同记忆接梗破冰): 静默与高负荷下完全抑制，且具备未回应指数退避 (15m -> 30m -> 60m)，绝不喋喋不休。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from ..blackboard import WorldStateBlackboard
from ..config import Settings
from ..memory import MemoryRecallEngine, TimelineService, connect_memory_db
from ..roadbook import RoadbookRepository, evaluate_daylight_and_pass_window, haversine_km
from ..roadbook.trip_manager import OFFLINE_CHINA_GEO_DICT

from .initiative import CRUISE, PROFILES, SCENES, Initiative
from .playback import Playback, when_heard
from .cognition import Cognition, meal_window
from .conversation import OPENING, INVITE

PriorityTier = Literal["P0", "P1", "P2"]


@dataclass
class ProactiveCandidate:
    priority: PriorityTier
    trigger_type: str
    prompt: str
    auto_photo: bool = False
    created_mono: float = 0.0
    on_heard: Callable[[], None] | None = None
    topic: str = ""
    expires: float = 0


def event_position(bb):
    """Freeze the fix before delayed playback or an acknowledgement can move the car."""
    return dict(
        trip_day=bb.trip_day,
        location_name="定位不可用" if bb.gps_unavailable else bb.current_section,
        lat=0 if bb.gps_unavailable else bb.lat,
        lng=0 if bb.gps_unavailable else bb.lng,
        altitude_m=bb.altitude_m, speed_kmh=bb.speed_kmh,
        event_time_override=time.strftime("%Y-%m-%d %H:%M:%S"),
    )


class AttentionGatekeeper:
    def __init__(
        self,
        cfg: Settings,
        blackboard: WorldStateBlackboard,
        roadbook: RoadbookRepository,
        recall_engine: MemoryRecallEngine,
        on_dispatch: Callable[[str, PriorityTier, str, bool], Awaitable[Playback | bool | None]],
        timeline_service: TimelineService | None = None,
        ledger_service: Any | None = None,
        is_moss_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.cfg = cfg
        self.blackboard = blackboard
        self.roadbook = roadbook
        self.recall_engine = recall_engine
        self.on_dispatch = on_dispatch
        self.timeline_service = timeline_service
        self.ledger_service = ledger_service
        self.gps_events_enabled = False
        self._is_moss_fn = is_moss_fn or (lambda: False)
        self.proactivity_level: str = "standard_buddy"

        self.parking = None
        self.companion = None
        self.agent_notice = None
        self.cognition: Cognition | None = None
        self.cognition_busy = lambda: False
        self._scene_ready = asyncio.Event()
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.quiet_listeners: set[str] = set()
        self.input_busy = lambda: False
        self.reset_session()

    def reset_session(self) -> None:
        self.drive_note = None
        self.last_drive_note = None
        self._next_notice = 0
        self.active_offer = None
        self.last_topic_mono = 0.0
        self.last_chat_mono = 0.0
        self._departure_logged = set()
        self.last_user_active_mono: float = time.monotonic()
        self.last_proactive_mono: float = 0.0
        self.awaiting_user_reply_since: float = 0.0
        self.unanswered_p2_streak: int = 0

        self.last_fatigue_alert_min: float = 0.0
        self.quiet_until_mono: float = 0.0
        self._crossed_altitudes: set[int] = set()
        self._triggered_milestones: set[int] = set()
        self._departed_days: set[tuple[str, int]] = set()
        self._alerted_weather_keys: set[str] = set()
        self._alerted_range_anchors: set[str] = set()
        self._alerted_night_pass_keys: set[str] = set()
        self._meal_prompted_slots: set[str] = set()
        self._sunset_prompted_days: set[str] = set()
        self._pending_p1: ProactiveCandidate | None = None
        self._next_story_check = 0.0
        self._next_topic_check = 0.0
        self._last_driving_min = 0.0

        self.initiative = Initiative()
        self._scene_ready.clear()
        self._backoff_until = 0.0
        self._next_cruise = 0.0
        self._speaking_until = 0.0

    def observe_drive(self, kind, now):
        bb = self.blackboard
        if kind in ("bends", "traffic", "fast", "brake"):
            self.drive_note = None
        if (self.proactivity_level == "quiet_guard" or self.quiet_listeners
                or now < self.quiet_until_mono or self.receiving_speech(now)
                or self.last_drive_note is not None and now - self.last_drive_note < 900):
            return
        lines = {
            "brake": (65, 100, "刚才车速降得挺快，你还好吗？"),
            "flow": (5, 50, "刚才走走停停的，这会儿总算顺了点。"),
            "straight": (5, 55, "刚才那段弯挺密的，辛苦啦。"),
        }
        if kind in lines and self.drive_note is None:
            wait, ttl, line = lines[kind]
            self.drive_note = (bb.trip_id, bb.trip_day, bb.gps_source, now, now + wait, now + ttl, kind, line)

    def _drive_candidate(self, mono):
        if not self.drive_note:
            return None
        trip, day, source, start, ready, end, kind, line = self.drive_note
        bb = self.blackboard
        if (mono >= end or (trip, day, source) != (bb.trip_id, bb.trip_day, bb.gps_source)
                or bb.gps_unavailable or self.last_user_active_mono > start or self.last_proactive_mono > start
                or self.unanswered_p2_streak or (kind == "flow" and bb.speed_kmh < 30)):
            self.drive_note = None
            return None
        if mono < ready or bb.speed_kmh < 12 or bb.cognitive_load != "low" or bb.persona_stance == "focused_buddy":
            return None
        def commit():
            self.last_drive_note = mono
            self.drive_note = None
        return ProactiveCandidate("P2", "drive_note", line, created_mono=start, expires=end, on_heard=commit)

    def receiving_speech(self, now):
        return now < self._speaking_until or self.input_busy()

    def voice_onset(self):
        self.drive_note = None
        self._speaking_until = time.monotonic() + 35
        self.initiative.visual = None

    def interrupted(self, now):
        if musing := getattr(self.companion, "musing", None):
            musing.clear()
        state = self.initiative
        state.interrupts.append(now)
        state.events.append((now, "interrupt", "打断"))
        state.response = None
        self.awaiting_user_reply_since = 0
        if len(state.interrupts) == 2 and now - state.interrupts[0] < 600 and self.companion:
            self.companion.quiet_until = max(self.companion.quiet_until, now + 600)
            state.note("多次打断，休息十分钟")

    def mark_user_active(self, now_mono: float | None = None, text: str = "") -> None:
        mono = now_mono if now_mono is not None else time.monotonic()
        self.refresh_unanswered_backoff(mono)
        self._speaking_until = 0
        state = self.initiative
        state.visual = None
        reply, state.response = state.response, None
        if not text or len(text) >= 5:
            state.reserved_until = 0
        state.user(text, mono, bool(reply and 0 <= mono - reply[1] <= 45))
        if re.search("我想听会儿歌|让我听会儿歌|我在听歌|我在听音乐|先听歌|想安静一会", text):
            state.pause(mono, 900, "留时间听歌或休息")
        elif re.search("陪我聊|继续聊|可以说话了|唱完了聊|主动点", text):
            state.pause_until = state.reserved_until = 0
        if self.companion:
            if musing := getattr(self.companion, "musing", None):
                musing.new_turn(text)
            refusal = re.search("别再|不想聊|不感兴趣|别提|换个话题|不想听", text)
            engaged = re.search("继续讲|然后呢|后来呢|再讲|我喜欢|有意思|详细说|为什么|展开说|还有呢", text)
            if reply and 0 <= mono - reply[1] <= 45 and refusal:
                state.reserved_until = mono + 1200
                state.pause(mono, 600, "对方不想聊，暂停主动话题")
            if reply and 0 <= mono - reply[1] <= 45 and (refusal or engaged):
                self.companion.learn(reply[0], -2 if refusal else 1)
            if (self.awaiting_user_reply_since or reply and 0 <= mono - reply[1] <= 45) and not refusal and (engaged or not text):
                self.companion.feedback(True)
        self.last_user_active_mono = mono
        self._next_topic_check = 0.0
        # 车主主动开口或回应，立即重置 P2 未回应指数退避计数！
        self.awaiting_user_reply_since = 0.0
        self.unanswered_p2_streak = 0

    def _effective_last_user_mono(self, mono: float) -> float:
        """兼容离线视频回放与单元测试传入自定义合成单调时钟 (synthetic now_mono)。"""
        return self.last_user_active_mono if self.last_user_active_mono <= mono else 0.0

    def refresh_unanswered_backoff(self, now_mono: float | None = None) -> int:
        mono = now_mono if now_mono is not None else time.monotonic()
        if self._backoff_until and mono >= self._backoff_until:
            self.unanswered_p2_streak = 0
            self._backoff_until = 0
        if self.awaiting_user_reply_since and (self.blackboard.cognitive_load != "low" or self.receiving_speech(mono)):
            self.awaiting_user_reply_since = 0
        if self.awaiting_user_reply_since > 0 and mono >= self.awaiting_user_reply_since:
            if (mono - self.awaiting_user_reply_since) >= 45.0:
                if self.companion:
                    self.companion.feedback(False)
                    self.initiative.reserved_until = mono + 2400
                self._backoff_until = mono + 1200
                self.unanswered_p2_streak = min(3, self.unanswered_p2_streak + 1)
                self.awaiting_user_reply_since = 0.0
        return self.unanswered_p2_streak

    def chat_hold(self, now):
        bb, state = self.blackboard, self.initiative
        if bb.driving.remaining(now):
            return bb.driving.reason
        if now < state.pause_until:
            return state.pause_reason
        return ""

    def can_emit_proactive(
        self,
        priority: PriorityTier,
        now_mono: float | None = None,
        min_gap_sec: float = 35.0,
        kind: str = "",
    ) -> bool:
        """供 Gatekeeper 与 VisionScout 统一仲裁：当前瞬间是否允许向单人主驾发起主动语音。"""
        mono = now_mono if now_mono is not None else time.monotonic()
        self.refresh_unanswered_backoff(mono)
        if priority == "P0":
            return True
        if self.receiving_speech(mono):
            return False
        if self.parking and self.parking.sleeping and kind != "parking_alarm":
            return False
        if priority == "P2" and self.parking and self.parking.suppress_chat:
            return False
        if (self.quiet_listeners or mono < self.quiet_until_mono) and kind != "parking_alarm":
            return False

        eff_user = self._effective_last_user_mono(mono)
        eff_proactive = self.last_proactive_mono if self.last_proactive_mono <= mono else 0.0
        recent_gap = mono - max(eff_user, eff_proactive)

        if priority == "P1":
            if self.blackboard.cognitive_load == "high":
                return False
            return kind == "parking_alarm" or (mono - eff_proactive) >= min(25.0, min_gap_sec)

        # P2 闲聊/风景发现：安静档、中/高驾驶负荷或最小间隔未满时严格静默
        if self.chat_hold(mono) or not self.load_allows(kind) or self.proactivity_level == "quiet_guard" or self.blackboard.gps_unavailable:
            return False
        if self.companion and mono < self.companion.rest_until:
            return False
        state = self.initiative
        if self.airtime_full(mono):
            return False
        scale = (self.companion.pace if self.companion else 1) * state.pace(mono)
        gap = 60 if self.proactivity_level == "lively_bestie" else 100
        if 0 < self.last_chat_mono <= mono and mono - self.last_chat_mono < gap * scale * (1 + self.unanswered_p2_streak):
            return False
        return recent_gap >= min_gap_sec

    def airtime_full(self, now):
        limit = 60 if self.proactivity_level == "lively_bestie" else 40
        return self.initiative.seconds(now) >= limit

    def load_allows(self, kind: str) -> bool:
        bb = self.blackboard
        if kind == "cruise_aside" and (bb.persona_stance == "focused_buddy" or not bb.stable_cruise):
            return False
        return (bb.cognitive_load == "low" and kind != "cruise_aside") or (
            kind in ("road_radio", "cruise_aside") and bb.cognitive_load == "medium"
            and bb.stable_cruise and not bb.gps_unavailable and not bb.is_night_driving
            and (kind != "road_radio" or bb.speed_kmh <= 95)
        )

    def record_external_proactive(
        self,
        priority: PriorityTier,
        now_mono: float | None = None,
        track_unanswered: bool = False,
    ) -> None:
        """当 VisionScout 等外部模块成功发起主动说话时，同步刷新全局主动时钟与未回应退避观察窗。"""
        mono = now_mono if now_mono is not None else time.monotonic()
        self.refresh_unanswered_backoff(mono)
        self.last_proactive_mono = mono
        if priority == "P2":
            self.last_chat_mono = self.last_topic_mono = mono
        if priority == "P2" and track_unanswered and self.awaiting_user_reply_since <= 0.0:
            self.initiative.last_question = mono
            self.awaiting_user_reply_since = mono

    def set_quiet_mode(self, minutes: int, now_mono: float | None = None) -> None:
        if minutes > 0 and (musing := getattr(self.companion, "musing", None)):
            musing.clear()
        mono = now_mono if now_mono is not None else time.monotonic()
        if minutes <= 0:
            self.quiet_until_mono = 0.0
        else:
            self.quiet_until_mono = mono + minutes * 60.0
        if self.parking:
            self.parking.save(True)

    @property
    def quiet_remaining_min(self) -> int:
        rem = self.quiet_until_mono - time.monotonic()
        return max(0, int(round(rem / 60.0))) if rem > 0 else 0

    @property
    def current_p2_cooldown_minutes(self) -> float:
        return self.cooldown_at(time.monotonic())

    def cooldown_at(self, now):
        """按副驾主动度三档缩放 + 未回应指数退避 (最高 60m)。"""
        if self.proactivity_level == "quiet_guard":
            return 9999.0
        base = 8.0 if self.proactivity_level == "lively_bestie" else float(self.cfg.silence_trigger_minutes)
        factor = min(4, 2 ** self.unanswered_p2_streak)
        return min(60.0, base * factor * self.initiative.pace(now) * (self.companion.pace if self.companion else 1))

    # ---------------- 车主口头自定义条件触发器 (event_triggers) ----------------
    def create_custom_trigger(
        self,
        trip_id: str,
        trigger_kind: str,  # delay_minutes | clock_time | near_place | altitude_cross
        remind_message: str,
        delay_minutes: float = 0.0,
        clock_hhmm: str = "",
        target_place: str = "",
        target_lat: float = 0.0,
        target_lng: float = 0.0,
        radius_km: float = 12.0,
        altitude_threshold_m: float = 0.0,
        altitude_direction: str = "above",
        now_epoch: float | None = None,
    ) -> dict[str, Any]:
        ep_now = now_epoch if now_epoch is not None else time.time()
        kind = trigger_kind.strip().lower()
        if kind not in ("delay_minutes", "clock_time", "near_place", "altitude_cross"):
            kind = "delay_minutes"

        fire_epoch = ep_now + max(0.5, float(delay_minutes or 10.0)) * 60.0 if kind == "delay_minutes" else 0.0
        lat_val = float(target_lat or 0.0)
        lng_val = float(target_lng or 0.0)
        place_clean = target_place.strip()
        if kind == "near_place" and place_clean and (lat_val == 0.0 or lng_val == 0.0):
            for k, (d_lat, d_lng, _) in OFFLINE_CHINA_GEO_DICT.items():
                if k == place_clean:
                    lat_val, lng_val = d_lat, d_lng
                    break

        if kind == "delay_minutes":
            label = f"{int(round(delay_minutes or 10))}分钟后提醒"
        elif kind == "clock_time":
            label = f"定时 {clock_hhmm} 提醒"
        elif kind == "near_place":
            label = f"距{place_clean}≤{radius_km:g}km提醒"
        else:
            dir_cn = "低于" if altitude_direction == "below" else "高于"
            label = f"海拔{dir_cn}{int(altitude_threshold_m)}m提醒"

        with connect_memory_db(self.roadbook.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO event_triggers (
                    trip_id, trigger_kind, label, target_place, target_lat, target_lng,
                    radius_km, fire_at_epoch, clock_hhmm, altitude_threshold_m,
                    altitude_direction, remind_message, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (
                    trip_id,
                    kind,
                    label,
                    place_clean,
                    lat_val,
                    lng_val,
                    max(1.0, float(radius_km or 12.0)),
                    fire_epoch,
                    clock_hhmm.strip(),
                    float(altitude_threshold_m or 0.0),
                    "below" if altitude_direction == "below" else "above",
                    remind_message.strip() or label,
                ),
            )
            tid = int(cur.lastrowid or 0)
            conn.commit()
            row = conn.execute("SELECT * FROM event_triggers WHERE id = ?", (tid,)).fetchone()
        return dict(row) if row else {"id": tid, "label": label}

    def list_custom_triggers(self, trip_id: str, include_fired: bool = False) -> list[dict[str, Any]]:
        with connect_memory_db(self.roadbook.db_path) as conn:
            if include_fired:
                rows = conn.execute(
                    "SELECT * FROM event_triggers WHERE trip_id = ? ORDER BY id DESC LIMIT 30",
                    (trip_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM event_triggers WHERE trip_id = ? AND status = 'active' ORDER BY id ASC",
                    (trip_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_custom_trigger(self, trip_id: str, trigger_id: int) -> bool:
        with connect_memory_db(self.roadbook.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM event_triggers WHERE id = ? AND trip_id = ?",
                (int(trigger_id), trip_id),
            )
            conn.commit()
            return (cur.rowcount or 0) > 0

    def _find_due_custom_trigger(self, now_epoch: float | None = None) -> dict[str, Any] | None:
        ep_now = now_epoch if now_epoch is not None else time.time()
        cur_hhmm = self.blackboard.local_time_str or time.strftime("%H:%M")
        active = self.list_custom_triggers(self.blackboard.trip_id, include_fired=False)
        for tr in active:
            kind = tr["trigger_kind"]
            matched = False
            if kind == "delay_minutes" and float(tr["fire_at_epoch"] or 0) > 0 and ep_now >= float(tr["fire_at_epoch"]):
                matched = True
            elif kind == "clock_time" and tr["clock_hhmm"] and cur_hhmm == str(tr["clock_hhmm"]).strip():
                matched = True
            elif kind == "near_place" and not self.blackboard.gps_unavailable:
                t_lat = float(tr["target_lat"] or 0.0)
                t_lng = float(tr["target_lng"] or 0.0)
                rad = float(tr["radius_km"] or 12.0)
                place = str(tr["target_place"] or "")
                if t_lat != 0.0 and t_lng != 0.0:
                    if haversine_km(self.blackboard.lat, self.blackboard.lng, t_lat, t_lng) <= rad:
                        matched = True
                elif place and (
                    place in self.blackboard.current_section or place in self.blackboard.current_place
                    or place in self.blackboard.current_address
                    or (self.blackboard.nearest_milestone and place in str(self.blackboard.nearest_milestone.get("name", "")) and float(self.blackboard.nearest_milestone.get("direct_dist_km", 99)) <= rad)
                ):
                    matched = True
            elif kind == "altitude_cross" and not self.blackboard.gps_unavailable and self.blackboard.altitude_source != "unknown":
                th = float(tr["altitude_threshold_m"] or 0.0)
                if tr["altitude_direction"] == "below" and self.blackboard.altitude_m <= th:
                    matched = True
                elif tr["altitude_direction"] != "below" and self.blackboard.altitude_m >= th:
                    matched = True

            if matched:
                return tr
        return None

    def _visit(self, node_id: int) -> None:
        self.roadbook.mark_milestone_visited(node_id)
        self._triggered_milestones.add(node_id)

    def _fire_custom(self, trigger_id: int) -> None:
        with connect_memory_db(self.roadbook.db_path) as conn:
            conn.execute("UPDATE event_triggers SET status='fired', fired_at=datetime('now','localtime') "
                         "WHERE id=? AND trip_id=?", (trigger_id, self.blackboard.trip_id))
            conn.commit()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _watch_loop(self) -> None:
        await asyncio.sleep(5.0)
        while self._running:
            try:
                await self.evaluate_once()
            except Exception as exc:
                self.initiative.note("本轮跳过 · " + type(exc).__name__)
            try:
                await asyncio.wait_for(self._scene_ready.wait(), timeout=10)
                self._scene_ready.clear()
            except asyncio.TimeoutError:
                pass

    async def evaluate_once(self, now_mono: float | None = None, now_epoch: float | None = None) -> ProactiveCandidate | None:
        mono = now_mono if now_mono is not None else time.monotonic()
        is_quiet = bool(self.quiet_listeners) or mono < self.quiet_until_mono
        load = self.blackboard.cognitive_load

        # 检查上一次 P2 主动搭话是否满 45 秒未获车主回应 -> 计入退避连击
        self.refresh_unanswered_backoff(mono)

        # 基础防刷屏间隔 30 秒（P0 高危安全预警除外）
        eff_user = self._effective_last_user_mono(mono)
        eff_proactive = self.last_proactive_mono if self.last_proactive_mono <= mono else 0.0
        recent_gap = mono - max(eff_user, eff_proactive)

        nearest = self.blackboard.nearest_milestone
        position = event_position(self.blackboard)

        # ==================== 1. P0 / P2 地理围栏评估 ====================
        scenic = None
        if nearest and nearest["id"] not in self._triggered_milestones:
            radius = float(nearest.get("geofence_radius_km") or self.cfg.geofence_radius_km)
            if float(nearest["direct_dist_km"]) <= radius and nearest["category"] in ("pass", "viewpoint", "bridge", "tunnel"):
                is_p0_danger = nearest.get("winter_ice_risk") in ("high", "extreme")
                tips = nearest.get("driving_tips", "")
                no_photo = self.blackboard.no_photo_zone or ("禁拍" in tips) or ("严禁拍照" in tips)

                if is_p0_danger:
                    # P0 安全保命：穿透静默与急弯高负荷！若正在劈弯高负荷，强制 25 字极简领航口令且不分神拍照
                    if self._is_moss_fn():
                        concise_rule = (
                            "驾驶员正处连续急弯高负荷状态，请以 MOSS 第三人称下达25字内极简战术口令：切雪地模式或低挡制动防暗冰，禁止展开！"
                            if load == "high"
                            else "请以 MOSS 第三人称下达2句冷静精准的冬季暗冰与长下坡控速战术指令！"
                        )
                    else:
                        concise_rule = (
                            "车主正在连续急弯高负荷驾驶，请用25字以内极简一句话提醒切雪地模式或低挡控速防暗冰，禁止展开讲故事！"
                            if load == "high"
                            else "请用2句干脆靠谱的旅伴口语提醒前方冬季暗冰与长下坡控速要点！"
                        )
                    cand = ProactiveCandidate(
                        priority="P0",
                        trigger_type="geofence_p0_safety",
                        on_heard=lambda: self._visit(nearest["id"]),
                        prompt=(
                            f"【P0高危路况预警】已进入『{nearest['name']}』({nearest['direct_dist_km']}km，海拔{nearest['altitude_m']}m)。"
                            f"驾驶要点：{tips}。{concise_rule}"
                        ),
                        auto_photo=(not no_photo) and (load != "high"),
                        created_mono=mono,
                    )
                    await self._dispatch(cand, mono)
                    return cand

                # 普通观景台属 P2：仅在非静默、低负荷且冷却满足时触发
                if self.can_emit_proactive("P2", mono) and not self._pending_p1:
                    scenic_tail = (
                        "请以 MOSS 第三人称简述路书地貌，无图时不描述眼前实景，不声称已拍照。"
                        if self._is_moss_fn()
                        else "像旅伴一样随口分享一个路书看点，有图才能描述眼前风光。不提问，不声称已拍照。"
                    )
                    if no_photo:
                        scenic_tail = "此处禁止拍照，只简短介绍路书看点，不要声称已经拍照。"
                    scenic = ProactiveCandidate(
                        priority="P2",
                        trigger_type="geofence_p2_scenic",
                        on_heard=lambda: self._visit(nearest["id"]),
                        prompt=(
                            f"【P2风景共鸣打卡】抵达『{nearest['name']}』附近(海拔{nearest['altitude_m']}m)。"
                            f"看点：{nearest.get('photo_spot_hint') or nearest.get('cultural_story', '')}。{scenic_tail}"
                        ),
                        auto_photo=not no_photo and bool(self.blackboard.live_views),
                        created_mono=mono,
                    )

        # ==================== 1.5 车主自定义条件触发器 (P1 必达提醒) ====================
        parking_event = self.parking.candidate() if self.parking else None
        if parking_event and parking_event.priority == "P1":
            if self.can_emit_proactive("P1", mono, kind=parking_event.trigger_type):
                await self._dispatch(parking_event, mono)
                return parking_event
            return None
        if self.parking and self.parking.sleeping:
            return None
        if self.parking and self.parking.suppress_chat and self._pending_p1 and self._pending_p1.trigger_type == "fatigue_p1_rest":
            self._pending_p1 = None
        if self._pending_p1 and mono - self._pending_p1.created_mono > 300:
            self._pending_p1 = None
        if self._pending_p1:
            if not self.can_emit_proactive("P1", mono):
                return None
            cand = self._pending_p1
            self._pending_p1 = None
            await self._dispatch(cand, mono)
            return cand

        due_custom = self._find_due_custom_trigger(now_epoch=now_epoch)
        if due_custom is not None:
            loc_nm = nearest["name"] if nearest else self.blackboard.current_section
            def commit_custom_user_trigger():
                self._fire_custom(due_custom["id"])
                if self.timeline_service is not None:
                    self.timeline_service.record_event(
                        **position,
                        event_type="proactive_care",
                        title=f"⏰ 触发提醒：{due_custom['label']}",
                        summary=due_custom["remind_message"],
                        now_mono=mono,
                    )
            custom_tail = (
                f"当前位于{loc_nm}(海拔{int(self.blackboard.altitude_m)}m)，请以 MOSS 第三人称精确、冷静地向驾驶员执行该预设提醒通告！"
                if self._is_moss_fn()
                else f"当前位于{loc_nm}(海拔{int(self.blackboard.altitude_m)}m)，请立刻贴心清晰地兑现这条提醒！"
            )
            if self.blackboard.gps_unavailable:
                custom_tail = "请直接播报这条提醒，不附加位置或海拔。"
            cand = ProactiveCandidate(
                priority="P1",
                trigger_type="custom_user_trigger",
                on_heard=commit_custom_user_trigger,
                prompt=(
                    f"【车主预设提醒已触发（{due_custom['label']}）】车主之前设定的提醒内容：『{due_custom['remind_message']}』。{custom_tail}"
                ),
                auto_photo=False,
                created_mono=mono,
            )
            if load == "high" or is_quiet:
                self._pending_p1 = cand
                return None
            await self._dispatch(cand, mono)
            return cand

        if recent_gap < 30.0:
            return None

        alt = float(self.blackboard.altitude_m)
        for threshold in (3500, 4000, 4500, 5000):
            if alt >= threshold and threshold not in self._crossed_altitudes:
                if alt >= threshold + 480:
                    self._crossed_altitudes.add(threshold)
                else:
                    alt_tail = (
                        "请以 MOSS 第三人称结合驾驶员生理基线档案，冷静提醒调整呼吸深度、监测血氧与高原困倦征兆（50字内）。"
                        if self._is_moss_fn()
                        else "请结合车主之前的身体记忆基线，贴心提醒放慢呼吸节奏、留意是否头胀犯困。"
                    )
                    cand = ProactiveCandidate(
                        priority="P1",
                        trigger_type="altitude_p1_care",
                        on_heard=lambda: self._crossed_altitudes.add(threshold),
                        prompt=(
                            f"【P1高海拔关怀】实时海拔已跨过{threshold}米（当前{int(alt)}m，近30分钟爬升+{int(self.blackboard.climb_30m_m)}m）。{alt_tail}"
                        ),
                        auto_photo=False,
                        created_mono=mono,
                    )
                    if load == "high" or is_quiet:
                        self._pending_p1 = cand
                        return None
                    await self._dispatch(cand, mono)
                    return cand

        # ==================== 3.5 P1 剩余续航与无人区补能防抛锚预警 ====================
        if self.ledger_service is not None:
            next_sup_km: float | None = None
            next_sup_name = ""
            if self.blackboard.nearest_gas and self.blackboard.nearest_gas.get("direct_dist_km") is not None:
                next_sup_km = float(self.blackboard.nearest_gas["direct_dist_km"])
                next_sup_name = str(self.blackboard.nearest_gas.get("name") or "前方加油站")
            else:
                sup_node = next(
                    (m for m in self.blackboard.ahead_milestones if m.get("category") in ("supply", "city")),
                    None,
                )
                if sup_node and sup_node.get("direct_dist_km") is not None:
                    next_sup_km = float(sup_node["direct_dist_km"])
                    next_sup_name = str(sup_node.get("name") or "前方补给城镇")

            ledger_sum = self.ledger_service.get_ledger_and_range_summary(
                self.blackboard.trip_id,
                next_supply_km=next_sup_km,
                next_supply_name=next_sup_name,
            )
            r_stat = ledger_sum.get("range_status") or {}
            if r_stat.get("is_alert"):
                anchor_key = f"{self.blackboard.trip_id}:{r_stat.get('anchor_driven_km', 0)}:{int(float(r_stat.get('configured_range_km', 0)))}"
                if anchor_key not in self._alerted_range_anchors:
                    warn_msg = str(r_stat.get("low_range_warning") or "剩余续航偏低，请及时补能。")
                    def commit_fuel_range_p1_alert():
                        self._alerted_range_anchors.add(anchor_key)
                        if self.timeline_service is not None:
                            self.timeline_service.record_event(
                                **position,
                                event_type="proactive_care",
                                title=f"⛽ P1 续航补能预警（剩 {int(r_stat.get('live_remaining_range_km', 0))}km）",
                                summary=warn_msg,
                                now_mono=mono,
                            )
                    fuel_tail = (
                        "请以 MOSS 第三人称立即下达补能风险预警：指令在前方最近补给节点补充能源，严禁在低冗余状态下驶入长距离无人区！"
                        if self._is_moss_fn()
                        else "请立即用靠谱清晰的副驾口吻提醒车主在前方最近加油站/充电站补能，切勿冒险硬闯长距离无人路段！"
                    )
                    cand = ProactiveCandidate(
                        priority="P1",
                        trigger_type="fuel_range_p1_alert",
                        on_heard=commit_fuel_range_p1_alert,
                        prompt=f"【P1防抛锚续航预警】{warn_msg} {fuel_tail}",
                        auto_photo=False,
                        created_mono=mono,
                    )
                    if load == "high" or is_quiet:
                        self._pending_p1 = cand
                        return None
                    await self._dispatch(cand, mono)
                    return cand

        # ==================== 3.8 P1 冬季单人「禁摸黑翻 4000m 垭口 / 天黑前落脚县城」时间窗护航 ====================
        cur_hhmm = self.blackboard.local_time_str or time.strftime("%H:%M")
        dl_win = self.blackboard.daylight_window
        if not self.blackboard.gps_unavailable and (not dl_win or (dl_win.get("solar") or {}).get("now_hhmm") != cur_hhmm):
            r_ctx_dl = self.roadbook.get_route_context(
                self.blackboard.lat,
                self.blackboard.lng,
                self.blackboard.altitude_m,
                now_hhmm=cur_hhmm,
            )
            dl_win = r_ctx_dl.get("daylight_window") or {}
            self.blackboard.daylight_window = dl_win

        if self.blackboard.speed_kmh >= 8.0 and dl_win.get("should_voice_warn"):
            key_target = (dl_win.get("next_high_pass") or dl_win.get("next_town") or {}).get("name", "ahead")
            np_key = f"{self.blackboard.trip_id}:D{self.blackboard.trip_day}:{dl_win.get('status')}:{key_target}"
            if np_key not in self._alerted_night_pass_keys:
                is_pass_danger = dl_win.get("status") == "danger_night_pass"
                ev_title = (
                    f"🚨 禁夜翻垭口预警：{key_target}"
                    if is_pass_danger
                    else f"🌇 天黑前赶镇提醒：{key_target}"
                )
                advice_txt = str(dl_win.get("advice") or "")
                def commit_winter_night_pass_p1_guard():
                    self._alerted_night_pass_keys.add(np_key)
                    if self.timeline_service is not None:
                        self.timeline_service.record_event(
                            **position,
                            event_type="proactive_care",
                            title=ev_title,
                            summary=advice_txt,
                            now_mono=mono,
                        )
                night_tail = (
                    "请以 MOSS 第三人称精确通报当地真实日落时刻、前方垭口/城镇预计到达时刻及最优宿营方案，基于安全概率严令禁止单车夜间硬闯暗冰山路！"
                    if self._is_moss_fn()
                    else "请用坚决又温暖的副驾口吻把当地真实日落时刻、前方过垭口/到镇预计时刻和推荐落脚方案清晰告诉车主，劝他绝不摸黑硬闯暗冰山路！"
                )
                cand = ProactiveCandidate(
                    priority="P1",
                    trigger_type="winter_night_pass_p1_guard",
                    on_heard=commit_winter_night_pass_p1_guard,
                    prompt=f"【P1冬季天光与禁夜翻护航】{advice_txt} {night_tail}",
                    auto_photo=False,
                    created_mono=mono,
                )
                if load == "high" or is_quiet:
                    self._pending_p1 = cand
                    return None
                await self._dispatch(cand, mono)
                return cand

        # ==================== 4. P1 连续驾驶疲劳劝休 ====================
        driving_min = float(self.blackboard.continuous_driving_min)
        if driving_min < self._last_driving_min:
            self.last_fatigue_alert_min = 0
        self._last_driving_min = driving_min
        fatigue_limit = 45.0 if self.blackboard.is_night_driving else float(self.cfg.fatigue_driving_minutes)
        if (not self.parking or not self.parking.suppress_chat) and (driving_min - self.last_fatigue_alert_min) >= fatigue_limit:
            ahead_spot = self.blackboard.ahead_milestones[0]["name"] if self.blackboard.ahead_milestones else "前方安全观景台"
            fatigue_prompt = (
                f"【P1疲劳护航】碳基驾驶员已连续操控{int(driving_min)}分钟，神经反应延迟风险上升。"
                f"请以 MOSS 第三人称指令驾驶员在前方『{ahead_spot}』或安全停靠区休整5分钟并补充水分与氧气！"
                if self._is_moss_fn()
                else f"【P1疲劳护航】车主已连续开了{int(driving_min)}分钟！"
                f"请像老朋友一样劝他在前面『{ahead_spot}』或安全港湾停5分钟伸个懒腰、喝口热水吸两口氧。"
            )
            cand = ProactiveCandidate(
                priority="P1",
                trigger_type="fatigue_p1_rest",
                on_heard=lambda: setattr(self, "last_fatigue_alert_min", driving_min),
                prompt=fatigue_prompt,
                auto_photo=False,
                created_mono=mono,
            )
            if load == "high" or is_quiet:
                self._pending_p1 = cand
                return None
            await self._dispatch(cand, mono)
            return cand

        # ==================== 4.5 通用环境节律触发器 (早安发车 / 天气突变 / 饭点补给 / 日落光线) ====================
        day_key = (self.blackboard.trip_id, int(self.blackboard.trip_day))
        loc_nm = nearest["name"] if nearest else self.blackboard.current_section

        wx = self.blackboard.prefetched_brief or ""
        local = self.blackboard.local_weather
        hazards = r"雪|冰雹|大雾|暴雨|大雨|冻雨|雷暴|(?:[89]|1[0-7])级"
        local_risk = re.search(hazards, local)
        if local_risk:
            wx = local
        if wx and re.search(hazards, wx):
            wx_sig = (f"{day_key}:local:{local_risk[0]}" if local_risk
                      else f"{self.blackboard.trip_id}:{wx[:32]}")
            if wx_sig not in self._alerted_weather_keys:
                wx_tail = (
                    "请以 MOSS 第三人称发布简明气象风险通告，指令驾驶员提前做好控速、灯光与防滑准备！"
                    if self._is_moss_fn()
                    else "请简明提醒车主提前做好控速、灯光或防滑准备！"
                )
                cand = ProactiveCandidate(
                    priority="P1",
                    trigger_type="ahead_weather_alert",
                    on_heard=lambda: self._alerted_weather_keys.add(wx_sig),
                    prompt=f"【P1天气提醒】{'所在地实况' if wx == local else '前方天气'}：『{wx}』。{wx_tail}",
                    auto_photo=False,
                    created_mono=mono,
                )
                if load == "high" or is_quiet:
                    self._pending_p1 = cand
                    return None
                await self._dispatch(cand, mono)
                return cand

        # ==================== 5. P2 饭点补给 / 日落黄金光线 / 沉默破冰 ====================
        if parking_event and self.can_emit_proactive("P2", mono):
            await self._dispatch(parking_event, mono)
            return parking_event
        if self.parking and self.parking.suppress_chat:
            return None
        if self.chat_hold(mono):
            if self.initiative.visual:
                self.initiative.note("驾驶状态变化，取消窗外话题")
                self.initiative.visual = None
            return None
        pool = [scenic] if scenic else []
        note = self._drive_candidate(mono)
        if note:
            pool.append(note)
        visual = self.initiative.visual
        if visual:
            scene, receipt, trip, day, section = visual
            bb = self.blackboard
            if (mono >= receipt.deadline or bb.gps_unavailable or bb.no_photo_zone or
                    (bb.trip_id, bb.trip_day, bb.current_section) != (trip, day, section)):
                self.initiative.visual = None
                self.initiative.note("窗外发现已过期或路段改变，取消播报")
            else:
                pool.append(scene)

        # (a) 每日首次起步发车早安简报 (车速 >= 12km/h)
        if self.blackboard.speed_kmh >= 12.0 and day_key not in self._departed_days:
            if self.timeline_service is not None and day_key not in self._departure_logged:
                self._departure_logged.add(day_key)
                dep_summary = (
                    f"从 {loc_nm} 启程，自由巡航随心驾驶（无固定目的地）"
                    if self.blackboard.is_cruise_mode
                    else f"从 {loc_nm} 启程驶向 {self.blackboard.destination_name}（距终点 {int(self.blackboard.dist_to_lhasa_km)}km）"
                )
                if self.blackboard.off_route:
                    dep_summary = "已出发，当前位置在规划路线外，剩余里程未知。"
                self.timeline_service.record_event(
                    **position,
                    event_type="departure",
                    title=f"🚗 Day {self.blackboard.trip_day} 正式起步发车",
                    summary=dep_summary,
                    now_mono=mono,
                )
            if self.can_emit_proactive("P2", mono) and driving_min <= 5 and mono - eff_user < 300:
                is_cruise = self.blackboard.is_cruise_mode
                line = "出发啦，今天咱们走到哪儿算哪儿。"
                if self._is_moss_fn():
                    line = "驾驶员，MOSS 已就位。"
                elif self.blackboard.off_route:
                    line = "咱们出发了，我陪你慢慢走。"
                elif is_cruise and not self.blackboard.temporary_stop and self.parking:
                    line = self.parking.departure_line() or line
                elif not is_cruise and self.blackboard.destination_name and self.blackboard.dist_to_lhasa_km > 0:
                    line = f"出发啦，按路书到{self.blackboard.destination_name}还有约{round(self.blackboard.dist_to_lhasa_km)}公里。"
                cand = ProactiveCandidate(
                    priority="P2",
                    trigger_type="morning_departure_brief",
                    on_heard=lambda: self._departed_days.add(day_key),
                    prompt=line,
                    auto_photo=False,
                    created_mono=mono,
                )
                pool.append(cand)

        if self.companion and self.companion.radio and self.can_emit_proactive("P2", mono, kind="road_radio"):
            radio = self.companion.broadcast(self.blackboard, mono)
            if radio:
                await self._dispatch(radio, mono)
                return radio

        if self.cognition:
            self.cognition.refresh(self.blackboard, mono)
        effective_silence_min = (mono - max(eff_user, self.last_topic_mono)) / 60.0
        musing = getattr(self.companion, "musing", None)
        personal = musing and not self._is_moss_fn() and musing.persona()
        if self.blackboard.cognitive_load == "medium" and self.can_emit_proactive("P2", mono, kind="cruise_aside"):
            if personal:
                return None
            return await self._cruise(mono, effective_silence_min)
        if not self.can_emit_proactive("P2", mono):
            return None

        hhmm = self.blackboard.local_time_str or time.strftime("%H:%M")
        meal_slot = meal_window(self.blackboard)
        if (self.agent_notice and mono >= self._next_notice and not self.cognition_busy()
                and not (self.companion and (self.companion.radio or self.companion.game))):
            self._next_notice = mono + 15
            notice = await self.agent_notice()
            if notice:
                line, heard = notice
                pool.append(ProactiveCandidate("P2", "agent_result", line, created_mono=mono, on_heard=heard))
        engine = self.cognition
        if engine and not self.cognition_busy() and not (self.companion and (self.companion.radio or self.companion.game)):
            offer = engine.select(self.blackboard, mono, self.unanswered_p2_streak)
            if offer and (not offer.slot or offer.slot not in self._meal_prompted_slots):
                self.active_offer = offer

                def confirm_offer():
                    if self.cognition is engine:
                        engine.confirm(offer, time.monotonic() if now_mono is None else mono)
                        if offer.slot:
                            self._meal_prompted_slots.add(offer.slot)

                cand = ProactiveCandidate("P2", "cognition_offer", offer.line, created_mono=mono, on_heard=confirm_offer)
                cand.topic = offer.topic
                pool.append(cand)
            if not pool and engine.pending and not engine.pending.done():
                return None

        if (meal_slot and meal_slot not in self._meal_prompted_slots and self.blackboard.speed_kmh > 10.0
                and not (engine and engine.owns_meal(meal_slot))):
            town_node = next(
                (
                    m
                    for m in self.blackboard.ahead_milestones
                    if m.get("category") in ("city", "town", "supply") and float(m.get("direct_dist_km", 99)) <= 38.0
                ),
                None,
            )
            nearby_meal = self.blackboard.nearby.get("nearest_meal")
            if town_node or nearby_meal:
                meal_cn = "午饭" if "lunch" in meal_slot else "晚饭"
                if nearby_meal and not town_node:
                    meal_prompt = (
                        f"【饭点提醒】附近直线约{nearby_meal['direct_dist_km']}公里有餐饮地点。"
                        f"问一句要不要找地方吃{meal_cn}，方向、营业情况与车程未知，不指路。"
                    )
                else:
                    meal_prompt = (
                        f"【能量补给窗口】当前时刻{hhmm}，前方{town_node['direct_dist_km']}km抵达补给节点『{town_node['name']}』。"
                        f"请以 MOSS 第三人称冷静询问驾驶员是否在该节点停靠补充碳基热量与车辆物资。"
                        if self._is_moss_fn()
                        else f"【饭点补给贴心询问】现在是{hhmm}到了{meal_cn}点，前方{town_node['direct_dist_km']}km就是『{town_node['name']}』。"
                        f"请自然问一句车主要不要在前面{town_node['name']}歇脚吃口热乎{meal_cn}顺便补给！"
                    )
                cand = ProactiveCandidate(
                    priority="P2",
                    trigger_type="mealtime_town_prompt",
                    on_heard=lambda: self._meal_prompted_slots.add(meal_slot),
                    prompt=meal_prompt,
                    auto_photo=False,
                    created_mono=mono,
                )
                pool.append(cand)

        sunset_key = f"{self.blackboard.trip_id}:D{self.blackboard.trip_day}"
        dl_solar = (self.blackboard.daylight_window or {}).get("solar") or {}
        if (dl_solar.get("phase") == "golden_hour" and dl_solar.get("sunset_hhmm")
                and sunset_key not in self._sunset_prompted_days and self.blackboard.speed_kmh > 10.0):
            cand = ProactiveCandidate(
                priority="P2",
                trigger_type="sunset_golden_hour",
                on_heard=lambda: self._sunset_prompted_days.add(sunset_key),
                prompt=f"按当地时间算，今天大约{dl_solar['sunset_hhmm']}日落。",
                auto_photo=False,
                created_mono=mono,
            )
            pool.append(cand)

        if self.companion and mono >= self.companion.game_until:
            self.companion.game = None
        if self.companion and (self.companion.radio or self.companion.game):
            return await self._choose(pool, mono, effective_silence_min)
        if (self.companion and not self._is_moss_fn() and self.blackboard.speed_kmh > 15
                and effective_silence_min >= 6 * self.companion.pace and not self.unanswered_p2_streak
                and self.initiative.pace(mono) <= 1):
            planner = self.companion.returns
            last = self.initiative.last_question
            idea = planner.pick(self.blackboard, mono, not last or mono - last >= 1200, unfinished_only=bool(personal))
            if (personal and not pool and not musing.dispatched and effective_silence_min >= 8
                    and (thought := musing.candidate(self.blackboard, mono))):
                day = self.blackboard.trip_day
                pool.append(ProactiveCandidate("P2", "personal_thought", thought.line, created_mono=mono,
                                               topic=thought.topic, expires=mono + 10,
                                               on_heard=lambda: musing.confirm(thought.line, day, mono)))
            elif idea:
                topic, word, line, _ = idea
                day = self.blackboard.trip_day
                pool.append(ProactiveCandidate("P2", "conversation_return", line, created_mono=mono,
                                               topic=topic, on_heard=lambda: planner.heard(day, word)))
        if (self.companion and self.blackboard.speed_kmh > 15 and mono >= self._next_story_check
                and effective_silence_min >= 4 * self.initiative.pace(mono)):
            self._next_story_check = mono + 60
            story = self.companion.offer(self.blackboard, mono, skip_snow=bool(engine and "snow" in engine.items))
            if story and (not personal or story.trigger_type == "travel_story") and (story.trigger_type == "travel_story" or effective_silence_min < self.cooldown_at(mono)):
                pool.append(story)
        if personal:
            return await self._choose(pool, mono, effective_silence_min)
        if self.blackboard.speed_kmh > 15.0 and effective_silence_min >= self.cooldown_at(mono):
            if mono < self._next_topic_check:
                return await self._choose(pool, mono, effective_silence_min)
            recall = self.recall_engine.recall_for_turn(
                user_text="",
                current_day=self.blackboard.trip_day,
                current_alt_m=alt,
                current_section=self.blackboard.current_section,
                is_proactive_icebreak=True,
            )
            jokes = recall.get("inside_jokes") or []
            if self.companion and not self._is_moss_fn():
                cand = self.companion.icebreak(
                    self.blackboard.trip_day, mono, self.unanswered_p2_streak, jokes,
                    context=self.blackboard.current_section if not self.blackboard.off_route else "",
                    ask=not self.initiative.last_question or mono - self.initiative.last_question >= 1200,
                )
                if cand is not None:
                    pool.append(cand)
                else:
                    self._next_topic_check = mono + 300
                return await self._choose(pool, mono, effective_silence_min)
            if self._is_moss_fn():
                hook_hint = (
                    f"可顺带调取此前航行日志档案（{jokes[0]['content']}）做客观呼应，"
                    if jokes
                    else ""
                )
                tail_rule = (
                    "驾驶员正专注控车未作回应，请以 MOSS 第三人称输出1~2句平直沉稳的伴航通告（45字内），简报当前海拔或前方节点，严禁抛出问句！"
                    if self.unanswered_p2_streak >= 1
                    else "请以 MOSS 第三人称结合当前路段地质/航行数据做一句带550W克制冷幽默的观察陈述（55字内），维持驾驶员大脑皮层活跃度！"
                )
            else:
                hook_hint = (
                    f"可以顺嘴轻轻呼应一下咱们的共同梗（{jokes[0]['content']}）或前两天的经历，"
                    if jokes
                    else ""
                )
                tail_rule = (
                    "车主刚才专注开车没接话，这次请只用1~2句松弛温暖的陪伴感叹（45字内）聊聊当前海拔或前方不远的歇脚点，绝对不要抛问句强行索要回答！"
                    if self.unanswered_p2_streak >= 1
                    else "抛一个跟当前真实路段有关的轻松二选一问题（60字内），让旅途轻松一些！"
                )
            cand = ProactiveCandidate(
                priority="P2",
                trigger_type="silence_p2_icebreak",
                prompt=(
                    f"【P2旅伴沉默破冰】车主在{self.blackboard.current_section}平直路段开了{int(effective_silence_min)}分钟没说话。"
                    f"{hook_hint}{tail_rule}"
                ),
                auto_photo=False,
                created_mono=mono,
            )
            pool.append(cand)
        return await self._choose(pool, mono, effective_silence_min)

    def queue_scene(self, kind, prompt, now, *, captured=None, lifetime=15):
        bb = self.blackboard
        if kind not in SCENES or not self.can_emit_proactive("P2", now) or bb.no_photo_zone:
            return False
        capture = now if captured is None else captured
        if now >= capture + lifetime:
            self.initiative.note("画面过期，取消播报")
            return False
        receipt = Playback(kind, "P2", capture + lifetime)
        scene = ProactiveCandidate("P2", kind, prompt, created_mono=capture, expires=capture + lifetime)
        self._scene_ready.set()
        self.initiative.visual = (scene, receipt, bb.trip_id, bb.trip_day, bb.current_section)
        return receipt

    async def _cruise(self, mono, silence):
        buddy = self.companion
        if (not buddy or buddy.radio or buddy.game or mono < self._next_cruise
                or self.blackboard.driver_mood_hint in ("tired", "mild_ams")):
            return None
        # Accelerate only the simulator's initial wait. The stability test runs in real time.
        wait = 1 if self.blackboard.gps_source == "mock_g318" else min(10, self.cooldown_at(mono))
        if silence < wait:
            return None
        day = self.blackboard.trip_day
        index = int(buddy.get(day, "setting", "cruise") or 0)
        if index >= (2 if buddy.preference == "少聊" else 5):
            return None

        def confirm():
            self._next_cruise = mono + max(720, self.cooldown_at(mono) * 60)
            buddy.save(day, "setting", "cruise", str(index + 1))
            if idea:
                buddy.returns.heard(day, idea[1])
            elif anchor:
                buddy.save(day, "cruise_anchor", anchor, "1")

        idea = None if self._is_moss_fn() else buddy.returns.pick(self.blackboard, mono, False)
        anchor = ""
        if idea:
            line = idea[3]
        else:
            bb = self.blackboard
            # Never fill a time slot just because the timer elapsed.
            minutes = bb.continuous_driving_min
            if 60 <= minutes < 65 and not buddy.get(day, "cruise_anchor", "hour"):
                anchor = "hour"
                line = "不知不觉，咱们已经连续开了一个小时。"
            elif index == 0:
                line = CRUISE[(day - 1) % len(CRUISE)]
            else:
                self._next_cruise = mono + 60
                self.initiative.note("平稳巡航，没有新的话题")
                return None
        candidate = ProactiveCandidate("P2", "cruise_aside", line, created_mono=mono, on_heard=confirm)
        if idea:
            candidate.topic = idea[0]
        return await self._choose([candidate], mono, silence)

    async def _choose(self, pool, mono, silence):
        state = self.initiative
        visual = state.visual
        # An observed scene can recall a wish, but cannot prove it was fulfilled.
        snow = next((c for c in pool if c.trigger_type == "cognition_offer" and c.topic == "snow"), None)
        scene = next((c for c in pool if c.trigger_type in SCENES), None)
        detail = scene.prompt.partition("亲眼看到：『")[2].partition("』")[0] if scene else ""
        if scene and snow and re.search("雪山|日照金山", detail) and not re.search("没|未|无|不|疑似", detail):
            scene.prompt += "你记得车主提过想看雪山。自然接上这句话，不推断已实现愿望，不提问。"
            scene.topic = "snow"
            pool.remove(snow)
        winner = state.choose(pool, self.companion, mono, silence)
        if not winner:
            return None
        if winner is scene and visual:
            self.initiative.visual = None
            receipt = visual[1]

            def confirm_scene():
                for callback in receipt.callbacks:
                    callback()
                if snow and scene.topic == "snow" and snow.on_heard:
                    snow.on_heard()
                    if self.cognition:
                        self.cognition.followup = None

            winner.on_heard = confirm_scene
        if winner.trigger_type in SCENES:
            winner.prompt += "用刚才看到的口吻回顾，别断言景物仍在眼前。"
            winner.prompt += "只说一两句，不要求看向窗外，不提问，不索要回应。"
            landmark = next((c for c in pool if c.trigger_type == "geofence_p2_scenic"), None)
            if landmark and self.blackboard.nearest_milestone:
                name = self.blackboard.nearest_milestone["name"]
                winner.prompt += f"路书地标『{name}』就在附近，可顺带提到，不能断定画面中的物体就是它。"
                heard = winner.on_heard

                def merge_landmark():
                    if heard:
                        heard()
                    if landmark.on_heard:
                        landmark.on_heard()

                winner.on_heard = merge_landmark
        await self._dispatch(winner, mono)
        return winner

    def diagnostics(self):
        bb, state = self.blackboard, self.initiative
        now = time.monotonic()
        if self.chat_hold(now):
            reason = self.chat_hold(now)
        elif self.airtime_full(now):
            reason = "最近播报较多，暂缓打扰"
        elif self.receiving_speech(now):
            reason = "正在收音或识别"
        elif self.proactivity_level == "quiet_guard" or self.quiet_listeners or self.quiet_until_mono > now:
            reason = "安静模式"
        elif self.parking and self.parking.suppress_chat:
            reason = "驻车保护或定位过期"
        elif bb.gps_unavailable:
            reason = "等待定位恢复"
        elif self.companion and now < self.companion.rest_until:
            reason = "暂缓打扰"
        elif bb.cognitive_load != "low":
            reason = "稳定巡航，仅限短句" if bb.stable_cruise else "驾驶负荷限制"
        elif self.cognition_busy():
            reason = "正在对话"
        elif not self.can_emit_proactive("P2", now):
            reason = "等待发言间隔"
        else:
            reason = "等待合适话题"
        events = [(t, kind, label) for t, kind, label in state.events if 0 <= now - t <= 3600]
        planner = self.companion.returns if self.companion else None
        return {"prepared": len([row for row in planner.prepared if row[0] == bb.trip_day and row[3] > now]) if planner else 0,
                "driving": bb.driving.label, "live_views": bb.live_views,
                "hold_seconds": max(bb.driving.remaining(now), 0, round(state.pause_until - now)),
                "hour": {key: sum(k == key for _, k, _ in events) for key in ("heard", "reply", "interrupt")},
                "timeline": [{"ago": round(now - t), "label": label} for t, _, label in reversed(events[-6:])],
                "reason": reason, "silence": round((now - max(self.last_topic_mono, self.last_user_active_mono))/60, 1),
                "cooldown": round(self.cooldown_at(now), 1), "missed": self.unanswered_p2_streak,
                "airtime": round(state.seconds(now), 1), "pace": state.pace(now),
                "last_question_sec": round(now - state.last_question) if state.last_question else None,
                "last_exchange_sec": round(now - state.last_exchange) if state.last_exchange else None,
                "ranking": state.ranking, "recent": list(state.history),
                "interests": self.companion.topic_scores if self.companion else {}}

    async def _dispatch(self, cand: ProactiveCandidate, now_mono: float) -> None:
        session = self.companion
        if not self.can_emit_proactive(cand.priority, now_mono, kind=cand.trigger_type):
            if cand.priority == "P1":
                self._pending_p1 = cand
            return
        asks = cand.trigger_type in ("mealtime_town_prompt", "cognition_offer") or (
            cand.trigger_type == "silence_p2_icebreak" and not self.unanswered_p2_streak and not self._is_moss_fn()
        )
        if cand.trigger_type in ("cognition_offer", "conversation_return", "drive_note"):
            asks = "？" in cand.prompt or "?" in cand.prompt
        if cand.prompt.startswith(OPENING):
            asks = cand.prompt.endswith(INVITE)
        if cand.trigger_type == "personal_thought":
            # One try per association. A dropped utterance is never a heard memory.
            session.musing.dispatched = True
        result = await self.on_dispatch(cand.trigger_type, cand.priority, cand.prompt, cand.auto_photo)
        if result is False:
            self.initiative.note("暂未播出 · 对话忙或 HUD 离线")
        if cand.trigger_type == "custom_user_trigger":
            self._pending_p1 = cand
        if isinstance(result, Playback):
            result.asks = asks
            if cand.trigger_type == "silence_p2_icebreak":
                self._next_topic_check = now_mono + 300
            if (cand.trigger_type in SCENES or cand.trigger_type in ("drive_note", "personal_thought")) and cand.expires:
                result.start_before = cand.expires
                result.section = self.blackboard.current_section
                result.deadline = min(result.deadline, cand.expires + 15)

        def commit():
            if self.companion is not session:
                return
            heard = time.monotonic() if isinstance(result, Playback) else now_mono
            self.record_external_proactive(cand.priority, heard, asks and not isinstance(result, Playback))
            if cand.trigger_type in PROFILES:
                self.initiative.heard(cand, heard)
            if self._pending_p1 is cand:
                self._pending_p1 = None
            if cand.on_heard:
                cand.on_heard()
            if self.parking:
                self.parking.save(True)

        when_heard(result, commit)

    async def trigger_demo_event(self, kind: str) -> None:
        """供桌面仿真台一键体验 P0 险段预警 / P1 疲劳关怀 / P2 共同记忆接梗破冰。"""
        mono = time.monotonic()
        ahead = (
            self.blackboard.ahead_milestones[0]
            if self.blackboard.ahead_milestones
            else (self.blackboard.nearest_milestone or {"name": "折多山垭口", "altitude_m": 4298, "driving_tips": "背阴弯道防暗冰"})
        )
        moss = self._is_moss_fn()
        if kind == "geofence":
            tips = ahead.get("driving_tips", "")
            no_photo = ("禁拍" in tips) or ("严禁拍照" in tips)
            tail = "请以 MOSS 第三人称下达冷静精准的战术预警！" if moss else "请主动提醒车主！"
            await self._dispatch(
                ProactiveCandidate(
                    priority="P0",
                    trigger_type="geofence_p0_safety",
                    prompt=(
                        f"【P0地标围栏预警】前方即将抵达『{ahead['name']}』(海拔{ahead['altitude_m']}m)。"
                        f"驾驶要点：{tips}。故事：{ahead.get('cultural_story', '')}。{tail}"
                    ),
                    auto_photo=not no_photo,
                    created_mono=mono,
                ),
                mono,
            )
        elif kind == "fatigue":
            fat_p = (
                f"【P1连续驾驶满90分钟】当前海拔{int(self.blackboard.altitude_m)}米，请以 MOSS 第三人称指令驾驶员在前方『{ahead['name']}』安全区停靠休整5分钟并补氧！"
                if moss
                else f"【P1连续驾驶满90分钟】当前海拔{int(self.blackboard.altitude_m)}米，请劝车主在前方『{ahead['name']}』安全区停车吸氧活动5分钟！"
            )
            await self._dispatch(
                ProactiveCandidate(
                    priority="P1",
                    trigger_type="fatigue_p1_rest",
                    prompt=fat_p,
                    auto_photo=False,
                    created_mono=mono,
                ),
                mono,
            )
        elif kind == "night_pass":
            sim_ctx = self.roadbook.get_route_context(
                self.blackboard.lat,
                self.blackboard.lng,
                self.blackboard.altitude_m,
                now_hhmm="17:15",
            )
            dl_demo = sim_ctx.get("daylight_window") or evaluate_daylight_and_pass_window(
                lat=self.blackboard.lat,
                lng=self.blackboard.lng,
                current_alt_m=self.blackboard.altitude_m,
                nearest_node=self.blackboard.nearest_milestone,
                ahead_nodes=self.blackboard.ahead_milestones,
                now_hhmm="17:15",
            )
            np_tail = (
                "请以 MOSS 第三人称精确通报当地真实日落时刻、前方垭口/城镇预计到达时刻及宿营方案，严令禁止单车夜翻暗冰垭口！"
                if moss
                else "请清晰报出当地真实日落时间、前方垭口/县城预计到达时刻以及今晚最佳落脚建议！"
            )
            await self._dispatch(
                ProactiveCandidate(
                    priority="P1",
                    trigger_type="winter_night_pass_p1_guard",
                    prompt=f"【傍晚17:15天光与禁夜翻推演】{dl_demo.get('advice', '')} {np_tail}",
                    auto_photo=False,
                    created_mono=mono,
                ),
                mono,
            )
        else:
            ice_p = (
                f"【P2伴航冷幽默破冰】驾驶员在{self.blackboard.current_section}已静默巡航许久，请以 MOSS 第三人称结合航行日志或路段背景做一句带《流浪地球》550W克制冷幽默的观察陈述维持其皮层清醒！"
                if moss
                else f"【P2旅伴接梗破冰】车主在{self.blackboard.current_section}开了一阵没说话，请结合你们之前的共同旅途记忆或专属梗，抛个与当前旅程相关的二选一互动帮他提神！"
            )
            await self._dispatch(
                ProactiveCandidate(
                    priority="P2",
                    trigger_type="silence_p2_icebreak",
                    prompt=ice_p,
                    auto_photo=False,
                    created_mono=mono,
                ),
                mono,
            )
