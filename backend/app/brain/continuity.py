"""Single-driver, reactive continuity. Shadow references nominate, driver turns decide."""

import re
import sqlite3
from dataclasses import dataclass

from ..memory import connect_memory_db
from .neko_shadow import read
from .presence import RISK
from .rapport import UNSAFE

ASK = re.compile(
    r"(?:你?还?记得)?我?(昨天|之前|前几天|上次)我?(?:说过?我?)?想(?:做什么|干什么|干啥)(?:吗|来着)"
)
TOPIC = r"(?P<topic>[\u4e00-\u9fff]{2,10}?)"
ACTION = r"(?P<action>拍|看|挑|买|找|吃|喝)"
FOR = r"(?P<who>给(?:妈妈|爸爸|家人|自己))?"
PLAN = re.compile(
    r"(?:我)?(?:明天|这次|这趟|下次|一直)?(?:想|打算|希望)(?:去|再)?"
    + FOR
    + ACTION
    + r"(?:看|到|一条|一个|一份|一杯)?"
    + TOPIC
)
RESULT = re.compile(
    r"(?:我)?(?:今天|这次|这回)?(?:我)?(?:终于|已经|总算|还是|又)?"
    + FOR
    + r"(?P<miss>没能?|没能再)?"
    + ACTION
    + "到了?"
    + TOPIC
    + r"(?:了|啦)?(?:[，,](?:有点|好|真)?(?P<feeling>失落|遗憾|失望|难过|开心|高兴))?"
)
EXCLUDE = re.compile(
    "假如|如果|要是|可能|也许|好像|不想|不是|不对|没去|而是|帮我|记得|提醒|别|不要|导航|改道|取消|能否|怎么|计划|指令|吗$|吧$"
)
EMPTY = "我没把握是哪件事，给我个提示？"
EARLY_PLAN = re.compile(
    r"(?:我)?(?:明天)?(?:我)?(?:想|打算|希望)(?:明天)?早(?:一)?点出发"
)
DEPARTED = re.compile(
    r"(?:我)?今天(?:我)?(?:又|还是|终于|果然)?(?:出发(?P<late>晚)了|(?P<early>早)早就?出发了)"
)


@dataclass(frozen=True)
class Episode:
    action: str
    topic: str
    who: str = ""
    miss: bool = False
    feeling: str = ""

    @property
    def subject(self):
        return self.who + self.action + self.topic


def clean(line):
    return line.strip(" ，。！？!?~")


def parse(text, *, plan=False):
    if plan and EARLY_PLAN.fullmatch(text):
        return Episode("早点", "出发")
    if not plan and (departure := DEPARTED.fullmatch(text)):
        return Episode("早点", "出发", miss=bool(departure["late"]))
    if match := (PLAN if plan else RESULT).fullmatch(text):
        return Episode(
            match["action"],
            match["topic"],
            match["who"] or "",
            not plan and bool(match["miss"]),
            "" if plan else match["feeling"] or "",
        )
    return None


def find(owner, day, today, ask, result):
    # A single snapshot also covers revocation and unreviewed turns after the cursor.
    with connect_memory_db(owner.db, nonblocking=True) as db:
        db.execute("BEGIN")
        enabled, state = read(db, owner.trip)
        if not enabled:
            return None
        refs = {i for i, kind in state["items"] if kind in ("event", "emotion")}
        rows = db.execute(
            """SELECT id,trip_day,spoken_text FROM dialogue_turns
               WHERE trip_id=? AND role='user' ORDER BY id DESC LIMIT 128""",
            (owner.trip,),
        ).fetchall()
    newer = []
    for index, (uid, when, raw) in enumerate(rows):
        text = clean(raw)
        if index == 0 and when == day and text == today:
            continue
        if when > day:
            return None
        if (
            uid in refs
            and 0 < day - when <= 7
            and not (RISK.search(text) or UNSAFE.search(text) or EXCLUDE.search(text))
        ):
            plan = parse(text, plan=True)
            old = plan or parse(text)
            if (
                old
                and (plan or old.miss)
                and (old.action != "早点" or (plan and day - when == 1))
                and not any(old.topic in s for s in newer)
            ):
                if ask and plan and (ask[1] != "昨天" or when == day - 1):
                    return when, old, False
                if result and (old.who, old.action, old.topic) == (
                    result.who,
                    result.action,
                    result.topic,
                ):
                    return when, old, not plan
        # Even unreviewed updates, corrections or withdrawals supersede old evidence.
        newer.append(text)
    return None


def respond(owner, text, bb, now, is_question, persona):
    if (
        bb.trip_id != owner.trip
        or bb.cognitive_load != "low"
        or bb.quiet_remaining_min
        or now < owner.quiet_until
        or owner.game
        or owner.radio
    ):
        return None
    if (
        not is_question
        and re.fullmatch(r"(?:别再提|别提|不要再提|别聊).{1,16}", text)
        and any(word in text for word in owner.rapport.state["muted"])
    ):
        return "好，不提了。"
    if not owner.rapport.permits(text):
        return None
    ask = ASK.fullmatch(text)
    result = parse(text)
    if not ask and (
        not result
        or is_question
        or EXCLUDE.search(text)
        or RISK.search(text)
        or UNSAFE.search(text)
    ):
        return None
    if now < owner.rest_until and not (result and result.miss):
        return None
    try:
        found = find(owner, bb.trip_day, text, ask, result)
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        found = None
    if not found:
        return EMPTY if ask else None
    when, old, missed = found
    owner.last_subject = topic = old.topic
    then = "昨天" if when == bb.trip_day - 1 else f"第{when}天"
    if ask:
        return f"{then}你说想{old.subject}。"
    if old.action == "早点":
        if result.miss:
            if (
                persona == "witty_roast"
                and owner.rapport.state["humor"] >= 0
                and now >= owner.rest_until
            ):
                return f"{then}还说想早点出发，今天只有计划起得早。"
            return f"{then}还说想早点出发呢，晚了点也没关系。"
        return f"{then}你说想早点出发，今天真做到了！"
    if result.miss:
        if result.feeling in ("开心", "高兴"):
            return None
        owner.rapport.presence.care(now)
        if missed:
            return f"{then}就没{old.action}到{topic}，这回又落空了，真可惜。"
        return f"{then}还听你说想{old.subject}，没能如愿，真可惜。"
    if result.feeling in ("遗憾", "失落", "失望", "难过"):
        return None
    if missed:
        if persona == "gentle_healing":
            return f"{then}没{old.action}到{topic}，今天这点遗憾总算补上了。"
        if (
            persona == "witty_roast"
            and owner.rapport.state["humor"] >= 0
            and old.action == "拍"
        ):
            return f"{then}没拍到的{topic}，今天可算肯上镜了！"
        if persona == "calm_veteran":
            return f"{then}没{old.action}到{topic}，今天如愿了。"
        if persona == "lively_cute":
            return f"太好啦，{then}没{old.action}到的{topic}，今天赶上啦！"
        return f"{then}没{old.action}到的{topic}，今天终于{old.action}到了！"
    return f"{then}你还说想{old.subject}，今天如愿啦！"
