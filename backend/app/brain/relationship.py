"""Trip-local, opt-in feedback about how to respond, never a score for the driver."""

import re
import sqlite3
import time

from ..memory import connect_memory_db
from ..memory.boundaries import PRIVATE, SENSITIVE, withdrawal
from .conversation import voice_cue
from .presence import QUIET, RISK

FEEDBACK = {
    "humor": re.compile("这个梗我喜欢|这梗不错|这个笑话好笑|这句好笑|这个梗好笑"),
    "listen": re.compile(
        "这样听我说就很好|谢谢你听我说|谢谢你没急着给建议|这样陪着我就好"
    ),
    "brief": re.compile("这样简短就很好|我喜欢你这样说重点|这样说重点就好"),
}
ASK = re.compile("你觉得咱们相处得怎么样|你觉得我们有默契吗|你觉得咱们有默契吗")
RESET = {"重置聊天兴趣", "恢复聊天兴趣", "忘掉我们的相处习惯", "清空相处习惯"}
FORGET = {
    "以后不用总说重点": "brief",
    "以后不用总说重点了": "brief",
    "忘掉我喜欢简短回答的习惯": "brief",
    "忘掉我喜欢接梗的习惯": "humor",
    "忘掉我喜欢被倾听的习惯": "listen",
}
WINDOW = 7


