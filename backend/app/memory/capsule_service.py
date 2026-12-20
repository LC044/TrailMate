"""
L1 时空碎碎念与情景记忆胶囊服务 (CapsuleService)：
- 支持零触屏「随手记」：100% 原味保留车主碎碎念（严禁 AI 公文腔篡改）；
- 支持 35 秒内跨轮补充发言自动合并至同一时空胶囊；
- 支持绑定 front / left / right 多视角开口锁帧照片与可选车主原声 WAV 明信片；
- 支持一键导出图文并茂的《G318 个人行车路书手账 (.md)》（精确时间戳对齐大疆 Action 5 Pro / DJI Flip 素材）。
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from .trip_state import connect_memory_db

JOURNAL_PREFIX_RE = re.compile(
    r"^(小豆[，,、\s]*)?(帮我|给我|顺便)?(记一下|记一句|记录一下|记条随笔|随手记|留个言|打个卡)[：:，,\s]*",
    re.IGNORECASE,
)

_JOURNAL_CMD_TAIL = r"(帮我|给我|顺便)?(记一下|记一句|记录一下|记条随笔|随手记|留个言|打个卡)[：:，,\s]*"


def _build_journal_prefix_re(assistant_names: tuple[str, ...] = ()) -> re.Pattern[str]:
    """按当前副驾名字动态构建「随手记」命令头剥离正则（改名后新名字同样能被剥离，如“小满帮我记一下：”）。"""
    names = [n for n in [*assistant_names, "小豆"] if n]
    uniq = list(dict.fromkeys(names))
    alt = "|".join(re.escape(n) for n in sorted(uniq, key=len, reverse=True))
    return re.compile(rf"^(?:(?:{alt})[，,、\s]*)?{_JOURNAL_CMD_TAIL}", re.IGNORECASE)

AUTO_TAG_RULES: dict[str, tuple[str, ...]] = {
    "日照金山": ("金山", "日照", "金光", "晚霞", "日出"),
    "雪山冰川": ("雪山", "冰川", "主峰", "雪线", "南迦巴瓦", "贡嘎", "雅拉"),
    "高原海子": ("海子", "姊妹湖", "然乌湖", "湖"),
    "藏地生灵": ("牦牛", "藏原羚", "藏猕猴", "旱獭", "土拨鼠", "马"),
    "路况险情": ("堵车", "暗冰", "下雪", "防滑链", "大雾", "修路", "隧道"),
    "高反体感": ("头疼", "头晕", "头胀", "太阳穴", "缺氧", "吸氧", "喘", "心慌", "犯困"),
    "旅途美食": ("牛肉", "酥油茶", "石锅鸡", "川菜", "面", "好吃", "太咸", "饭"),
}


def extract_verbatim_ramble(raw_utterance: str, assistant_names: tuple[str, ...] = ()) -> str:
    """
    剥离纯命令头（如“小豆帮我记一下：”，也支持副驾自定义名字“小满帮我记一下：”），100% 原汁原味保留车主真实的碎碎念措辞与情绪标点！
    若整句话本身就是感慨（如“拍一下左边雪山，今天光线太绝了”），则完整保留原句。
    """
    cleaned = raw_utterance.strip()
    pattern = _build_journal_prefix_re(assistant_names) if assistant_names else JOURNAL_PREFIX_RE
    stripped = pattern.sub("", cleaned).strip()
    return stripped if len(stripped) >= 3 else cleaned


def infer_tags_and_mood(text: str, voice_emotion: str = "neutral") -> tuple[list[str], str]:
    tags: list[str] = []
    for tag_name, kws in AUTO_TAG_RULES.items():
        if any(k in text for k in kws):
            tags.append(tag_name)

    if any(k in text for k in AUTO_TAG_RULES["高反体感"]):
        mood = "mild_ams"
    elif voice_emotion == "tired" or any(k in text for k in ("好累", "犯困", "腰酸", "疲惫")):
        mood = "tired"
    elif any(k in text for k in ("绝了", "震撼", "太美", "值了", "壮观", "孤独感", "感动")):
        mood = "awe"
    elif voice_emotion == "happy" or any(k in text for k in ("哈哈", "爽", "开心", "放晴")):
        mood = "excited"
    else:
        mood = "chill"

    return (tags, mood)


class CapsuleService:
    def __init__(self, db_path: Path, trip_id: str, journals_dir: Path) -> None:
        self.db_path = db_path
        self.trip_id = trip_id
        self.journals_dir = journals_dir
        # 当前副驾名字（由主控热同步，用于剥离“XX帮我记一下”命令头与手账导出署名）
        self.assistant_name: str = "小豆"
        self._assistant_names: tuple[str, ...] = ()

    def set_assistant_name(self, name: str) -> None:
        nm = str(name or "").strip() or "小豆"
        self.assistant_name = nm
        self._assistant_names = (nm,) if nm != "小豆" else ()

    def create_capsule(
        self,
        trip_day: int,
        source_mode: str,  # explicit_journal | implicit_chat | geofence_auto
        section_name: str,
        nearest_milestone: str,
        lat: float,
        lng: float,
        altitude_m: float,
        speed_kmh: float,
        user_raw_text: str,
        ai_reflection: str = "",
        media_items: list[dict[str, Any]] | None = None,
        voice_clip_path: str = "",
        voice_emotion: str = "neutral",
        custom_tags: list[str] | None = None,
        importance: int | None = None,
    ) -> dict[str, Any]:
        verbatim = (
            extract_verbatim_ramble(user_raw_text, self._assistant_names)
            if source_mode == "explicit_journal"
            else user_raw_text.strip()
        )
        auto_tags, mood = infer_tags_and_mood(verbatim or ai_reflection, voice_emotion=voice_emotion)
        merged_tags = list(dict.fromkeys([*(custom_tags or []), *auto_tags]))
        if source_mode == "explicit_journal" and "随手记" not in merged_tags:
            merged_tags.insert(0, "随手记")

        imp = importance if importance is not None else (4 if source_mode == "explicit_journal" or mood == "mild_ams" else 3)

        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO memory_capsules (
                    trip_id, trip_day, source_mode, section_name, nearest_milestone,
                    lat, lng, altitude_m, speed_kmh, user_raw_text, ai_reflection,
                    mood_or_health_tag, tags, voice_clip_path, importance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.trip_id,
                    int(trip_day),
                    source_mode,
                    section_name,
                    nearest_milestone,
                    round(lat, 6),
                    round(lng, 6),
                    int(round(altitude_m)),
                    round(speed_kmh, 1),
                    verbatim,
                    ai_reflection.strip(),
                    mood,
                    ",".join(merged_tags),
                    voice_clip_path,
                    imp,
                ),
            )
            capsule_id = int(cur.lastrowid or 0)

            for m in media_items or []:
                conn.execute(
                    """
                    INSERT INTO capsule_media (
                        capsule_id, camera_slot, captured_at, image_path, thumb_data_url, vlm_summary
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        capsule_id,
                        m.get("camera_slot", "front"),
                        m.get("captured_at") or time.strftime("%Y-%m-%d %H:%M:%S"),
                        m.get("saved_path", ""),
                        m.get("data_url", ""),
                        m.get("vlm_summary", ""),
                    ),
                )

            # 同步写入旧表以保持 100% 向后兼容
            first_img = (media_items[0].get("saved_path", "") if media_items else "")
            conn.execute(
                """
                INSERT INTO trip_memories (
                    memory_type, lat, lng, altitude_m, nearest_milestone, image_path, ai_caption, user_utterance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_mode,
                    lat,
                    lng,
                    altitude_m,
                    nearest_milestone,
                    first_img,
                    ai_reflection.strip(),
                    verbatim,
                ),
            )
            conn.commit()

        return self.get_capsule(capsule_id) or {"id": capsule_id}

    def append_to_capsule(
        self,
        capsule_id: int,
        extra_user_text: str,
        extra_ai_reflection: str = "",
        extra_media: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """35 秒内跨轮补充碎碎念自动合并进同一时空胶囊。"""
        existing = self.get_capsule(capsule_id)
        if not existing:
            return None

        clean_extra = re.sub(r"^(哦对|对了|还有|再补一句|另外|顺便把)[，,：:\s]*", "", extra_user_text.strip()).strip()
        clean_extra = extract_verbatim_ramble(clean_extra, self._assistant_names)
        old_raw = existing.get("user_raw_text") or ""
        merged_raw = f"{old_raw} ｜ 补充：{clean_extra}" if old_raw else clean_extra

        old_ai = existing.get("ai_reflection") or ""
        merged_ai = f"{old_ai} {extra_ai_reflection}".strip() if extra_ai_reflection else old_ai

        new_tags, new_mood = infer_tags_and_mood(merged_raw)
        old_tags = [t for t in (existing.get("tags") or "").split(",") if t]
        all_tags = ",".join(dict.fromkeys([*old_tags, *new_tags]))
        mood = new_mood if existing.get("mood_or_health_tag") == "chill" else existing.get("mood_or_health_tag")

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE memory_capsules
                SET user_raw_text = ?, ai_reflection = ?, tags = ?, mood_or_health_tag = ?
                WHERE id = ?
                """,
                (merged_raw, merged_ai, all_tags, mood, capsule_id),
            )
            for m in extra_media or []:
                conn.execute(
                    """
                    INSERT INTO capsule_media (
                        capsule_id, camera_slot, captured_at, image_path, thumb_data_url, vlm_summary
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        capsule_id,
                        m.get("camera_slot", "front"),
                        m.get("captured_at") or time.strftime("%Y-%m-%d %H:%M:%S"),
                        m.get("saved_path", ""),
                        m.get("data_url", ""),
                        m.get("vlm_summary", ""),
                    ),
                )
            conn.commit()

        return self.get_capsule(capsule_id)

    def update_capsule_reflection(self, capsule_id: int, ai_reflection: str, vlm_summary: str = "") -> dict[str, Any] | None:
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                "UPDATE memory_capsules SET ai_reflection = ? WHERE id = ?",
                (ai_reflection.strip(), capsule_id),
            )
            if vlm_summary:
                conn.execute(
                    "UPDATE capsule_media SET vlm_summary = ? WHERE capsule_id = ?",
                    (vlm_summary.strip(), capsule_id),
                )
            conn.commit()
        return self.get_capsule(capsule_id)

    def update_capsule(
        self,
        capsule_id: int,
        user_raw_text: str | None = None,
        nearest_milestone: str | None = None,
        tags: str | None = None,
    ) -> dict[str, Any] | None:
        """在平板或网页手账库内直接修改录错的随手记文字、地标名或标签。"""
        existing = self.get_capsule(capsule_id)
        if not existing:
            return None
        new_text = user_raw_text.strip() if user_raw_text is not None else (existing.get("user_raw_text") or "")
        new_spot = (
            nearest_milestone.strip()
            if nearest_milestone is not None
            else (existing.get("nearest_milestone") or "")
        )
        if tags is not None:
            new_tags = ",".join(t.strip() for t in tags.split(",") if t.strip())
        else:
            inferred_tags, _ = infer_tags_and_mood(new_text)
            old_tags = [t for t in (existing.get("tags") or "").split(",") if t]
            new_tags = ",".join(dict.fromkeys([*old_tags, *inferred_tags]))

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE memory_capsules
                SET user_raw_text = ?, nearest_milestone = ?, tags = ?
                WHERE id = ?
                """,
                (new_text, new_spot, new_tags, capsule_id),
            )
            conn.commit()
        return self.get_capsule(capsule_id)

    def delete_capsule(self, capsule_id: int) -> bool:
        """删除某条录错或测试产生的手账胶囊（级联清理关联媒体记录）。"""
        with connect_memory_db(self.db_path) as conn:
            conn.execute("DELETE FROM capsule_media WHERE capsule_id = ?", (capsule_id,))
            cur = conn.execute("DELETE FROM memory_capsules WHERE id = ?", (capsule_id,))
            conn.commit()
            return (cur.rowcount or 0) > 0

    def get_capsule(self, capsule_id: int) -> dict[str, Any] | None:
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM memory_capsules WHERE id = ?", (capsule_id,)).fetchone()
            if not row:
                return None
            mrows = conn.execute(
                "SELECT camera_slot, captured_at, image_path, thumb_data_url, vlm_summary FROM capsule_media WHERE capsule_id = ? ORDER BY id ASC",
                (capsule_id,),
            ).fetchall()
        item = dict(row)
        item["media"] = [dict(m) for m in mrows]
        return item

    def list_capsules(self, limit: int = 15, trip_day: int | None = None) -> list[dict[str, Any]]:
        with connect_memory_db(self.db_path) as conn:
            if trip_day is not None:
                rows = conn.execute(
                    "SELECT * FROM memory_capsules WHERE trip_id = ? AND trip_day = ? ORDER BY id DESC LIMIT ?",
                    (self.trip_id, trip_day, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_capsules WHERE trip_id = ? ORDER BY id DESC LIMIT ?",
                    (self.trip_id, limit),
                ).fetchall()

            result: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                mrows = conn.execute(
                    "SELECT camera_slot, captured_at, image_path, thumb_data_url, vlm_summary FROM capsule_media WHERE capsule_id = ? ORDER BY id ASC",
                    (r["id"],),
                ).fetchall()
                item["media"] = [dict(m) for m in mrows]
                result.append(item)
        return result

    def export_trip_journal_markdown(self) -> Path:
        """导出带精确时间戳（可直接对齐 DJI Action 5 Pro / Flip 素材）与海拔坐标的《G318 个人行车手账》。"""
        with connect_memory_db(self.db_path) as conn:
            chronicles = conn.execute(
                "SELECT * FROM daily_chronicles WHERE trip_id = ? ORDER BY trip_day ASC",
                (self.trip_id,),
            ).fetchall()
            capsules = conn.execute(
                "SELECT * FROM memory_capsules WHERE trip_id = ? ORDER BY trip_day ASC, id ASC",
                (self.trip_id,),
            ).fetchall()

            media_by_cid: dict[int, list[dict[str, Any]]] = {}
            for m in conn.execute("SELECT * FROM capsule_media ORDER BY id ASC").fetchall():
                media_by_cid.setdefault(m["capsule_id"], []).append(dict(m))

        lines = [
            f"# 《TrailMate 手账 · G318 个人时空碎碎念与影像场记》({self.trip_id})",
            "",
            "> 自动由 **TrailMate Agent 2.0** 生成。每条记录的时间戳与 WGS-84 坐标可直接作为 **DJI Action 5 Pro / DJI Flip** 素材场记索引。",
            "",
        ]

        chron_map = {int(c["trip_day"]): dict(c) for c in chronicles}
        days = sorted({*chron_map.keys(), *(int(c["trip_day"]) for c in capsules)}) or [1]

        for d in days:
            ch = chron_map.get(d)
            span = f" · {ch['route_span']}" if ch and ch.get("route_span") else ""
            lines.append(f"## Day {d}{span}")
            if ch:
                lines.append(f"- **当日最高海拔**：`{ch['max_altitude_m']}m`")
                lines.append(f"- **旅伴共同记忆摘要**：{ch['summary_text']}")
            lines.append("")

            day_caps = [dict(c) for c in capsules if int(c["trip_day"]) == d]
            if not day_caps:
                lines.append("_当日暂无手账胶囊记录。_")
                lines.append("")
                continue

            for cap in day_caps:
                lines.append(
                    f"### 📍 [{cap['created_at']}] {cap['nearest_milestone'] or 'G318沿线'} · 海拔 `{cap['altitude_m']}m`"
                )
                lines.append(
                    f"- **坐标**：`{cap['lat']:.5f}N, {cap['lng']:.5f}E` | **路段**：{cap['section_name']} | **标签**：`{cap['tags'] or '旅途记录'}`"
                )
                if cap["user_raw_text"]:
                    lines.append(f"- **车主原话碎碎念**：「{cap['user_raw_text']}」")
                if cap["ai_reflection"]:
                    lines.append(f"- **副驾{self.assistant_name}回应**：{cap['ai_reflection']}")
                if cap["voice_clip_path"]:
                    lines.append(f"- **原声切片留存**：`{cap['voice_clip_path']}`")
                for m in media_by_cid.get(cap["id"], []):
                    lines.append(
                        f"- **机位 `{m['camera_slot']}` 锁帧时刻 `{m['captured_at']}`**：`{m['image_path']}`"
                    )
                lines.append("")

        self.journals_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.journals_dir / f"{self.trip_id}_journal.md"
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return out_path
