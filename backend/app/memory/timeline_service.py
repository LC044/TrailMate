"""
每日事件时间轴与精准时刻回溯服务 (TimelineService)：
- 将一天的自驾行程抽象为清晰的时序事件轴：起步发车 (`departure`)、实质对话锚点 (`dialogue_moment`)、
  随手记打卡 (`journal_snap`)、地标跨越 (`milestone_pass`)、行程动态改道 (`route_change`)、
  驾驶机动高光 (`maneuver_highlight`)、主动关怀提醒 (`proactive_care`)；
- 自动过滤 ≤4 字无意义碎词/控制口令，并将 180 秒内同话题连续对话合并为单个时间轴锚点，
  自动关联那一刻最近的车窗实拍或后台延时底片；
- 提供两级 AI 回溯：常驻 ~20 行当日时间轴浓缩脉络 + `recall_moment_detail()` 按时间/关键词捞取原始逐字对话与当刻存档照片。
"""

from __future__ import annotations

import base64
import io
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image

from .trip_state import connect_memory_db

TRIVIAL_UTTERANCES = {
    "嗯",
    "嗯嗯",
    "好",
    "好的",
    "好嘞",
    "行",
    "可以",
    "知道了",
    "收到",
    "明白",
    "哦",
    "噢",
    "啊",
    "哈哈",
    "哈哈哈",
    "谢谢",
    "静音",
    "闭嘴",
    "别说了",
    "停一下",
    "退下",
    "继续",
    "在吗",
    "小豆",
    "喂",
}

CONTROL_SHORT_PATTERNS = re.compile(
    r"^(换个?(声音|音色|模型|形象|性格)|声音大一点|声音小一点|安静一会儿|测试一下)[！!。，,\s]*$"
)


def is_trivial_utterance(user_text: str) -> bool:
    """判断是否为无需记入每日事件时间轴的纯应答/控制碎词。"""
    clean = re.sub(r"[\s，。！？、,.!?~～…“”\"'‘’]+", "", (user_text or "").strip())
    if not clean:
        return True
    if clean in TRIVIAL_UTTERANCES:
        return True
    if len(clean) <= 3 and not any(k in clean for k in ("哪", "超", "拍", "冷", "晕", "饿", "痛")):
        return True
    if CONTROL_SHORT_PATTERNS.match(clean):
        return True
    return False


def _make_thumb_data_url(photo_path: str, max_size: tuple[int, int] = (384, 216), quality: int = 72) -> str:
    if not photo_path:
        return ""
    p = Path(photo_path)
    if not p.is_file():
        return ""
    try:
        with Image.open(p) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail(max_size)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


