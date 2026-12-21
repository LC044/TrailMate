"""Offline trip stories, opt-in activities and a diary derived from actual records."""

import re
from pathlib import Path

from ..memory import connect_memory_db
from .gatekeeper import ProactiveCandidate
from .rapport import Rapport
from .conversation import LOSS, topic_plan


class TripCompanion:
    questions = (
        ("山", "海", "如果有一周假期，你想住在山里，还是海边？"),
        ("日出", "日落", "只能留下一张照片，你选日出还是日落？"),
        ("老街", "草原", "下一张明信片，你选老街还是草原？"),
        ("帐篷", "木屋", "想象一下今晚的星空，你选帐篷还是木屋？"),
    )
    wishes = ("收藏今天第一张沿途照片", "收集两个不同地点的照片", "给今天留一张傍晚的照片")

    def __init__(self, db: Path, trip: str):
        self.db, self.trip = db, trip
        self.rapport = Rapport(self)
        self.radio = False
        self.next_radio = 0.0
        self.station = 0
        self.rest_until = 0.0
        self.game = None
        self.game_until = 0.0
        self.last_question = int(self.get(0,"setting","question") or "-1")
        self._spent_day = None
        self.preference = self.get(0, "setting", "pace") or "自动"
        self.affinity = int(self.get(0, "setting", "affinity") or 0)

    def get(self, day, kind, tag):
        with connect_memory_db(self.db) as conn:
            row = conn.execute(
                "SELECT body FROM companion_notes WHERE trip_id=? AND day=? AND kind=? AND tag=?",
                (self.trip, day, kind, tag),
            ).fetchone()
        return row[0] if row else ""

    def save(self, day, kind, tag, body):
        with connect_memory_db(self.db) as conn:
            conn.execute(
                "INSERT INTO companion_notes(trip_id,day,kind,tag,body) VALUES(?,?,?,?,?) "
                "ON CONFLICT(trip_id,day,kind,tag) DO UPDATE SET body=excluded.body",
                (self.trip, day, kind, tag, body),
            )
            conn.commit()

    @property
    def pace(self):
        return {"少聊": 1.8, "多聊": 0.8}.get(self.preference, 1 - self.affinity * 0.1)

    def feedback(self, answered):
        self.affinity = max(-3, min(2, self.affinity + (1 if answered else -1)))
        self.save(0, "setting", "affinity", str(self.affinity))

    def listen(self, text, bb, emotion, now):
        text = text.removeprefix("(车主声音略显疲惫) ").strip(" ，。！？!?~")
        self.rapport.observe(text, bb.trip_day)
        if now >= self.game_until:
            self.game = None
        if emotion == "tired" or LOSS.search(text) or re.search("好累|有点烦|别烦我|心情不好|不想聊|别劝我|让我缓缓|想静静", text):
            self.rest_until = now + 900
            self.game = None
        if re.search("(关闭|关掉|退出|停止|别播|停掉)(公路)?电台", text):
            self.radio = False
            return "电台关了。"
        if text in ("结束游戏", "退出游戏", "不玩了", "停止游戏"):
            self.game = None
            return "好，这局就到这里。"
        for command, setting in (("少说一点", "少聊"), ("多聊一点", "多聊"), ("恢复默认频率", "自动")):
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
        if self.game == "keywords" and text.startswith("关键词") and bb.cognitive_load == "low":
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
        match = re.search(
            r"(?:我们约好|咱们约好|我想看到|我想看见|我希望看到|以后叫它|咱们叫它|我们打赌)(.{1,36})", text
        )
        if match:
            tag = re.sub(r"^(一起|能|去|找|看|看到|一片|一座|的)+", "", match[1]).strip("，。 ")
            if tag:
                self.save(bb.trip_day, "thread", tag, text[:90])
                self.save(bb.trip_day, "origin", tag, bb.current_section or "")
        return None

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
            photos = list({e["location_name"]: e for e in photos if e["location_name"]}.values())
        if idx == 2:
            photos = [e for e in photos if "17:00" <= e["event_time"][11:16] <= "20:00"]
        count = 2 if idx == 1 else 1
        return dict(title=self.wishes[idx], done=len(photos) >= count, evidence=[e["id"] for e in photos[:count]])

    def icebreak(self, day, mono, unanswered, jokes):
        if self._spent_day == (day,self.preference):
            return None
        with connect_memory_db(self.db) as conn:
            history = conn.execute(
                "SELECT day,tag FROM companion_notes WHERE trip_id=? AND kind='chat_topic' AND day<=? ORDER BY id",
                (self.trip,day),
            ).fetchall()
        jokes = [j for j in jokes if self.rapport.allows(j.get("content", ""))]
        plan = topic_plan(history,day,self.preference,unanswered,jokes)
        if plan is None:
            if not unanswered:
                self._spent_day=(day,self.preference)
            return None
        tag, prompt = plan
        return ProactiveCandidate(
            "P2","silence_p2_icebreak",prompt,created_mono=mono,
            on_heard=lambda: self.save(day,"chat_topic",tag,prompt),
        )

    def offer(self, bb, mono):
        day = bb.trip_day
        place = (bb.nearest_milestone or {}).get("name") or bb.current_section
        events = self.events(day)
        # Match only observations and location names, never a repetition of the request itself.
        seen = [place] + [
            e["title"] + (e["summary"] or "") for e in events[-4:] if "视觉发现" in e["title"] and e["photo_path"]
        ]
        with connect_memory_db(self.db) as conn:
            threads = conn.execute(
                "SELECT t.*,o.body AS origin FROM companion_notes t LEFT JOIN companion_notes o "
                "ON o.trip_id=t.trip_id AND o.day=t.day AND o.tag=t.tag AND o.kind='origin' "
                "WHERE t.trip_id=? AND t.kind='thread' "
                "AND t.day<=? ORDER BY t.id DESC LIMIT 24",
                (self.trip, day),
            ).fetchall()
            previous = conn.execute(
                "SELECT trip_day,title FROM timeline_events WHERE trip_id=? AND trip_day<? "
                "AND location_name=? ORDER BY id DESC LIMIT 1",
                (self.trip, day, place),
            ).fetchone()
            heard = {
                r[0]
                for r in conn.execute(
                    "SELECT tag FROM companion_notes WHERE trip_id=? AND kind='heard'", (self.trip,)
                )
            }
        options = []
        for t in threads:
            hit = any(t["tag"] in x for x in seen if x)
            if hit or t["day"] < day:
                key = f"thread-{t['id']}"
                quote = t["body"][:36]
                origin = t["origin"]
                where = f"在{origin[:15]}" if origin else ""
                options.append(
                    (
                        5 if hit else 2,
                        key,
                        f"第{t['day']}天{where}，你说过「{quote}」。"
                        + ("眼前的景象让我又想起了这句话。" if hit else "我还记着呢。"),
                    )
                )
        if previous and place and place not in ("未知", "自由巡航"):
            options.append(
                (4, f"revisit-{place}", f"又到{place}附近了。第{previous[0]}天我们也在这里留过记录。")
            )
        wish = self.wish(day, events)
        if wish["done"] and day <= len(self.wishes):
            options.append((3, f"done-{day}", f"我今天的小愿望，{wish['title']}，已经实现啦。"))
        elif day <= len(self.wishes):
            options.append((1, f"wish-{day}", f"今天我想{wish['title']}。我会自己留意，你安心开车。"))
        for _, key, line in sorted(options, reverse=True):
            if key not in heard:
                kind = "travel_wish" if key.startswith(("wish-", "done-")) else "travel_story"
                return ProactiveCandidate(
                    "P2", kind, line, created_mono=mono, on_heard=lambda: self.save(day, "heard", key, line)
                )

    def broadcast(self, bb, mono):
        if mono < self.next_radio or bb.speed_kmh < 15:
            return None
        items = [f"公路短讯。第{bb.trip_day}天，我们正经过{bb.current_section}，海拔约{int(bb.altitude_m)}米。"]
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
            if not self.get(bb.trip_day, "radio", key):
                day = bb.trip_day

                def heard():
                    self.station = index + 1
                    self.next_radio = mono + 300
                    self.save(day, "radio", key, line)

                return ProactiveCandidate("P2", "road_radio", line, created_mono=mono, on_heard=heard)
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
            diary.append(f"今天我收好了{len(events)}个片段，第一段是「{events[0]['title']}」。")
            if len(events) > 1:
                diary.append(f"翻到最后一页，我又看到了「{events[-1]['title']}」。")
        if quote:
            diary.append(f"我还记得你说过「{quote[0][:80]}」。")
        for n in notes:
            if n["kind"] == "keywords":
                diary.append(f"今天的三个词是「{n['body']}」。")
                continue
            diary.append(
                f"玩二选一时你选了{n['body']}。" if n["kind"] == "game" else f"我想记住这句话「{n['body']}」。"
            )
        badges = [
            dict(name=name, evidence=proof)
            for ok, name, proof in (
                (stats[0] >= 3, "三日同行", f"{stats[0]} 天留下照片"),
                (stats[1] >= 1, "第一张明信片", f"{stats[1]} 张照片"),
                (stats[1] >= 100, "时间收藏家", f"{stats[1]} 张照片"),
                ((stats[2] or 0) >= 4000, "云端旅人", f"影像海拔 {stats[2]} 米"),
                (stats[3] >= 5, "沿途拾光", f"{stats[3]} 处拍摄地点"),
            )
            if ok
        ]
        return dict(
            day=day,
            diary="".join(dict.fromkeys(diary)) or "今天的日记还在等第一个片段。",
            wish=self.wish(day, events),
            badges=badges,
            radio=self.radio,
            game=bool(self.game),
            preference=self.preference,
            pace=round(self.pace, 2),
        )
