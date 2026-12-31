"""Offline trip stories, opt-in activities and a diary derived from actual records."""

import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from ..memory.boundaries import PRIVATE, withdrawal
from ..memory import connect_memory_db
from .conversation import ASIDE, INVITE, topic_plan
from .conversation_return import ConversationReturn
from .gatekeeper import ProactiveCandidate
from .presence import PHRASES, QUIET, RISK
from .rapport import Rapport
from .relationship import ASK, Relationship
from . import continuity
from .musing import Musing


class TripCompanion:
    questions = (
        ("山", "海", "如果有一周假期，你想住在山里，还是海边？"),
        ("日出", "日落", "只能留下一张照片，你选日出还是日落？"),
        ("老街", "草原", "下一张明信片，你选老街还是草原？"),
        ("帐篷", "木屋", "想象一下今晚的星空，你选帐篷还是木屋？"),
    )
    wishes = (
        "收藏今天第一张沿途照片",
        "收集两个不同地点的照片",
        "给今天留一张傍晚的照片",
    )

    def __init__(self, db: Path, trip: str, *, relationship_enabled=False, musing_persona=None):
        self.db, self.trip = db, trip
        self.continuity_enabled = False
        self.rapport = Rapport(self)
        self.relationship = Relationship(self) if relationship_enabled else None
        self.returns = ConversationReturn(self)
        self.musing = Musing(self, musing_persona) if musing_persona else None
        self.last_subject = ""
        self.radio = False
        self.next_radio = 0.0
        self.station = 0
        self.quiet_until = 0.0
        self.game = None
        self.game_until = 0.0
        self.last_question = int(self.get(0, "setting", "question") or "-1")
        self._spent_day = None
        self.preference = self.get(0, "setting", "pace") or "自动"
        self.affinity = int(self.get(0, "setting", "affinity") or 0)
        self.feedback_at = float(self.get(0, "setting", "feedback_at") or 0)
        # Legacy negative values came from silence, not explicit dislike.
        if not self.feedback_at and self.affinity < 0:
            self.affinity = 0
        self.topic_scores = {}
        with connect_memory_db(self.db) as conn:
            for topic, weight in conn.execute(
                "SELECT tag,body FROM companion_notes WHERE trip_id=? AND day=0 AND kind='interest'", (trip,)
            ):
                self.topic_scores[topic] = int(weight)

    def get(self, day, kind, tag):
        with connect_memory_db(self.db) as conn:
            row = conn.execute(
                "SELECT body FROM companion_notes WHERE trip_id=? AND day=? AND kind=? AND tag=?",
                (self.trip, day, kind, tag),
            ).fetchone()
        return row[0] if row else ""

    def save(self, day, kind, tag, body, *, nonblocking=False):
        with connect_memory_db(self.db, nonblocking=nonblocking) as conn:
            conn.execute(
                "INSERT INTO companion_notes(trip_id,day,kind,tag,body) VALUES(?,?,?,?,?) "
                "ON CONFLICT(trip_id,day,kind,tag) DO UPDATE SET body=excluded.body",
                (self.trip, day, kind, tag, body),
            )
            conn.commit()

    @property
    def rest_until(self):
        presence = self.rapport.presence
        return max(self.quiet_until, presence.until if presence.mood == "care" else 0)

    @property
    def pace(self):
        elapsed = max(0, time.time() - self.feedback_at)
        remaining = max(0, abs(self.affinity) - int(elapsed // 1800))
        return {"少聊": 1.8, "多聊": 0.8}.get(
            self.preference, 1 + remaining * (0.1 if self.affinity < 0 else -0.1)
        )

    def learn(self, topic, change):
        if not topic:
            return
        value = max(-3, min(3, self.topic_scores.get(topic, 0) + change))
        self.topic_scores[topic] = value
        try:
            self.save(0, "interest", topic, str(value), nonblocking=True)
        except sqlite3.OperationalError:
            # A locked diary must not interrupt the driver's turn.
            pass

    def feedback(self, answered):
        elapsed = max(0, time.time() - self.feedback_at)
        decay = min(abs(self.affinity), int(elapsed // 1800))
        self.affinity += decay if self.affinity < 0 else -decay
        self.affinity = max(-3, min(2, self.affinity + (1 if answered else -1)))
        self.feedback_at = time.time()
        # Unanswered questions affect this session only. Persist positive engagement.
        if answered:
            try:
                self.save(0, "setting", "feedback_at", str(self.feedback_at), nonblocking=True)
                self.save(0, "setting", "affinity", str(max(0, self.affinity)), nonblocking=True)
            except sqlite3.OperationalError:
                pass

    def resolve_withdrawal(self, text):
        if text.strip(" ，。！？!?~") in ("这事别记了", "这件事别记了", "忘掉这件事") and self.last_subject:
            return "忘掉" + self.last_subject
        return text

    def listen(self, text, bb, emotion, now, *, continuity_persona="buddy"):
        is_question = bool(
            re.search(r"[？?]|(?:吗|么|啥|什么|能不能|怎么看)[。！ ]*$", text)
        )
        text = text.removeprefix("(车主声音略显疲惫) ").strip(" ，。！？!?~")
        text = self.resolve_withdrawal(text)
        if self.musing and not is_question and bb.trip_id == self.trip and self.musing.forget_design(text):
            return "好，这个配色就不留了。"
        if self.relationship and not is_question and bb.trip_id == self.trip:
            if reply := self.relationship.forget(text):
                if self.musing:
                    self.musing.clear()
                return reply
        pref = re.fullmatch(r"我(?:喜欢|不喜欢|偏爱|爱喝|爱听)([^，。！？]{2,20})", text)
        self.last_subject = pref[1] if pref else ""
        muted = tuple(self.rapport.state["muted"])
        self.rapport.observe(text, bb.trip_day)
        if self.relationship and tuple(self.rapport.state["muted"]) != muted:
            self.relationship.refresh()
        if PRIVATE.search(text) or withdrawal(text):
            if self.musing:
                self.musing.clear()
            self.returns.clear()
            if PRIVATE.search(text):
                return "好，这件事不再拿来聊。" if withdrawal(text) else "好，这句话不提炼成偏好。"
        try:
            self.returns.observe(text, bb.trip_day, now)
        except sqlite3.OperationalError:
            pass
        presence = self.rapport.presence
        presence.observe(text, emotion == "tired", now)
        if QUIET.fullmatch(text) or presence.current(now) == "care":
            self.game = None
        if QUIET.fullmatch(text):
            if self.musing:
                self.musing.clear()
            self.quiet_until = max(self.quiet_until, now + 900)
            return "好。"
        if self.musing:
            if reply := self.musing.listen(text, bb, now, continuity_persona, is_question):
                return reply
        if (self.relationship and ASK.fullmatch(text) and bb.cognitive_load == "low"
                and not bb.quiet_remaining_min and now >= self.rest_until and bb.trip_id == self.trip):
            return self.relationship.describe(bb.trip_day)
        if text in ("重置聊天兴趣", "恢复聊天兴趣"):
            self.returns.clear()
            with connect_memory_db(self.db) as conn:
                conn.execute("DELETE FROM companion_notes WHERE trip_id=? AND kind IN "
                             "('interest','conversation_subject','conversation_used')", (self.trip,))
            self.topic_scores.clear()
            self._spent_day = None
            return "好，这趟路聊什么，我们重新慢慢摸索。"
        if text in ("开始三日明信片", "放弃三日明信片", "三日明信片进度"):
            if (
                text.startswith("开始")
                and self.postcard(bb.trip_day)["status"] == "active"
            ):
                return self.postcard(bb.trip_day)["line"]
            if not text.endswith("进度"):
                self.save(
                    bb.trip_day,
                    "goal",
                    "postcard",
                    "开始" if text.startswith("开始") else "放弃",
                )
            return self.postcard(bb.trip_day)["line"]
        if now >= self.game_until:
            self.game = None
        if re.search("别烦我|让我缓缓", text):
            self.quiet_until = max(self.quiet_until, now + 900)
            self.game = None
        if re.search("(关闭|关掉|退出|停止|别播|停掉)(公路)?电台", text):
            self.radio = False
            return "电台关了。"
        if text in ("结束游戏", "退出游戏", "不玩了", "停止游戏"):
            self.game = None
            return "好，这局就到这里。"
        for command, setting in (
            ("少说一点", "少聊"),
            ("多聊一点", "多聊"),
            ("恢复默认频率", "自动"),
        ):
            if text == command:
                self.preference = setting
                self.save(0, "setting", "pace", setting)
                if setting == "自动":
                    self.affinity = 0
                    self.save(0, "setting", "affinity", "0")
                return f"聊天频率已调为{setting}。"
        if re.fullmatch("(给我)?(打开|开启|开|来|听)(一会儿|一下)?(公路)?电台", text):
            self.radio, self.next_radio, self.game = True, now + 60, None
            return "公路电台已开启，路况平稳时我会播一小段。说关闭电台就能停。"
        if text in ("旅行关键词", "玩旅行关键词", "三个词"):
            if bb.cognitive_load != "low" or now < self.rest_until:
                return "等路况和状态都合适了再玩吧。"
            self.radio = False
            self.game_until = now + 300
            self.game = "keywords"
            return "给今天挑三个词吧。说关键词，再说你的三个词。"
        if (
            self.game == "keywords"
            and text.startswith("关键词")
            and bb.cognitive_load == "low"
        ):
            words = re.split(r"[、，, ]+", text[3:].strip(" ，、"))
            if len(words) != 3 or not all(0 < len(w) <= 12 for w in words):
                return "没听清三个词，想再试时可以用顿号隔开。"
            self.save(bb.trip_day, "keywords", "today", "、".join(words))
            self.game = None
            return "今天的三个词已经收进日记啦。"
        if text in ("玩个游戏", "来个游戏", "换一题", "下一题", "玩二选一"):
            if bb.cognitive_load != "low" or now < self.rest_until:
                return "等路况和状态都合适了再玩吧。"
            self.radio = False
            self.last_question = (self.last_question + 1) % len(self.questions)
            self.game_until = now + 300
            self.save(0, "setting", "question", str(self.last_question))
            self.game = self.questions[self.last_question]
            return self.game[2]
        if isinstance(self.game, tuple) and bb.cognitive_load == "low":
            a, b, question = self.game
            for i, choice in enumerate((a, b)):
                if text in (
                    choice,
                    "我选" + choice,
                    "选" + choice,
                    ("第一个", "第二个")[i],
                    {"山": "山里", "海": "海边"}.get(choice, choice),
                ):
                    self.save(bb.trip_day, "game", question, choice)
                    self.game = None
                    return f"记下了，你选了{choice}。想继续就说换一题。"
        if not is_question and not RISK.search(text) and not re.search("没|如果|希望|想|可能|不是|差点|据说|听说", text):
            done = re.fullmatch(r"(?:我|我们|咱们)?(?:今天|昨天)?(?:终于|刚刚|已经)?(?:拍到|看到|见到)了?(.{1,24}?)了?", text)
            if done:
                tag = re.sub(r"^(?:那|这|一)(?:道|只|片|座|场|朵|群|条|个)", "", done[1].strip(" ，。！"))
                with connect_memory_db(self.db) as conn:
                    row = conn.execute(
                        "SELECT id FROM companion_notes WHERE trip_id=? AND kind='thread' AND tag=? AND day<=? "
                        "ORDER BY id DESC LIMIT 1", (self.trip, tag, bb.trip_day)
                    ).fetchone()
                if row:
                    self.save(bb.trip_day, "fulfilled", str(row[0]), tag)
        match = re.search(
            r"(?:我们约好|咱们约好|我想看到|我想看见|我希望看到|我想拍到?|以后叫它|咱们叫它|我们打赌)(.{1,36})",
            text,
        )
        if match:
            tag = re.sub(r"^(一起|能|去|找|看|看到|一片|一座|的)+", "", match[1]).strip(
                "，。 "
            )
            if (
                tag
                and not is_question
                and not RISK.search(text)
                and not re.search(
                    "提醒|帮我|打开|设置|改道|切换|拍个?照|手机号|密码|身份证|住址",
                    text,
                )
                and not re.search(r"[？?]|不想|别再|不要|[0-9]{5}", text)
            ):
                self.last_subject = tag
                self.save(bb.trip_day, "thread", tag, text[:90])
                self.save(bb.trip_day, "origin", tag, bb.current_section or "")
        if self.continuity_enabled and continuity_persona and emotion != "tired":
            return continuity.respond(self, text, bb, now, is_question, continuity_persona)
        return None

    def postcard(self, day, *, timing=False):
        with connect_memory_db(self.db, nonblocking=timing) as conn:
            if timing:
                conn.execute("BEGIN")
            start = conn.execute(
                "SELECT day,body FROM companion_notes WHERE trip_id=? AND kind='goal' AND tag='postcard' "
                "AND day<=? ORDER BY day DESC LIMIT 1",
                (self.trip, day),
            ).fetchone()
            if not start or start["body"] == "放弃":
                return {
                    "status": "abandoned" if start else "idle",
                    "evidence": [],
                    "line": "三日明信片已放下。"
                    if start
                    else "说开始三日明信片，就能收集三个不同日子的照片。",
                }
            ids = [
                row[0]
                for row in conn.execute(
                    "SELECT min(id) FROM timeline_events WHERE trip_id=? AND trip_day BETWEEN ? AND ? "
                    "AND photo_path<>'' GROUP BY trip_day ORDER BY trip_day LIMIT 3",
                    (self.trip, start["day"], day),
                )
            ]
            extra = {}
            if timing and len(ids) >= 2:
                row = conn.execute(
                    "SELECT event_time FROM timeline_events WHERE trip_id=? AND id=?",
                    (self.trip, ids[-1]),
                ).fetchone()
                extra["progress_at"] = row[0] if row else None
        done = len(ids) == 3
        return {
            **extra,
            "status": "done" if done else "active",
            "evidence": ids,
            "start": start["day"],
            "line": "三日明信片凑齐了，三个日子，各留了一张照片。"
            if done
            else f"三日明信片已收集{len(ids)}天的照片，还差{3 - len(ids)}天。",
        }

    def reflect(self, day):
        """Rebuild bounded, evidence-linked summaries from this trip during idle time."""
        if self.musing:
            self.musing.flush()
        with connect_memory_db(self.db) as conn:
            turns = conn.execute(
                "SELECT spoken_text FROM dialogue_turns WHERE trip_id=? AND trip_day<=? AND role='user' "
                "ORDER BY id DESC LIMIT 200",
                (self.trip, day),
            ).fetchall()
            threads = conn.execute(
                "SELECT id,day,tag FROM companion_notes WHERE trip_id=? AND day<=? AND kind='thread' "
                "ORDER BY day DESC,id DESC LIMIT 96",
                (self.trip, day),
            ).fetchall()
        words = Counter()
        for row in turns:
            text = row[0] or ""
            if self.rapport.permits(text) and not RISK.search(text) and not re.search(
                "别|不要|不许|叫作|这个词|口头禅", text
            ):
                words.update(word for word in PHRASES if word in text)
        groups = {}
        for row in threads:
            if self.rapport.permits(row["tag"]):
                groups.setdefault(row["tag"], []).append((row["day"], row["id"]))
        self.rapport.presence.words = words
        self.rapport.presence.reflections = tuple(
            {
                "topic": tag,
                "days": len(proof),
                "last": proof[0][0],
                "evidence": [i for _, i in proof],
                "inference": "多天提到，可能仍在期待",
            }
            for tag, proof in groups.items()
            if len(proof) > 1
            and re.fullmatch(r"[一-鿿]{2,15}", tag)
            and not RISK.search(tag)
        )

    def events(self, day):
        with connect_memory_db(self.db) as conn:
            return conn.execute(
                "SELECT id,title,summary,location_name,event_time,photo_path,altitude_m "
                "FROM timeline_events WHERE trip_id=? AND trip_day=? ORDER BY id",
                (self.trip, day),
            ).fetchall()

    def wish(self, day, events):
        idx = (day - 1) % len(self.wishes)
        photos = [e for e in events if e["photo_path"]]
        if idx == 1:
            photos = list(
                {e["location_name"]: e for e in photos if e["location_name"]}.values()
            )
        if idx == 2:
            photos = [e for e in photos if "17:00" <= e["event_time"][11:16] <= "20:00"]
        count = 2 if idx == 1 else 1
        return {
            "title": self.wishes[idx],
            "done": len(photos) >= count,
            "evidence": [e["id"] for e in photos[:count]],
        }

    def icebreak(self, day, mono, unanswered, jokes, *, context="", ask=True):
        if self._spent_day == (day, self.preference):
            return None
        with connect_memory_db(self.db) as conn:
            history = conn.execute(
                "SELECT day,tag FROM companion_notes WHERE trip_id=? AND kind='chat_topic' AND day<=? ORDER BY id",
                (self.trip, day),
            ).fetchall()
        jokes = [j for j in jokes if self.rapport.allows(j.get("content", ""))]
        scores = self.topic_scores.copy()
        if context:
            scores.setdefault("旅行", 1)
            scores.setdefault("吃喝", 1)
            scores.setdefault("小店", 1)
            if re.search("古镇|古城|市集|老街", context):
                scores.setdefault("小店", 2)
            if re.search("山|湖|海|河|草原", context):
                scores.setdefault("想象", 2)
        plan = topic_plan(history, day, self.preference, unanswered, jokes, scores)
        if plan is None:
            if not unanswered:
                self._spent_day = (day, self.preference)
            return None
        tag, prompt = plan
        if not self.rapport.permits(prompt):
            return None
        if not ask and prompt.endswith(INVITE):
            prompt = prompt.removesuffix(INVITE) + ASIDE
        return ProactiveCandidate(
            "P2",
            "silence_p2_icebreak",
            prompt,
            created_mono=mono,
            topic=tag.split("/")[0],
            on_heard=lambda: self.save(day, "chat_topic", tag, prompt),
        )

    def offer(self, bb, mono, *, skip_snow=False):
        day = bb.trip_day
        place = (bb.nearest_milestone or {}).get("name") or bb.current_section
        if bb.cognitive_load != "low" or mono < self.rest_until:
            return None
        events = self.events(day)
        if bb.gps_unavailable:
            place = ""
        photos = [
            e["title"]
            for e in events[-4:]
            if "视觉发现" in e["title"] and e["photo_path"]
        ]
        with connect_memory_db(self.db) as conn:
            threads = conn.execute(
                "SELECT t.* FROM companion_notes t "
                "WHERE t.trip_id=? AND t.kind='thread' "
                "AND t.day<=? ORDER BY t.id DESC LIMIT 24",
                (self.trip, day),
            ).fetchall()
            completed = dict(conn.execute(
                "SELECT tag,MIN(day) FROM companion_notes WHERE trip_id=? AND kind='fulfilled' AND day<=? GROUP BY tag",
                (self.trip, day)
            ))
            previous = conn.execute(
                "SELECT trip_day,title FROM timeline_events WHERE trip_id=? AND trip_day<? "
                "AND location_name=? ORDER BY id DESC LIMIT 1",
                (self.trip, day, place),
            ).fetchone()
            heard = {
                r[0]
                for r in conn.execute(
                    "SELECT tag FROM companion_notes WHERE trip_id=? AND kind='heard'",
                    (self.trip,),
                )
            }
        options = []
        counts = {
            r["topic"]: r["days"]
            for r in self.rapport.presence.reflections
            if r["last"] <= day
        }
        considered = set()
        for t in threads:
            tag = t["tag"]
            if (
                tag in considered
                or (skip_snow and str(t["id"]) not in completed and re.search("雪山|日照金山", tag))
                or RISK.search(tag)
                or any(w in tag for w in self.rapport.state["muted"])
            ):
                continue
            considered.add(tag)
            if str(t["id"]) in completed:
                finished = completed[str(t["id"])]
                if finished == t["day"]:
                    continue
                line = f"第{t['day']}天你就提过{tag}，第{finished}天你说如愿了。两页手账刚好连成一个故事。"
                options.append((6, f"fulfilled-{t['id']}", line))
                continue
            photo = any(tag in title for title in photos)
            hit = photo or bool(place and tag in place)
            if not hit and t["day"] == day:
                continue
            key = f"thread-{t['id']}"
            # A new photo can close an earlier conversation even after a spoken callback.
            if photo:
                key += "-photo"
            elif key + "-photo" in heard:
                continue
            quote = t["body"][:36]
            repeats = counts.get(tag, 1)
            score = (
                (5 if hit else 2)
                + min(3, repeats - 1) * 0.2
                + 0.2 / (1 + day - t["day"])
            )
            if photo:
                line = f"翻到今天的照片记录，里面的{tag}让我想起了你那句「{quote}」。"
            elif hit:
                line = f"说起{place}，我想起你那句「{quote}」了。"
            elif repeats > 1:
                line = f"好几天都听你提起{tag}，这份期待我也记住了。"
            elif quote.startswith(("我想看", "我想拍", "我希望看到")):
                line = f"上回听你说想看{tag}，这一路我也跟着期待起来了。"
            else:
                line = f"刚想起你说的「{quote}」，那句话我还记着。"
            options.append((score, key, line))
        # Count distinct photos, not repeated diary references to the same frame.
        shots = {e["photo_path"]: e for e in events if e["photo_path"]}
        if len(shots) >= 3:
            themes = ("雪山", "彩虹", "晚霞", "湖泊", "草原", "云海", "森林")
            counts = Counter(
                word for e in shots.values() for word in themes
                if word in e["title"] and word not in self.rapport.state["muted"]
                and not re.search("没|无|未|想|希望|不|？", e["title"])
            )
            if counts and counts.most_common(1)[0][1] >= 2:
                subject, count = counts.most_common(1)[0]
                if not (skip_snow and subject == "雪山"):
                    line = f"今天手账里有{len(shots)}张照片，光标题里提到{subject}的就有{count}张。它快成今天的主角了。"
                    options.append((4.5, f"album-{day}", line))
            elif len(shots) >= 5:
                line = f"今天已经攒了{len(shots)}张照片。要是洗成明信片，够铺开一小排了。"
                options.append((3.5, f"album-{day}", line))
        goal = self.postcard(day)
        if goal["status"] in ("active", "done") and goal["evidence"]:
            options.append(
                (4.9, f"postcard-{goal['start']}-{len(goal['evidence'])}", goal["line"])
            )
        if previous and place and place not in ("未知", "自由巡航"):
            options.append(
                (
                    4,
                    f"revisit-{place}",
                    f"说起{place}，第{previous[0]}天的手账里也有它。",
                )
            )
        wish = self.wish(day, events)
        if wish["done"] and day <= len(self.wishes):
            options.append(
                (3, f"done-{day}", f"我今天的小愿望，{wish['title']}，已经实现啦。")
            )
        elif day <= len(self.wishes) and bb.live_views and not bb.no_photo_zone:
            options.append(
                (
                    1,
                    f"wish-{day}",
                    f"我想{wish['title']}。",
                )
            )
        for _, key, line in sorted(options, reverse=True):
            if key not in heard and self.rapport.permits(line):
                kind = (
                    "travel_wish"
                    if key.startswith(("wish-", "done-"))
                    else "travel_story"
                )
                return ProactiveCandidate(
                    "P2",
                    kind,
                    line,
                    topic="旅途摄影" if key.startswith("album-") else "",
                    created_mono=mono,
                    on_heard=lambda key=key, line=line: self.save(
                        day, "heard", key, line
                    ),
                )

    def broadcast(self, bb, mono):
        if mono < self.next_radio or bb.speed_kmh < 15:
            return None
        items = [
            f"公路短讯。第{bb.trip_day}天，我们正经过{bb.current_section}，海拔约{int(bb.altitude_m)}米。"
        ]
        events = self.events(bb.trip_day)
        if events:
            items.append("今天的手账刚翻到这一页。" + events[-1]["title"][:32])
        if bb.trip_day > 1:
            past = self.events(bb.trip_day - 1)
            if past:
                items.append("昨天的旅行片段。" + past[-1]["title"][:32])
        keywords = self.get(bb.trip_day, "keywords", "today")
        if keywords:
            items.append("今日关键词，" + keywords + "。这三个词是你给今天挑的。")
        for offset in range(len(items)):
            index = (self.station + offset) % len(items)
            line = items[index]
            key = "place-" + bb.current_section if index == 0 else line
            if self.rapport.permits(line) and not self.get(bb.trip_day, "radio", key):
                day = bb.trip_day

                def heard(index=index, key=key, line=line, day=day):
                    self.station = index + 1
                    self.next_radio = mono + 300
                    self.save(day, "radio", key, line)

                return ProactiveCandidate(
                    "P2", "road_radio", line, created_mono=mono, on_heard=heard
                )
        self.next_radio = mono + 60
        return None

    def overview(self, day):
        events = self.events(day)
        with connect_memory_db(self.db) as conn:
            notes = conn.execute(
                "SELECT kind,tag,body FROM companion_notes WHERE trip_id=? AND day=? "
                "AND kind IN ('game','thread','keywords') ORDER BY id",
                (self.trip, day),
            ).fetchall()
            quote = conn.execute(
                "SELECT spoken_text FROM dialogue_turns WHERE trip_id=? AND trip_day=? "
                "AND role='user' AND length(spoken_text)>=8 ORDER BY id DESC LIMIT 1",
                (self.trip, day),
            ).fetchone()
            stats = conn.execute(
                "SELECT count(distinct trip_day),count(distinct photo_path),max(altitude_m),"
                "count(distinct location_name) FROM timeline_events "
                "WHERE trip_id=? AND trip_day<=? AND photo_path<>''",
                (self.trip, day),
            ).fetchone()
        diary = []
        if events:
            diary.append(
                f"今天我收好了{len(events)}个片段，第一段是「{events[0]['title']}」。"
            )
            if len(events) > 1:
                diary.append(f"翻到最后一页，我又看到了「{events[-1]['title']}」。")
        if quote:
            diary.append(f"我还记得你说过「{quote[0][:80]}」。")
        for n in notes:
            if n["kind"] == "keywords":
                diary.append(f"今天的三个词是「{n['body']}」。")
                continue
            diary.append(
                f"玩二选一时你选了{n['body']}。"
                if n["kind"] == "game"
                else f"我想记住这句话「{n['body']}」。"
            )
        diary = [line for line in diary if self.rapport.permits(line)]
        badges = [
            {"name": name, "evidence": proof}
            for ok, name, proof in (
                (stats[0] >= 3, "三日同行", f"{stats[0]} 天留下照片"),
                (stats[1] >= 1, "第一张明信片", f"{stats[1]} 张照片"),
                (stats[1] >= 100, "时间收藏家", f"{stats[1]} 张照片"),
                ((stats[2] or 0) >= 4000, "云端旅人", f"影像海拔 {stats[2]} 米"),
                (stats[3] >= 5, "沿途拾光", f"{stats[3]} 处拍摄地点"),
            )
            if ok
        ]
        return {
            "day": day,
            "diary": "".join(dict.fromkeys(diary)) or "今天的日记还在等第一个片段。",
            "wish": self.wish(day, events),
            "postcard": self.postcard(day),
            "reflections": [
                r
                for r in self.rapport.presence.reflections
                if r["last"] <= day
                and not any(w in r["topic"] for w in self.rapport.state["muted"])
            ],
            "badges": badges,
            "radio": self.radio,
            "game": bool(self.game),
            "preference": self.preference,
            "pace": round(self.pace, 2),
        }
