"""Trip-local parking and resumption. Wall clock is used only for persisted timestamps."""

import json
import re
import sqlite3
import time
from dataclasses import asdict, dataclass, field

from ..memory.trip_state import connect_memory_db
from ..roadbook import haversine_km
from ..roadbook.daily_memory import DailyMemory, period
from .gatekeeper import ProactiveCandidate

LABELS = {
    "driving": "行驶中",
    "brief": "短停",
    "visit": "临时停留",
    "extended": "休息停留",
    "long": "长时停留",
    "overnight": "过夜停留",
    "resume": "重新出发",
    "unknown": "等待定位",
}
REASONS = {
    "fuel": "补能",
    "meal": "用餐",
    "scenic": "观景",
    "rest": "休息",
    "hotel": "住宿",
    "service": "服务区",
    "traffic": "拥堵",
    "other": "停车",
}
INTENTS = (
    ("traffic", "堵车|堵住了|等红灯|排队"),
    ("hotel", "今天就住|今晚住|住酒店|过夜|今天就到这"),
    ("fuel", "去加油|去充电|去加个油|在加油"),
    ("meal", "去吃|去用餐|吃饭去了|下车吃"),
    ("scenic", "去拍|去景区|去逛|下车拍|去看风景|去看日落"),
    ("rest", "睡一|睡个|睡会|睡半小时|午休|休息|小睡|眯一|睡[一二两三四五六七八九十0-9]+分钟"),
    ("service", "在服务区歇|到服务区了"),
    ("other", "下车|上厕所|记住停车|记一下停车|记住车位|帮我守车"),
)


def infer_place(node):
    if not node or float(node.get("direct_dist_km", 99)) > 0.25:
        return "other"
    name = node.get("name", "")
    for reason, pattern in (
        ("fuel", "加油站|充电站"),
        ("hotel", "酒店|旅馆|民宿"),
        ("meal", "饭店|餐馆|餐厅"),
        ("service", "服务区"),
        ("scenic", "观景台|景区|公园"),
    ):
        if re.search(pattern, name):
            return reason
    return {"gas": "fuel", "hotel": "hotel", "viewpoint": "scenic"}.get(node.get("category"), "other")


def distance(a, b):
    return round(1000 * haversine_km(a[0], a[1], b[0], b[1]))


@dataclass
class Visit:
    start: float
    day: int
    point: list[float]
    place: str
    reason: str
    explicit: bool = False
    logged: bool = False
    reset: bool = False
    alarm: float = 0
    resting: bool = False
    returned: bool = False
    sunset: bool = False
    photo_off: bool = False
    pictures: int = 0
    highlight: int = 0
    best_score: float = -1
    uncertain: bool = False
    confirmed_rest_sec: float = 0
    event_id: int = 0
    address: str = ""


@dataclass
class Record:
    visit: Visit | None = None
    drive: float = 0
    last: float = 0
    point: list[float] = field(default_factory=list)
    last_spot: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    last_departure: int = 0
    last_brief: int = 0
    fatigue_at: float = 0
    last_speech: float = 0
    quiet_until: float = 0
    welcome: str = ""
    welcome_until: float = 0
    revisit_day: str = ""
    revisit_line: bool = False
    source: str = ""