class TimelineService:
    MERGE_WINDOW_SEC = 180.0

    def __init__(self, db_path: Path, trip_id: str) -> None:
        self.db_path = db_path
        self.trip_id = trip_id

    def _find_latest_timelapse_photo(self, trip_day: int) -> str:
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT file_path
                FROM timelapse_frames
                WHERE trip_id = ? AND trip_day = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (self.trip_id, int(trip_day)),
            ).fetchone()
        if row and row["file_path"] and Path(str(row["file_path"])).is_file():
            return str(row["file_path"])
        return ""

    def record_event(
        self,
        trip_day: int,
        event_type: str,
        title: str,
        summary: str = "",
        location_name: str = "",
        lat: float = 0.0,
        lng: float = 0.0,
        altitude_m: float = 0.0,
        speed_kmh: float = 0.0,
        capsule_id: int | None = None,
        photo_path: str = "",
        thumb_data_url: str = "",
        turn_uids: list[str] | str = "",
        starred: bool = False,
        now_mono: float | None = None,
        event_time_override: str | None = None,
        visit: tuple[str, str, str] | None = None,
    ) -> dict[str, Any]:
        mono = now_mono if now_mono is not None else time.monotonic()
        ev_time = event_time_override or time.strftime("%Y-%m-%d %H:%M:%S")
        uids_str = ",".join(u for u in turn_uids if u) if isinstance(turn_uids, list) else str(turn_uids or "")
        eff_photo = (photo_path or "").strip()
        if not eff_photo and event_type in ("maneuver_highlight", "milestone_pass", "departure"):
            eff_photo = self._find_latest_timelapse_photo(trip_day)
        eff_thumb = thumb_data_url or (_make_thumb_data_url(eff_photo) if eff_photo else "")

        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO timeline_events (
                    trip_id, trip_day, event_time, event_mono, event_type, title, summary,
                    location_name, lat, lng, altitude_m, speed_kmh, capsule_id,
                    photo_path, thumb_data_url, turn_uids, starred
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.trip_id,
                    int(trip_day),
                    ev_time,
                    float(mono),
                    event_type,
                    title.strip(),
                    summary.strip(),
                    (location_name or "自驾沿线").strip(),
                    round(float(lat), 6),
                    round(float(lng), 6),
                    int(round(float(altitude_m))),
                    round(float(speed_kmh), 1),
                    capsule_id,
                    eff_photo,
                    eff_thumb,
                    uids_str,
                    1 if starred else 0,
                ),
            )
            ev_id = int(cur.lastrowid or 0)
            if visit and event_type == "parking_start":
                conn.execute("INSERT INTO daily_visits(event_id,source,arrived_at,activity) VALUES(?,?,?,?)",
                             (ev_id, *visit))
            conn.commit()
            row = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (ev_id,)).fetchone()
        return dict(row) if row else {"id": ev_id}

    def record_dialogue_moment(
        self,
        trip_day: int,
        user_text: str,
        assistant_text: str,
        location_name: str,
        lat: float,
        lng: float,
        altitude_m: float,
        speed_kmh: float,
        user_turn_uid: str = "",
        assistant_turn_uid: str = "",
        photo_path: str = "",
        thumb_data_url: str = "",
        now_mono: float | None = None,
    ) -> dict[str, Any] | None:
        """
        将有信息量的车内对话自动归入当日事件时间轴：
        - 自动过滤“嗯/好/静音”等短促无意义口令；
        - 180 秒（3 分钟）内的连续多轮同话题交流自动聚合到同一时间轴节点，避免刷屏，同时完整串联所有 `turn_uids` 供精准回溯！
        """
        if is_trivial_utterance(user_text):
            return None

        mono = now_mono if now_mono is not None else time.monotonic()
        u_short = user_text.strip().replace("\n", " ")[:54]
        a_short = assistant_text.strip().replace("\n", " ")[:60]
        pair_digest = f"车主：「{u_short}」" + (f" ➔ 副驾：{a_short}" if a_short else "")
        new_uids = [u for u in (user_turn_uid, assistant_turn_uid) if u]

        eff_photo = (photo_path or "").strip() or self._find_latest_timelapse_photo(trip_day)
        eff_thumb = thumb_data_url or (_make_thumb_data_url(eff_photo) if eff_photo else "")

        with connect_memory_db(self.db_path) as conn:
            prev = conn.execute(
                """
                SELECT *
                FROM timeline_events
                WHERE trip_id = ? AND trip_day = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (self.trip_id, int(trip_day)),
            ).fetchone()

            if (
                prev is not None
                and prev["event_type"] == "dialogue_moment"
                and float(prev["event_mono"] or 0) > 0
                and 0.0 <= (mono - float(prev["event_mono"])) <= self.MERGE_WINDOW_SEC
            ):
                old_uids = [u for u in str(prev["turn_uids"] or "").split(",") if u]
                merged_uids = ",".join(dict.fromkeys([*old_uids, *new_uids]))
                old_sum = str(prev["summary"] or "").strip()
                merged_sum = f"{old_sum} ｜ {pair_digest}" if old_sum else pair_digest
                if len(merged_sum) > 300:
                    merged_sum = merged_sum[:297] + "..."

                keep_photo = str(prev["photo_path"] or "").strip() or eff_photo
                keep_thumb = str(prev["thumb_data_url"] or "").strip() or eff_thumb
                conn.execute(
                    """
                    UPDATE timeline_events
                    SET event_mono = ?,
                        summary = ?,
                        turn_uids = ?,
                        photo_path = ?,
                        thumb_data_url = ?
                    WHERE id = ?
                    """,
                    (float(mono), merged_sum, merged_uids, keep_photo, keep_thumb, int(prev["id"])),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (int(prev["id"]),)).fetchone()
                return dict(updated) if updated else None

        topic_head = re.sub(r"[，。！？,.!?\s]+.*$", "", u_short)[:16] or "旅途对话"
        return self.record_event(
            trip_day=trip_day,
            event_type="dialogue_moment",
            title=f"💬 聊到：{topic_head}",
            summary=pair_digest,
            location_name=location_name,
            lat=lat,
            lng=lng,
            altitude_m=altitude_m,
            speed_kmh=speed_kmh,
            photo_path=eff_photo,
            thumb_data_url=eff_thumb,
            turn_uids=new_uids,
            now_mono=mono,
        )

    def list_events(
        self,
        trip_day: int | None = None,
        limit: int = 50,
        newest_first: bool = True,
    ) -> list[dict[str, Any]]:
        order = "DESC" if newest_first else "ASC"
        with connect_memory_db(self.db_path) as conn:
            if trip_day is not None:
                rows = conn.execute(
                    f"""
                    SELECT * FROM timeline_events
                    WHERE trip_id = ? AND trip_day = ?
                    ORDER BY id {order}
                    LIMIT ?
                    """,
                    (self.trip_id, int(trip_day), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT * FROM timeline_events
                    WHERE trip_id = ?
                    ORDER BY id {order}
                    LIMIT ?
                    """,
                    (self.trip_id, int(limit)),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_event(self, event_id: int) -> bool:
        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM timeline_events WHERE id = ? AND trip_id = ?",
                (int(event_id), self.trip_id),
            )
            conn.commit()
            return (cur.rowcount or 0) > 0

    def build_today_timeline_digest(self, trip_day: int, max_items: int = 22) -> str:
        """构建常驻快脑上下文的当日事件时间轴脉络（约 15~22 行，含时间戳、地标、海拔、是否有存档照片）。"""
        events = self.list_events(trip_day=trip_day, limit=max_items, newest_first=True)
        if not events:
            return ""
        chronological = list(reversed(events))
        lines: list[str] = [f"[今日 Day{int(trip_day)} 事件时间轴脉络（共 {len(chronological)} 个锚点，可用 recall_timeline_moment 调取任一时刻原话与底片）]"]
        for ev in chronological:
            hhmm = str(ev.get("event_time") or "")[-8:-3] or "--:--"
            loc = ev.get("location_name") or "沿线"
            alt = int(ev.get("altitude_m") or 0)
            has_pic = " 📷有底片" if ev.get("photo_path") else ""
            lines.append(f"- {hhmm} [{ev.get('title')}] @{loc}({alt}m){has_pic}: {(ev.get('summary') or '')[:110]}")
        return "\n".join(lines)

    def recall_moment_detail(
        self,
        query_or_time: str,
        trip_day: int | None = None,
        max_matches: int = 3,
    ) -> dict[str, Any]:
        """
        供 AI 工具 `recall_timeline_moment` 调用：
        按时刻（如 "10:30"、"十点"、"上午"、"下午"、"刚才"）或事件关键词（如 "超车"、"大货车"、"折多山"、"改道"）
        检索时间轴锚点，并拉出关联的【逐字原始对话轮次】与【当刻归档照片路径及缩略图】！
        """
        q = (query_or_time or "").strip()
        events = self.list_events(trip_day=trip_day, limit=120, newest_first=False)
        if not events:
            return {"ok": False, "matched_count": 0, "moments": [], "message": "当前旅程时间轴暂无事件记录。"}

        # 解析时刻线索
        target_hour: int | None = None
        m_hhmm = re.search(r"(\d{1,2})\s*[:：点时]\s*(\d{0,2})", q)
        if m_hhmm:
            target_hour = int(m_hhmm.group(1))
            if "下午" in q or "傍晚" in q or "晚上" in q:
                if target_hour < 12:
                    target_hour += 12

        cn_hours = {"七点": 7, "八点": 8, "九点": 9, "十点": 10, "十一点": 11, "十二点": 12, "一点": 13, "两点": 14, "三点": 15, "四点": 16, "五点": 17, "六点": 18}
        if target_hour is None:
            for cn_k, h_val in cn_hours.items():
                if cn_k in q:
                    target_hour = h_val
                    break

        wants_latest = any(k in q for k in ("刚才", "刚刚", "最近", "上一", "最后"))
        wants_morning = any(k in q for k in ("早上", "上午", "清晨", "发车"))
        wants_noon = any(k in q for k in ("中午", "午饭"))
        wants_afternoon = any(k in q for k in ("下午", "傍晚"))

        tokens = [
            w
            for w in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", q)
            if w not in ("刚才", "刚刚", "上午", "下午", "早上", "中午", "聊了", "什么", "那会", "时候", "记得", "时间轴")
        ]

        scored: list[tuple[int, dict[str, Any]]] = []
        total_n = len(events)
        for idx, ev in enumerate(events):
            score = 0
            ev_time = str(ev.get("event_time") or "")
            ev_hour = -1
            if len(ev_time) >= 13 and ev_time[11:13].isdigit():
                ev_hour = int(ev_time[11:13])

            blob = f"{ev.get('title','')} {ev.get('summary','')} {ev.get('location_name','')} {ev.get('location_address','')} {ev.get('event_type','')}"
            for tk in tokens:
                if tk in blob:
                    score += 6
            if target_hour is not None and ev_hour >= 0:
                diff_h = abs(ev_hour - target_hour)
                if diff_h == 0:
                    score += 10
                elif diff_h == 1:
                    score += 5
            if wants_morning and 5 <= ev_hour <= 11:
                score += 4
            if wants_noon and 11 <= ev_hour <= 14:
                score += 4
            if wants_afternoon and 13 <= ev_hour <= 19:
                score += 4
            if wants_latest and idx >= max(0, total_n - 3):
                score += 8 + idx

            scored.append((score, ev))

        scored.sort(key=lambda x: (x[0], int(x[1]["id"])), reverse=True)
        chosen = [ev for sc, ev in scored[:max_matches] if sc > 0]
        if not chosen:
            chosen = events[-min(max_matches, len(events)) :]

        detailed_moments: list[dict[str, Any]] = []
        with connect_memory_db(self.db_path) as conn:
            for ev in chosen:
                uids = [u.strip() for u in str(ev.get("turn_uids") or "").split(",") if u.strip()]
                verbatim_turns: list[dict[str, str]] = []
                if uids:
                    ph = ",".join("?" for _ in uids)
                    t_rows = conn.execute(
                        f"SELECT created_at, role, spoken_text FROM dialogue_turns WHERE turn_uid IN ({ph}) ORDER BY id ASC",
                        uids,
                    ).fetchall()
                    verbatim_turns = [
                        {"time": str(r["created_at"])[-8:], "role": r["role"], "text": r["spoken_text"]}
                        for r in t_rows
                    ]
                elif ev.get("event_time"):
                    # 按该事件前后 5 分钟时间窗捞取对话原话
                    t_rows = conn.execute(
                        """
                        SELECT created_at, role, spoken_text
                        FROM dialogue_turns
                        WHERE trip_id = ?
                          AND created_at BETWEEN datetime(?, '-5 minutes') AND datetime(?, '+5 minutes')
                        ORDER BY id ASC
                        LIMIT 8
                        """,
                        (self.trip_id, ev["event_time"], ev["event_time"]),
                    ).fetchall()
                    verbatim_turns = [
                        {"time": str(r["created_at"])[-8:], "role": r["role"], "text": r["spoken_text"]}
                        for r in t_rows
                    ]

                photo_p = str(ev.get("photo_path") or "").strip()
                if not photo_p and ev.get("event_time"):
                    tl_row = conn.execute(
                        """
                        SELECT file_path
                        FROM timelapse_frames
                        WHERE trip_id = ?
                          AND captured_at BETWEEN datetime(?, '-5 minutes') AND datetime(?, '+5 minutes')
                        ORDER BY ABS(strftime('%s', captured_at) - strftime('%s', ?)) ASC
                        LIMIT 1
                        """,
                        (self.trip_id, ev["event_time"], ev["event_time"], ev["event_time"]),
                    ).fetchone()
                    if tl_row and tl_row["file_path"]:
                        photo_p = str(tl_row["file_path"])

                photo_preview_url = ""
                if photo_p and Path(photo_p).is_file():
                    photo_preview_url = _make_thumb_data_url(photo_p, max_size=(960, 540), quality=78)

                detailed_moments.append(
                    {
                        "event_id": ev["id"],
                        "trip_day": ev["trip_day"],
                        "event_time": ev["event_time"],
                        "event_type": ev["event_type"],
                        "title": ev["title"],
                        "location_name": ev["location_name"],
                        "location_address": ev.get("location_address", ""),
                        "altitude_m": ev["altitude_m"],
                        "speed_kmh": ev["speed_kmh"],
                        "summary": ev["summary"],
                        "verbatim_dialogue": verbatim_turns,
                        "photo_path": photo_p,
                        "has_archived_photo": bool(photo_p and Path(photo_p).is_file()),
                        "photo_data_url": photo_preview_url,
                    }
                )

        return {
            "ok": True,
            "query": q,
            "matched_count": len(detailed_moments),
            "moments": detailed_moments,
        }
