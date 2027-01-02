"""
L2 跨天旅程编年史 + L3 车主画像与共同梗库 + 混合时空召回引擎 (MemoryRecallEngine)：
- L2 (`daily_chronicles`): 每日 ~200 字共同经历摘要全量常驻背景，确保 Day 1 ~ Day 10 跨天不断片；
- L3 (`companion_memories`): 持久化车主聊天偏好、高反基线与旅途专属共同梗（如“黑牦牛”）；
- 混合召回 (`recall_for_turn`): 按时间、当前地标、高反关联与关键词动态唤醒 L1/L2/L3 记忆，并向 HUD 输出 `memory_recall_badge` 微标。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from ..roadbook.china_geo_catalog import expand_roadtrip_query_terms, score_text_bm25_hybrid
from .boundaries import allowed, blocked_words
from .trip_state import connect_memory_db


class MemoryRecallEngine:
    def __init__(self, db_path: Path, trip_id: str) -> None:
        self.db_path = db_path
        self.trip_id = trip_id

    # ---------------- L2 跨天旅程编年史 ----------------
    def upsert_daily_chronicle(
        self,
        trip_day: int,
        summary_text: str,
        route_span: str = "",
        max_altitude_m: int = 0,
        capsule_count: int = 0,
        refined_by_cloud: bool = False,
        trip_date: str | None = None,
    ) -> dict[str, Any]:
        date_str = trip_date or time.strftime("%Y-%m-%d")
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO daily_chronicles (
                    trip_id, trip_day, trip_date, route_span, max_altitude_m,
                    capsule_count, summary_text, refined_by_cloud, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
                ON CONFLICT(trip_id, trip_day) DO UPDATE SET
                    route_span = CASE WHEN excluded.route_span != '' THEN excluded.route_span ELSE daily_chronicles.route_span END,
                    max_altitude_m = MAX(daily_chronicles.max_altitude_m, excluded.max_altitude_m),
                    capsule_count = MAX(daily_chronicles.capsule_count, excluded.capsule_count),
                    summary_text = excluded.summary_text,
                    refined_by_cloud = MAX(daily_chronicles.refined_by_cloud, excluded.refined_by_cloud),
                    updated_at = datetime('now', 'localtime')
                """,
                (
                    self.trip_id,
                    int(trip_day),
                    date_str,
                    route_span,
                    int(max_altitude_m),
                    int(capsule_count),
                    summary_text.strip(),
                    1 if refined_by_cloud else 0,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM daily_chronicles WHERE trip_id = ? AND trip_day = ?",
                (self.trip_id, int(trip_day)),
            ).fetchone()
        return dict(row) if row else {}

    def recorded_days(self):
        with connect_memory_db(self.db_path) as conn:
            return [r[0] for r in conn.execute("""
                SELECT trip_day FROM timeline_events WHERE trip_id=?
                UNION SELECT trip_day FROM memory_capsules WHERE trip_id=?
                UNION SELECT trip_day FROM dialogue_turns WHERE trip_id=? ORDER BY trip_day
            """, (self.trip_id,) * 3)]

    def list_chronicles(self) -> list[dict[str, Any]]:
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM daily_chronicles WHERE trip_id = ? ORDER BY trip_day ASC",
                (self.trip_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def build_deterministic_day_summary(self, trip_day: int) -> dict[str, Any] | None:
        """确定性本地草拟某天的《Day N 共同经历摘要》（融合事件时间轴 + 手账胶囊 + 对话，离线 L3 无需大模型也能 100% 归纳跨天记忆）。"""
        with connect_memory_db(self.db_path) as conn:
            caps = conn.execute(
                "SELECT * FROM memory_capsules WHERE trip_id = ? AND trip_day = ? ORDER BY id ASC",
                (self.trip_id, int(trip_day)),
            ).fetchall()
            turns = conn.execute(
                "SELECT role, spoken_text FROM dialogue_turns WHERE trip_id = ? AND trip_day = ? ORDER BY id ASC",
                (self.trip_id, int(trip_day)),
            ).fetchall()
            tl_events = conn.execute(
                "SELECT * FROM timeline_events WHERE trip_id = ? AND trip_day = ? ORDER BY id ASC",
                (self.trip_id, int(trip_day)),
            ).fetchall()

            blocked = blocked_words(conn, self.trip_id)
        turns = [t for t in turns if allowed(t["spoken_text"] or "", blocked)]
        caps = [c for c in caps if allowed(str(dict(c)), blocked)]
        tl_events = [e for e in tl_events if allowed(str(dict(e)), blocked)]
        if not caps and not turns and not tl_events:
            return None

        sections = list(dict.fromkeys(c["section_name"] for c in caps if c["section_name"]))
        milestones = list(
            dict.fromkeys(
                [c["nearest_milestone"] for c in caps if c["nearest_milestone"]]
                + [ev["location_name"] for ev in tl_events if ev["location_name"]]
            )
        )
        max_alt = max(
            [int(c["altitude_m"] or 0) for c in caps]
            + [int(ev["altitude_m"] or 0) for ev in tl_events]
            + [0]
        )
        route_span = (
            " ➔ ".join(sections[:3])
            if sections
            else ("途经 " + "、".join(milestones[:3]) if milestones else "自驾推进段")
        )

        highlights: list[str] = []
        for c in caps:
            raw = (c["user_raw_text"] or "").strip()
            if raw:
                spot = c["nearest_milestone"] or "路上"
                highlights.append(f"在{spot}({c['altitude_m']}m)车主记录「{raw[:36]}」")
            elif c["ai_reflection"]:
                highlights.append(f"打卡{c['nearest_milestone']}({c['altitude_m']}m)")

        for ev in tl_events:
            if ev["event_type"] in ("route_change", "maneuver_highlight", "milestone_pass") and len(highlights) < 4:
                highlights.append(f"{ev['title']}({(ev['summary'] or '')[:32]})")

        # Include one photographed view even on days with many spoken entries.
        for ev in reversed(tl_events):
            if ev["starred"] and ev["photo_path"] and "视觉发现" in ev["title"]:
                detail = (ev["summary"] or "").split("] ", 1)[-1]
                highlights.insert(min(3, len(highlights)), f"在{ev['location_name']}收藏了画面「{detail[:50]}」")
                break

        if not highlights and turns:
            user_lines = [t["spoken_text"] for t in turns if t["role"] == "user" and t["spoken_text"]]
            if user_lines:
                highlights.append(f"一路聊了{len(user_lines)}轮（曾聊到：{user_lines[-1][:32]}）")

        ams_caps = [c for c in caps if c["mood_or_health_tag"] == "mild_ams"]
        health_note = f"；注意当日在{ams_caps[-1]['nearest_milestone']}曾有轻微高反体感" if ams_caps else ""

        summary = (
            f"Day{trip_day}({route_span}，最高海拔{max_alt}m)："
            + ("；".join(highlights[:4]) or "平稳巡航推进")
            + health_note
            + "。"
        )
        return self.upsert_daily_chronicle(
            trip_day=trip_day,
            trip_date=tl_events[0]["event_time"][:10] if tl_events else None,
            summary_text=summary,
            route_span=route_span,
            max_altitude_m=max_alt,
            capsule_count=len(caps),
            refined_by_cloud=False,
        )

    # ---------------- L3 车主画像与共同梗库 ----------------
    def upsert_companion_memory(
        self,
        category: str,  # user_preference | health_baseline | inside_joke
        mem_key: str,
        content: str,
        origin_day: int = 1,
        confidence: float = 0.88,
    ) -> None:
        scoped_key = mem_key if mem_key.startswith(f"{self.trip_id}:") else f"{self.trip_id}:{mem_key}"
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO companion_memories (trip_id, category, mem_key, content, origin_day, confidence)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(mem_key) DO UPDATE SET
                    trip_id = excluded.trip_id,
                    category = excluded.category,
                    origin_day = excluded.origin_day,
                    content = excluded.content,
                    confidence = MAX(companion_memories.confidence, excluded.confidence)
                """,
                (self.trip_id, category, scoped_key, content.strip(), int(origin_day), confidence),
            )
            conn.commit()

    def forget_preference(self, subject: str) -> None:
        if not subject:
            return
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id,content FROM companion_memories WHERE trip_id=? AND category='user_preference'",
                (self.trip_id,),
            )
            ids = []
            for row in rows:
                value = re.sub(r"^车主偏好：(我不喜欢|我喜欢|我偏爱|我习惯|我讨厌|我爱|别跟我讲)", "", row["content"])
                if value.strip(" ，。") in {subject, "喝" + subject, "吃" + subject, "听" + subject}:
                    ids.append((row["id"],))
            conn.executemany("DELETE FROM companion_memories WHERE id=?", ids)

    def list_companion_memories(self) -> list[dict[str, Any]]:
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM companion_memories WHERE trip_id = ? ORDER BY id DESC",
                (self.trip_id,),
            ).fetchall()
            blocked = blocked_words(conn, self.trip_id)
        items = []
        for row in rows:
            item = dict(row)
            # Earlier versions injected this model into the template, even for other vehicles.
            # Preserve the original quote and the source record on disk.
            if item["mem_key"].endswith(":joke_vehicle_nickname"):
                item["content"] = item["content"].replace(
                    "车主给这台捷途旅行者起了专属外号叫", "这辆车的外号是", 1
                )
            if allowed(item["content"], blocked):
                items.append(item)
        return items

    def mark_joke_recalled(self, mem_key: str) -> None:
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                "UPDATE companion_memories SET last_recalled_at = datetime('now', 'localtime') WHERE mem_key = ?",
                (mem_key,),
            )
            conn.commit()

    # ---------------- 预囤天气路况缓存 ----------------
    def set_prefetch_cache(self, cache_key: str, target_name: str, payload_text: str, ttl_minutes: int = 180) -> None:
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO prefetch_cache (cache_key, target_name, payload_text, fetched_at, expires_at)
                VALUES (?, ?, ?, datetime('now', 'localtime'), datetime('now', 'localtime', ?))
                """,
                (cache_key, target_name, payload_text, f"+{int(ttl_minutes)} minutes"),
            )
            conn.commit()

    def ahead_key(self, node: dict[str, Any]) -> str:
        return json.dumps([self.trip_id, node.get("id"), node.get("name"), node.get("lat"), node.get("lng")])

    def get_active_prefetch_brief(self, ahead: list[dict[str, Any]]) -> str:
        keys = [self.ahead_key(node) for node in ahead[:2]]
        if not keys:
            return ""
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT cache_key, target_name, payload_text
                FROM prefetch_cache
                WHERE expires_at > datetime('now', 'localtime') AND cache_key IN (?, ?)
                """,
                (keys[0], keys[-1]),
            ).fetchall()
        by_key = {r["cache_key"]: f"{r['target_name']}:{r['payload_text']}" for r in rows}
        return "；".join(by_key[k] for k in keys if k in by_key)

    # ---------------- 核心：单轮混合时空记忆召回 ----------------
    def recall_for_turn(
        self,
        user_text: str,
        current_day: int,
        current_alt_m: float,
        current_section: str,
        is_proactive_icebreak: bool = False,
        rich_mode: bool = True,
        joke_filter=None,
    ) -> dict[str, Any]:
        """
        为快脑组装跨天长期记忆块，并在触发历史回忆/共同梗时产出 HUD 微标 `recall_badge`：
        - `rich_mode=True` (高速大模型): 注入最多 12 天完整编年史 + 当日最新 6 条行程时间线胶囊 + Top-6 关联历史胶囊(160字原话) + 10条画像偏好 + 6个共同梗；
        - `rich_mode=False` (极弱网/轻量端侧): 紧凑 Top-3 召回。
        """
        chronicles = self.list_chronicles()
        past_chronicles = [c for c in chronicles if int(c["trip_day"]) < current_day]

        with connect_memory_db(self.db_path) as conn:
            blocked = blocked_words(conn, self.trip_id)
        past_chronicles = [c for c in past_chronicles if allowed(c["summary_text"], blocked)]
        companion_items = self.list_companion_memories()
        companion_items = [m for m in companion_items if int(m["origin_day"] or 1) <= current_day]
        jokes = [m for m in companion_items if m["category"] == "inside_joke"]
        if joke_filter:
            jokes = [j for j in jokes if joke_filter(j["content"])]
        prefs = [m for m in companion_items if m["category"] != "inside_joke"]

        # An explicit interest in this turn outranks unrelated recent preferences.
        query_pairs = {user_text[i:i+2] for i in range(len(user_text)-1)}
        def relevance(m):
            body=m["content"].removeprefix("车主偏好：")
            return (sum(pair in body for pair in query_pairs),m["origin_day"] or 1)
        prefs.sort(key=relevance,reverse=True)
        if not is_proactive_icebreak:
            jokes.sort(key=relevance,reverse=True)

        cap_scan_limit = 80 if rich_mode else 40
        with connect_memory_db(self.db_path) as conn:
            all_caps = conn.execute(
                "SELECT * FROM memory_capsules WHERE trip_id = ? ORDER BY id DESC LIMIT ?",
                (self.trip_id, cap_scan_limit),
            ).fetchall()
            views = []
            if re.search("风景|景色|景观|窗外|拍到|看到了|看到过|星标|收藏|雪山|彩虹|晚霞|经幡|云海", user_text):
                target = current_day - 2 if "前天" in user_text else current_day - 1 if "昨天" in user_text else current_day
                first = target if re.search("今天|刚才|昨天|前天", user_text) else 1
                views = conn.execute(
                    """SELECT trip_day,event_time,location_name,summary,title FROM timeline_events
                       WHERE trip_id=? AND trip_day BETWEEN ? AND ? AND starred=1
                       AND title LIKE '%视觉发现%' AND photo_path!=''
                       ORDER BY trip_day DESC,event_time DESC,id DESC LIMIT 30""",
                    (self.trip_id, first, target),
                ).fetchall()
                views.sort(key=lambda v: sum(pair in (v["summary"] or "") + v["title"] for pair in query_pairs), reverse=True)
            today_tl_rows = conn.execute(
                """
                SELECT event_time, title, location_name, altitude_m, summary, photo_path
                FROM timeline_events
                WHERE trip_id = ? AND trip_day = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (self.trip_id, int(current_day), 20 if rich_mode else 8),
            ).fetchall()

        all_caps = [r for r in all_caps if allowed(str(dict(r)), blocked)]
        views = [r for r in views if allowed(str(dict(r)), blocked)]
        today_tl_rows = [r for r in today_tl_rows if allowed(str(dict(r)), blocked)]
        today_caps = [dict(r) for r in all_caps if int(r["trip_day"] or 1) == current_day][: (6 if rich_mode else 2)]
        today_ids = {int(c["id"]) for c in today_caps}

        # BM25 + 领域同义词簇 + 高反身体关联混合评分召回历史 L1 胶囊（解决口语提问与历史原话用词不一致漏召回）
        exact_terms, synonym_terms = expand_roadtrip_query_terms(user_text)
        wants_past = any(
            k in user_text for k in ("昨天", "前天", "之前", "上次", "记得", "聊过", "拍过", "第几天", "一路", "回忆", "那会儿", "那天")
        )

        blobs = [
            f"{r['nearest_milestone'] or ''} {r['section_name'] or ''} {r['user_raw_text'] or ''} {r['ai_reflection'] or ''} {r['tags'] or ''}"
            for r in all_caps
        ]
        doc_freq: dict[str, int] = {}
        for term in exact_terms:
            tl = term.lower()
            doc_freq[tl] = sum(1 for b in blobs if tl in b.lower())

        scored_caps: list[tuple[float, dict[str, Any]]] = []
        for r, blob in zip(all_caps, blobs):
            c = dict(r)
            score = score_text_bm25_hybrid(
                blob,
                exact_terms=exact_terms,
                synonym_terms=synonym_terms,
                doc_freq=doc_freq,
                total_docs=max(1, len(all_caps)),
            )
            if current_alt_m >= 3950 and c.get("mood_or_health_tag") == "mild_ams":
                score += 3.0
            if wants_past and int(c.get("trip_day", 1)) < current_day:
                score += 3.0
            if is_proactive_icebreak and int(c.get("importance", 3)) >= 4:
                score += 2.0
            if score > 0:
                scored_caps.append((score, c))

        scored_caps.sort(key=lambda x: (x[0], x[1]["id"]), reverse=True)
        top_limit = 6 if rich_mode else 3
        top_caps = [c for _, c in scored_caps[:top_limit]]

        prompt_sections: list[str] = []
        if views:
            lines = [
                f"第{v['trip_day']}天 {v['event_time'][-8:-3]} {v['location_name']} {(v['summary'] or '')[:140]}"
                for v in views[:3 if rich_mode else 1]
            ]
            prompt_sections.append("[已收藏的历史画面，非现场实况，描述可能有误]\n" + "\n".join(lines))
        recall_badge: dict[str, Any] | None = None

        chron_limit = 12 if rich_mode else 6
        if past_chronicles:
            chron_lines = [f"- {c['summary_text']}" for c in past_chronicles[-chron_limit:]]
            prompt_sections.append("[L2 跨天共同旅程编年史]\n" + "\n".join(chron_lines))
            if wants_past or is_proactive_icebreak:
                latest_past = past_chronicles[-1]
                recall_badge = {
                    "label": f"✦ Day {latest_past['trip_day']} 共同旅途记忆",
                    "day": latest_past["trip_day"],
                    "detail": latest_past["summary_text"][:56],
                }

        pref_limit = 10 if rich_mode else 4
        joke_limit = 6 if rich_mode else 2
        if prefs or jokes:
            p_lines = [f"- [{m['category']}] {m['content']}" for m in prefs[:pref_limit]]
            for jk in jokes[:joke_limit]:
                p_lines.append(f"- [我们俩的专属梗·Day{jk['origin_day']}] {jk['content']}")
                if (is_proactive_icebreak or wants_past or any(w in user_text for w in ("车", "旅行者", "梗", "外号"))) and not recall_badge:
                    recall_badge = {
                        "label": f"✦ Day {jk['origin_day']} 专属共同梗",
                        "day": jk["origin_day"],
                        "detail": jk["content"][:48],
                    }
            prompt_sections.append("[L3 车主画像与共同梗库]\n" + "\n".join(p_lines))

        text_clip = 160 if rich_mode else 64
        if today_tl_rows:
            tl_lines = []
            for ev in reversed(today_tl_rows):
                hhmm = str(ev["event_time"] or "")[-8:-3] or "--:--"
                pic_tag = "📷" if ev["photo_path"] else ""
                tl_lines.append(
                    f"- {hhmm} [{ev['title']}] @{ev['location_name']}({int(ev['altitude_m'] or 0)}m){pic_tag}: {(ev['summary'] or '')[: (115 if rich_mode else 58)]}"
                )
            prompt_sections.append(
                f"[今日 Day{current_day} 事件时间轴（可调用 recall_timeline_moment 查原话与照片）]\n" + "\n".join(tl_lines)
            )
        if rich_mode and today_caps:
            t_lines = [
                f"- [{c.get('created_at','')[-8:]}] @{c['nearest_milestone']}({c['altitude_m']}m): 车主记「{(c['user_raw_text'] or c['ai_reflection'] or '')[:text_clip]}」"
                for c in reversed(today_caps)
            ]
            prompt_sections.append(f"[今日 Day{current_day} 实时旅途足迹]\n" + "\n".join(t_lines))

        extra_recalled = [c for c in top_caps if not (rich_mode and int(c["id"]) in today_ids)]
        if extra_recalled:
            c_lines = [
                f"- Day{c['trip_day']} @{c['nearest_milestone']}({c['altitude_m']}m): 车主曾记「{(c['user_raw_text'] or c['ai_reflection'] or '')[:text_clip]}」"
                for c in extra_recalled
            ]
            prompt_sections.append("[L1 关联时空碎碎念胶囊]\n" + "\n".join(c_lines))

        if top_caps and not recall_badge and (int(top_caps[0]["trip_day"]) < current_day or wants_past):
            tc = top_caps[0]
            recall_badge = {
                "label": f"✦ Day {tc['trip_day']} {tc['nearest_milestone']}记忆",
                "day": tc["trip_day"],
                "detail": (tc["user_raw_text"] or tc["ai_reflection"] or "")[:48],
            }

        return {
            "memory_prompt": "\n".join(prompt_sections),
            "recall_badge": recall_badge,
            "recalled_capsules": top_caps,
            "past_chronicles_count": len(past_chronicles),
            "inside_jokes": jokes[:24] if is_proactive_icebreak else jokes[:joke_limit],
        }