class Relationship:
    def __init__(self, owner):
        self.owner = owner
        self.pending = None
        self.samples = ()
        self.refresh()

    def invalidate(self):
        self.pending = None
        self.samples = ()

    def forget(self, text):
        """Remove only inferred style evidence. Explicit instructions live in Rapport."""
        kind = FORGET.get(text)
        if text not in RESET and not kind:
            return None
        self.invalidate()
        try:
            with connect_memory_db(self.owner.db, nonblocking=True) as db:
                db.execute(
                    """DELETE FROM companion_notes WHERE trip_id=? AND kind='relationship'
                    AND (? IS NULL OR tag=?)""",
                    (self.owner.trip, kind, kind),
                )
        except sqlite3.Error:
            return "这次还没能清掉记录，暂时先不用这些偏好。"
        self.refresh()
        if kind:
            return "好，这条习惯我不再沿用。"
        if text in ("重置聊天兴趣", "恢复聊天兴趣"):
            return None
        return "好，我们重新摸索怎么聊。"

    def heard(self, uid, day, now):
        # No disk access from the playback callback.
        self.pending = (uid, day, now)

    def refresh(self):
        try:
            with connect_memory_db(self.owner.db, nonblocking=True) as db:
                rows = db.execute(
                    """SELECT n.day,n.tag,u.spoken_text,a.spoken_text
                    FROM companion_notes n JOIN dialogue_turns u ON u.turn_uid=substr(n.body,1,instr(n.body,':')-1) AND u.trip_id=n.trip_id
                    JOIN dialogue_turns a ON a.id=(SELECT max(id) FROM dialogue_turns
                        WHERE trip_id=n.trip_id AND id<u.id)
                    LEFT JOIN agent_trip_state s ON s.trip_id=n.trip_id
                    WHERE n.trip_id=? AND n.kind='relationship' AND u.role='user'
                    AND a.role='assistant' AND a.was_interrupted=0 AND a.planned_text=a.spoken_text AND a.trip_day=n.day AND u.trip_day=n.day
                    AND a.turn_uid=substr(n.body,instr(n.body,':')+1)
                    AND coalesce(s.review_enabled,1)=1 AND a.id>coalesce(s.review_floor,0)
                    ORDER BY n.day DESC LIMIT 21""",
                    (self.owner.trip,),
                ).fetchall()
            self.samples = tuple(
                (day, tag)
                for day, tag, user, reply in rows
                if tag in FEEDBACK
                and FEEDBACK[tag].fullmatch(user.strip(" ，。！!"))
                and self.owner.rapport.permits(reply)
                and self.owner.rapport.permits(user)
            )
        except sqlite3.Error:
            self.samples = ()

    def receive(self, uid, text, bb, now):
        """Consume once, even when the next turn is a command, a question or silence."""
        receipt, self.pending = self.pending, None
        clean = text.strip(" ，。！!")
        if clean in RESET or clean in FORGET:
            return
        kind = next(
            (key for key, pattern in FEEDBACK.items() if pattern.fullmatch(clean)), None
        )
        if (
            not receipt
            or not kind
            or bb.trip_id != self.owner.trip
            or bb.cognitive_load != "low"
            or bb.quiet_remaining_min
            or now < self.owner.quiet_until
            or not self.owner.rapport.permits(text)
        ):
            return
        assistant, day, at = receipt
        if day != bb.trip_day or not 0 <= now - at <= 45:
            return
        if kind == "humor" and self.owner.rapport.state["humor"] < 0:
            return
        try:
            with connect_memory_db(self.owner.db, nonblocking=True) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    """SELECT a.spoken_text,u.spoken_text FROM dialogue_turns u
                    JOIN dialogue_turns a ON a.id=(SELECT max(id) FROM dialogue_turns
                        WHERE trip_id=u.trip_id AND id<u.id)
                    LEFT JOIN agent_trip_state s ON s.trip_id=u.trip_id
                    WHERE u.trip_id=? AND u.turn_uid=? AND a.turn_uid=? AND u.role='user'
                    AND a.role='assistant' AND a.was_interrupted=0 AND a.planned_text=a.spoken_text AND a.trip_day=? AND u.trip_day=?
                    AND coalesce(s.review_enabled,1)=1 AND a.id>coalesce(s.review_floor,0)""",
                    (self.owner.trip, uid, assistant, day, day),
                ).fetchone()
                if (
                    not row
                    or row[1].strip() != text.strip()
                    or not row[0]
                    or not self.owner.rapport.permits(row[0])
                    or RISK.search(row[0])
                    or SENSITIVE.search(row[0])
                ):
                    return
                db.execute(
                    """INSERT OR IGNORE INTO companion_notes(trip_id,day,kind,tag,body)
                    VALUES(?,?,'relationship',?,?)""",
                    (self.owner.trip, day, kind, f"{uid}:{assistant}"),
                )
                db.execute(
                    "DELETE FROM companion_notes WHERE trip_id=? AND kind='relationship' AND day<=?",
                    (self.owner.trip, day - WINDOW),
                )
            self.refresh()
        except sqlite3.Error:
            self.invalidate()

    def evidence(self, day):
        days = {kind: set() for kind in FEEDBACK}
        for observed, kind in self.samples:
            if day - WINDOW < observed <= day:
                days[kind].add(observed)
        return {kind: sorted(seen) for kind, seen in days.items() if len(seen) >= 2}

    def active(self, day):
        return set(self.evidence(day))

    def detail_request(self, text, bb):
        if (
            bb.trip_id == self.owner.trip
            and bb.cognitive_load == "low"
            and not bb.quiet_remaining_min
            and time.monotonic() >= self.owner.quiet_until
            and "brief" in self.active(bb.trip_day)
            and self.owner.rapport.permits(text)
            and voice_cue(text) in ("闲聊", "解释")
            and self.owner.rapport.presence.current() != "care"
            and not RISK.search(text)
            and not re.search("不用|不要|不必|不想|别|无需|简短|一句话", text)
            and re.search("详细解释|仔细讲|展开讲|展开说|详细讲|详细说", text)
        ):
            return "本轮明确要求展开，暂时放下简短偏好。用三句完整的话，第一句说明原理，第二句讲过程，第三句给一个日常例子。不提驾驶和现场。"
        return ""

    def hint(self, text, bb):
        if (
            bb.trip_id != self.owner.trip
            or bb.cognitive_load != "low"
            or bb.quiet_remaining_min
            or time.monotonic() < self.owner.quiet_until
            or not self.owner.rapport.permits(text)
            or RISK.search(text)
            or QUIET.fullmatch(text)
            or withdrawal(text)
            or PRIVATE.search(text)
        ):
            return ""
        active = self.active(bb.trip_day)
        mood = self.owner.rapport.presence.current()
        cue = voice_cue(text)
        if (
            cue == "倾听"
            and "listen" in active
            and not self.owner.rapport.state.get("advice")
            and not re.search("建议|怎么办|帮我|如何|怎么做", text)
        ):
            return (
                "简短接住落空的感受。只说一句，不超过二十字，不猜原因，不找好的一面。"
            )
        if mood == "care":
            return ""
        if (
            cue == "玩笑"
            and "humor" in active
            and self.owner.rapport.state["humor"] >= 0
        ):
            return "可以像熟悉的旅伴那样接个短梗，只笑物件，不拿人打趣，不编往事。"
        if (
            "brief" in active
            and cue in ("闲聊", "解释")
            and not re.search("详细|仔细|展开|具体说|多说", text)
        ):
            if re.search("你更喜欢|你选哪个|你会选", text):
                return "只在对方列出的选项里挑一个。用一句话说出原选项和理由，不补充新的地点。"
            return "一句说完重点，尽量不超过二十五字。省掉铺垫和反问。"
        return ""

    def describe(self, day):
        proof = self.evidence(day)
        rapport = self.owner.rapport
        if rapport.state.get("advice"):
            proof.pop("listen", None)
        if rapport.state["humor"] < 0:
            proof.pop("humor", None)
        descriptions = {
            "listen": "你都说听你讲就很好。我记着呢。",
            "brief": "你都说喜欢我讲得简短些。",
            "humor": "你都夸过我的玩笑，算有点默契吧。",
        }
        for key in sorted(proof, key=lambda k: proof[k][-1], reverse=True):
            first, last = proof[key][-2:]
            line = f"第{first}天和第{last}天，" + descriptions[key]
            if rapport.permits(line):
                return line
        return "我还在慢慢摸索，怎么聊你最自在。"