class ParkingStateManager:
    def __init__(self, cfg, companion, timeline, gate, now=None):
        self.cfg, self.notes, self.timeline, self.gate = cfg, companion, timeline, gate
        self.trip = companion.trip
        self.state = Record()
        self.daily = DailyMemory()
        self.daily_key = None
        self.daily_revision = 0
        raw = companion.get(0, "parking", "state")
        if raw:
            try:
                data = json.loads(raw)
                if data.get("visit"):
                    data["visit"] = Visit(**data["visit"])
                self.state = Record(**data)
            except (TypeError, ValueError):
                pass
        self.phase = "unknown"
        self.fresh = False
        self.move_start = None
        self.moving_ticks = 0
        self.stop_ticks = 0
        self.stop_start = 0
        self.stop_point = []
        self.last_mono = None
        self.last_saved = 0
        self.slow_since = None
        self.traffic_until = 0
        self.now = time.time() if now is None else now
        self.mono = time.monotonic()
        self.resume_until = 0
        self.welcome_pose_until = 0
        self.last_speed = 0
        self.degraded = False
        self.day = gate.blackboard.trip_day
        gate.parking = self
        rec = self.state
        if rec.last_spot:
            self._restore_place()
        gate.last_fatigue_alert_min = rec.fatigue_at
        if rec.last_departure:
            gate._departure_logged.add((self.trip, rec.last_departure))
        if rec.last_brief:
            gate._departed_days.add((self.trip, rec.last_brief))
        if rec.last_speech:
            gate.last_chat_mono = gate.last_proactive_mono = max(0, self.mono - max(0, self.now - rec.last_speech))
        if rec.quiet_until > self.now:
            gate.quiet_until_mono = self.mono + min(86400, rec.quiet_until - self.now)

    def memory_key(self):
        return (self.gate.blackboard.gps_source == "mock_g318", time.strftime("%Y-%m-%d"),
                self.daily_revision, self.cfg.daily_memory_enabled)

    def current_memory(self):
        return self.daily if self.daily_key == self.memory_key() else None

    def read_memory(self, key):
        return DailyMemory.read(self.timeline.db_path, self.trip, key[0], key[1], key[3])

    def daily_hud(self):
        bb = self.gate.blackboard
        daily = self.current_memory()
        if not daily or not bb.is_cruise_mode or bb.temporary_stop:
            return None
        visit = self.state.visit
        here = daily.near(visit.point[:2]) if visit and visit.logged and self.fresh else None
        return dict(today=daily.week[-1], simulated=self.daily_key[0],
                    visits=len(here.times) if here and visit.event_id in here.ids else 0)

    def departure_line(self):
        daily = self.current_memory()
        if not daily or not daily.departure:
            return ""
        if daily.departure == period(time.localtime(self.now).tm_hour):
            return f"咱们平时也常在{daily.departure}出门。今天的第一段路，我陪你走。"
        return ""

    def _restore_place(self):
        # The resolver may have committed just before shutdown or switching journeys.
        spot = self.state.last_spot
        try:
            with connect_memory_db(self.timeline.db_path) as conn:
                event = conn.execute("""
                    SELECT id, location_name, location_address FROM timeline_events
                    WHERE trip_id=? AND trip_day=? AND event_type='parking_start'
                      AND lat=? AND lng=? ORDER BY id DESC LIMIT 1
                """, (self.trip, spot["day"], round(spot["lat"], 6), round(spot["lng"], 6))).fetchone()
        except (sqlite3.Error, KeyError):
            return
        if event:
            spot["event_id"] = event["id"]
            self.update_places([event], persist=False)

    def update_places(self, changes, persist=True):
        self.daily_revision += 1
        spot = self.state.last_spot
        for change in reversed(changes):
            if change["id"] != spot.get("event_id"):
                continue
            spot.update(place=change["location_name"], address=change["location_address"])
            v = self.state.visit
            if v and v.start == spot["start"]:
                v.event_id, v.place, v.address = spot["event_id"], spot["place"], spot["address"]
                if not v.explicit and v.reason == "other":
                    v.reason = infer_place({"name": v.place, "direct_dist_km": 0})
            if persist:
                self.save(True)
            break

    def save(self, force=False):
        if not force and self.last_saved and self.mono - self.last_saved < 15:
            return
        rec = self.state
        rec.fatigue_at = self.gate.last_fatigue_alert_min
        if (self.trip, self.day) in self.gate._departure_logged:
            rec.last_departure = self.day
        if (self.trip, self.day) in self.gate._departed_days:
            rec.last_brief = self.day
        if self.gate.last_proactive_mono:
            rec.last_speech = self.now - max(0, self.mono - self.gate.last_proactive_mono)
        remaining = self.gate.quiet_until_mono - self.mono
        rec.quiet_until = self.now + remaining if remaining > 0 else 0
        try:
            self.notes.save(0, "parking", "state", json.dumps(asdict(rec), ensure_ascii=False))
        except (OSError, sqlite3.Error):
            self.degraded = True
            return
        self.last_saved = self.mono

    def stats(self, day):
        return self.state.stats.setdefault(
            str(day), dict(drive=0, stopped=0, rests=0, scenic=0, longest=0, visits=0)
        )

    def _event(self, kind, title, summary, v, day):
        return self.timeline.record_event(
            trip_day=day,
            event_type=kind,
            title=title,
            summary=summary,
            location_name=v.place,
            lat=v.point[0],
            lng=v.point[1],
            altitude_m=v.point[2],
            speed_kmh=0,
            now_mono=self.mono,
            visit=(
                self.state.source,
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v.start)),
                REASONS[v.reason] if v.explicit else "",
            ) if kind == "parking_start" and not v.uncertain and self.cfg.daily_memory_enabled else None,
        )

    def _remember(self, v):
        self.state.last_spot = dict(
            place=v.place,
            address=v.address,
            event_id=v.event_id,
            lat=v.point[0],
            lng=v.point[1],
            start=v.start,
            day=v.day,
            reason=v.reason,
            explicit=v.explicit,
            highlight=v.highlight,
            pictures=v.pictures,
            duration=int(self.elapsed),
        )

    @property
    def elapsed(self):
        return max(0, self.now - self.state.visit.start) if self.state.visit else 0

    @property
    def suppress_chat(self):
        return not self.fresh or self.phase != "driving" or self.last_speed < 2

    @property
    def sleeping(self):
        v = self.state.visit
        return bool(
            v and v.resting and not v.returned and self.last_speed < 2 and not (v.alarm and self.now >= v.alarm)
        )

    def _classify(self, v):
        if self.elapsed >= self.cfg.parking_long_sec:
            if (
                v.reason == "hotel"
                and self.elapsed >= 4 * 3600
                and time.localtime(v.start)[:3] != time.localtime(self.now)[:3]
            ):
                return "overnight"
            return "long"
        if self.elapsed >= self.cfg.parking_extended_sec:
            return "extended"
        return "visit" if self.elapsed >= self.cfg.parking_visit_sec else "brief"

    def _stationary(self, v, dt):
        self.phase = self._classify(v)
        if (self.phase != "brief" or v.explicit) and v.reason != "traffic" and not v.logged:
            self._remember(v)
            context = REASONS[v.reason] if v.explicit else "车辆停留"
            event = self._event(
                "parking_start",
                f"停车 · {v.place}",
                f"{time.strftime('%H:%M', time.localtime(v.start))} 起，{context}",
                v,
                v.day,
            )
            self.daily_revision += 1
            v.event_id = event["id"]
            self.stats(v.day)["visits"] += 1
            v.logged = True
        if v.reason == "scenic":
            self.stats(self.day)["scenic"] += dt
        eligible = v.explicit and v.reason in ("rest", "meal", "scenic", "hotel", "service")
        if eligible:
            v.confirmed_rest_sec += dt
        if eligible and v.confirmed_rest_sec >= self.cfg.parking_rest_sec and not v.reset:
            v.reset = True
            self.state.drive = 0
            self.gate.last_fatigue_alert_min = 0
            if self.gate._pending_p1 and self.gate._pending_p1.trigger_type == "fatigue_p1_rest":
                self.gate._pending_p1 = None
            self.stats(self.day)["rests"] += 1
        if (v.logged or v.explicit) and v.reason != "traffic":
            self._remember(v)

    def _resume(self, v):
        duration = int(self.elapsed // 60)
        if v.logged or v.explicit or v.reason == "traffic":
            self.gate.last_topic_mono = self.mono
        else:
            # Red lights pause the clock without resetting the entire conversation.
            prior = max(self.gate.last_topic_mono, self.gate.last_user_active_mono)
            self.gate.last_topic_mono = min(self.mono, prior + self.elapsed)
        self.gate.awaiting_user_reply_since = 0
        self.gate.companion.next_radio = max(self.gate.companion.next_radio, self.mono + 60)
        if v.reason != "traffic" and (v.logged or v.explicit):
            self._remember(v)
            self._event(
                "parking_resume",
                f"再出发 · {v.place}",
                f"停留约{duration}分钟"
                + ("，含定位中断，时长为估计" if v.uncertain else "")
                + (f"，留下{v.pictures}张照片" if v.pictures else ""),
                v,
                self.day,
            )
            self.gate._departure_logged.add((self.trip, self.day))
            self.gate._departed_days.add((self.trip, self.day))
            if not v.returned and self.elapsed >= self.cfg.parking_visit_sec:
                line = f"刚在{v.place}停了约{duration}分钟，咱们接着走。"
                if v.reason == "scenic":
                    line = "刚才的停留我记下来啦。要是有喜欢的风景，回头咱们一起给它起个名字。"
                if v.reason == "service":
                    line = "刚在服务区附近停过一阵，咱们慢慢接上之前的行程。"
                if v.reason == "fuel":
                    line = "要是刚才补了能，想记账的时候告诉我就好。"
                elif v.reason == "meal":
                    line = "要是尝到了当地的好味道，咱们可以把它写进手账。"
                elif v.reason == "rest" and v.reset:
                    line = "刚才的休息我记下了。要是还困，就再歇一会儿。"
                elif v.reason == "hotel" and v.day != self.day:
                    line = "新的一天，咱们从昨天停留的地方继续走。"
                if v.highlight and v.pictures and v.reason in ("scenic", "other"):
                    line = f"刚才停留时，我留了{v.pictures}张照片，挑了一张放在副驾日记里。"
                if v.uncertain:
                    line = f"定位恢复了，上次记下的停车点在{v.place}。"
                self.state.revisit_line = False
                bb = self.gate.blackboard
                memory = self.current_memory()
                if (memory and bb.is_cruise_mode and not bb.temporary_stop and not bb.no_photo_zone
                        and not v.uncertain and not v.explicit and not v.pictures and v.reason == "other"
                        and v.day == self.day
                        and self.state.revisit_day != self.daily_key[1]):
                    revisit = memory.welcome(v)
                    if revisit:
                        line = revisit
                        self.state.revisit_line = True
                self.state.welcome, self.state.welcome_until = line, self.now + 180
            self.resume_until = self.mono + 12
            self.phase = "resume"
        else:
            self.phase = "driving"
        self.state.visit = None
        self.stop_ticks = 0
        self.move_start = None

    def tick(self, bb, source, fresh=True, now=None, mono=None, multiplier=1):
        now = time.time() if now is None else now
        mono = time.monotonic() if mono is None else mono
        self.now, self.mono, self.day = now, mono, bb.trip_day
        rec = self.state
        point = [bb.lat, bb.lng, bb.altitude_m]
        dt = 0 if self.last_mono is None else max(0, mono - self.last_mono)
        self.last_mono = mono
        speed = self.last_speed = bb.speed_kmh
        self.fresh = fresh
        prev = self.phase
        if not fresh:
            self.phase = "unknown"
            self.stop_ticks = self.moving_ticks = 0
            self.move_start = None
            if rec.visit:
                rec.visit.uncertain = True
            return
        if rec.source != source:
            rec.welcome = ""
            rec.revisit_line = False
            rec.revisit_day = ""
        if dt > 10 or prev == "unknown" or rec.source != source:
            dt = 0
            self.stop_ticks = self.moving_ticks = 0
            self.move_start = None
            if rec.visit and (now - rec.last > 60 or rec.source != source or now < rec.last):
                rec.visit.uncertain = True
                if distance(rec.visit.point, point) > 200 or rec.source != source or now < rec.last:
                    rec.visit = None
            elif (
                not rec.visit
                and rec.last
                and now - rec.last >= self.cfg.parking_visit_sec
                and rec.point
                and rec.source == source
                and distance(rec.point, point) < 50
            ):
                rec.visit = Visit(rec.last, self.day, rec.point, bb.current_section, "other", uncertain=True)
                self._stationary(rec.visit, 0)
        rec.last, rec.point, rec.source = now, point, source
        stats = self.stats(self.day)
        if speed >= 5:
            seconds = dt * max(1, multiplier)
            rec.drive += seconds
            stats["drive"] += seconds
            stats["longest"] = max(stats["longest"], rec.drive)
        elif speed < 2:
            stats["stopped"] += dt
        if 2 <= speed < 12:
            if self.slow_since is None:
                self.slow_since = mono
            if mono - self.slow_since > 25:
                self.traffic_until = mono + 90
        else:
            self.slow_since = None

        if not rec.visit:
            self.phase = "resume" if self.resume_until > mono else "driving"
            if speed < 2:
                if not self.stop_ticks or distance(point, self.stop_point) > 35:
                    self.stop_start = now
                    self.stop_point = point
                    self.stop_ticks = 0
                self.stop_ticks += 1
                if self.stop_ticks >= 3 and now - self.stop_start >= self.cfg.parking_brief_sec:
                    node = bb.nearest_milestone or {}
                    name = (
                        node.get("name") if float(node.get("direct_dist_km", 99)) <= 0.25 else bb.current_section
                    )
                    reason = "traffic" if self.traffic_until > mono else infer_place(node)
                    rec.visit = Visit(
                        self.stop_start,
                        self.day,
                        self.stop_point,
                        name or "沿途",
                        reason,
                    )
                    rec.welcome = ""
                    if self.gate.awaiting_user_reply_since:
                        self.gate.awaiting_user_reply_since = 0
            else:
                self.stop_ticks = 0
        v = rec.visit
        if v:
            if speed >= 5 or (speed >= 2 and distance(v.point, point) > 35):
                if self.move_start is None:
                    self.move_start = mono
                    self.moving_ticks = 0
                self.moving_ticks += 1
                self.phase = "resume"
                if self.moving_ticks >= 3 and mono - self.move_start >= self.cfg.parking_resume_sec:
                    self._resume(v)
            else:
                self.move_start = None
                self._stationary(v, dt if speed < 2 else 0)
        self.save(prev != self.phase)

    def simulate_stop(self, bb, seconds):
        """Skip only parked time. Never change wall clock, GNSS location or voice deadlines."""
        if not self.state.visit:
            node = bb.nearest_milestone or {}
            place = node.get("name") if float(node.get("direct_dist_km", 99)) <= 0.25 else bb.current_section
            self.state.visit = Visit(
                self.now, bb.trip_day, [bb.lat, bb.lng, bb.altitude_m], place, infer_place(node)
            )
        v = self.state.visit
        v.start -= seconds
        if v.alarm:
            v.alarm -= seconds
        self.last_speed = 0
        self.stats(bb.trip_day)["stopped"] += seconds
        self._stationary(v, seconds)
        self.save(True)

    def candidate(self):
        v = self.state.visit
        if v and v.alarm and self.now >= v.alarm and self.last_speed < 2:

            def finish():
                v.alarm = 0
                v.resting = False
                self.save(True)

            return ProactiveCandidate(
                "P1", "parking_alarm", "到约好的时间啦。先缓一缓，觉得还困就再歇会儿。", on_heard=finish
            )
        if (
            self.state.welcome
            and self.now < self.state.welcome_until
            and not self.suppress_chat
            and self.last_speed >= 12
        ):

            bb = self.gate.blackboard
            if self.state.revisit_line and (not bb.is_cruise_mode or bb.temporary_stop or bb.no_photo_zone
                    or not self.cfg.daily_memory_enabled or not self.fresh):
                return None

            def heard():
                if self.state.revisit_line:
                    self.state.revisit_day = time.strftime("%Y-%m-%d")
                    self.state.revisit_line = False
                self.state.welcome = ""
                self.save(True)

            return ProactiveCandidate("P2", "parking_welcome", self.state.welcome, on_heard=heard)

    def photo_interval(self, base, restricted):
        if restricted or not base or not self.fresh:
            return 0
        v = self.state.visit
        if self.last_speed >= 2 and not v:
            return base
        if not v or v.photo_off or v.resting or v.reason == "hotel" or self.move_start is not None:
            return 0
        if v.sunset:
            return max(5, base)
        if v.reason == "scenic":
            return max(180, base) if v.pictures else base
        if v.reason == "traffic":
            return max(300, base)
        if self.phase in ("long", "overnight"):
            return 0
        return max(600, base) if v.pictures else base

    def photo(self, frame):
        v = self.state.visit
        if not v or not frame:
            return
        v.pictures += 1
        if frame["score"] > v.best_score:
            v.highlight, v.best_score = frame["id"], frame["score"]
        if v.reason != "traffic":
            self._remember(v)
        self.save(True)

    def listen(self, text, bb):
        text = text.strip(" ，。！？!?")
        v = self.state.visit
        if re.search("车停在哪|车停哪|停车位置在哪|帮我找车|停车点在哪", text):
            spot = self.state.last_spot
            if not spot:
                return "还没有记下停车点。停稳后可以叫我记住停车位置。"
            address = spot.get("address")
            detail = f"，地址是{address}" if address and address not in spot["place"] else ""
            return f"上次记下的停车点在{spot['place']}{detail}。"
        if text in ("我回来了", "回来啦", "我回来啦", "取消休息", "取消休息提醒", "我醒了", "我上车了"):
            if not v:
                return None
            v.resting = False
            v.alarm = 0
            v.returned = True
            self.welcome_pose_until = self.mono + 6
            self.save(True)
            if text.startswith("取消"):
                return "好，休息模式和这次的叫醒提醒都关了。"
            tail = f"我留了{v.pictures}张照片，想看时打开副驾日记就好。" if v.pictures else "咱们慢慢来。"
            if v.reason == "meal":
                tail = "有什么值得写进手账的味道吗？"
            elif v.reason == "fuel":
                tail = "想记油费或电费的话，告诉我金额就行。"
            elif v.reason == "rest":
                tail = "先缓一缓，要是还困就再歇会儿。"
            return f"欢迎回来，刚才在{v.place}停了约{int(self.elapsed // 60)}分钟。{tail}"
        sunset = "拍日落延时" in text or "开启驻车摄影" in text
        reason = next((key for key, pattern in INTENTS if re.search(pattern, text)), None)
        if re.search(
            "不要|不用|别再|没有|没去|不是|多久|哪里|在哪|附近有|怎么|想找|还有多远|之前|刚才|多少钱|花了|记账",
            text,
        ):
            return None
        if (
            reason
            and re.search("提醒我|提醒一下", text)
            and not (reason == "rest" and re.search("分钟|半小时", text) and not text.startswith("提醒"))
        ):
            return None
        if not reason and not sunset and text != "关闭驻车摄影":
            return None
        if not v or not self.fresh or bb.speed_kmh >= 2 or self.last_speed >= 2:
            return "还没确认停稳，等定位稳定、停好车后再叫我吧。"
        if sunset and bb.no_photo_zone:
            return "这里暂停拍摄，我只记位置。"
        if text == "关闭驻车摄影":
            v.sunset = False
            v.photo_off = True
            self.save(True)
            return "这次停留不再拍照了。"
        v.reason = "scenic" if sunset else reason
        if v.logged and v.event_id and self.cfg.daily_memory_enabled:
            with connect_memory_db(self.timeline.db_path) as conn:
                if v.reason == "traffic":
                    conn.execute("DELETE FROM daily_visits WHERE event_id=?", (v.event_id,))
                else:
                    conn.execute("UPDATE daily_visits SET activity=? WHERE event_id=?", (REASONS[v.reason],v.event_id))
            self.daily_revision += 1
        v.explicit = True
        v.returned = False
        v.sunset = sunset
        if sunset:
            v.photo_off = False
        v.resting = reason in ("hotel", "rest")
        v.alarm = 0
        if v.reason != "traffic":
            self._remember(v)
        answer = "停车点记好了，我在这儿等你。"
        if reason == "traffic":
            answer = "堵车这段我会安静点，不当作休息。"
        if sunset:
            answer = "日落延时已开启，禁拍区域会自动停拍。"
        elif v.resting:
            digits = "零一二三四五六七八九"

            def number(m):
                raw = m[0].replace("两", "二")
                if "十" in raw:
                    tens, ones = raw.split("十", 1)
                    return str(10 * (digits.index(tens) if tens else 1) + (digits.index(ones) if ones else 0))
                return str(digits.index(raw))

            text = re.sub(
                "[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九](?=分钟)",
                number,
                text.replace("半小时", "30分钟"),
            )
            minutes = re.search(r"(\d{1,3})\s*分钟", text)
            if minutes and 0 < int(minutes[1]) <= 720:
                v.alarm = self.now + int(minutes[1]) * 60
                answer = f"好，{minutes[1]}分钟后叫你。记得保持主机和播放页面在线。"
            else:
                answer = "好好休息，我把屏幕调暗了。醒来时叫我就好。"
        if reason == "meal":
            answer = "好好吃饭，停车点我记住了。回来可以跟我讲讲哪道菜最好吃。"
        elif reason == "fuel":
            answer = "好，等你回来告诉我加了多少钱，我帮你记账。"
        elif reason == "scenic" and not sunset:
            answer = "慢慢逛，停车点我记好了。回来喊我一声就行。"
        elif reason == "hotel":
            summary = self.stats(self.day)
            answer = f"今天一起开了约{int(summary['drive'] // 60)}分钟，手账留好了。晚安，我会安静守着。"
        self._stationary(v, 0)
        self.save(True)
        return answer

    def hud(self):
        v = self.state.visit
        pose = (
            "rest"
            if self.sleeping
            else (
                "welcome"
                if self.phase == "resume" and not v
                else "wait"
                if v and not v.returned and self.last_speed < 2 and v.reason != "traffic"
                else ""
            )
        )
        if self.mono < self.welcome_pose_until and not self.sleeping:
            pose = "welcome"
        return dict(
            daily=self.daily_hud(),
            phase=self.phase,
            label=LABELS[self.phase],
            duration=int(self.elapsed),
            pose=pose,
            reason=REASONS[v.reason] if v and v.explicit else "",
            degraded=self.degraded,
            alarm_left=max(0, int(v.alarm - self.now)) if v else 0,
            spot=self.state.last_spot,
        )

    def overview(self, day):
        return dict(**self.hud(), stats={k: int(n) for k, n in self.stats(day).items()})
