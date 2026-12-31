"""Optional, local appraisal of an explicitly started shared activity."""

import asyncio
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime

from .conversation import CHANGE_TOPIC, voice_cue
from .presence import CARDS, RISK

QUESTION = re.compile(
    r"你(?:自己)?(?:现在|这会儿|今天)?(?:的)?心情(?:怎么样|怎样|如何|好吗|好不好)[呀啊呢嘛]?[。？?！!]*"
)
TOPIC = "三日明信片照片"

# Only describe progress, never the contents of a photo or the driver's feelings.
LINES = {
    "lively_cute": (
        "我有点期待，明信片就差最后一天啦。",
        "我挺开心的，三天的照片终于凑齐啦！",
    ),
    "gentle_healing": (
        "我在期待第三天的照片，明信片快齐了。",
        "三天的照片凑齐了，我心里暖暖的。",
    ),
    "witty_roast": (
        "我有点期待，明信片还给第三天留了个空座。",
        "我挺得意的，三天的照片终于全勤了。",
    ),
    "calm_veteran": (
        "我挺期待，明信片还差一天的照片。",
        "三天的照片齐了，我挺满足的。",
    ),
    "buddy": ("我还真有点盼头，明信片就差一天了。", "三天的照片咱们攒齐了，我挺高兴。"),
}


@dataclass(frozen=True)
class Feeling:
    phase: str
    evidence: tuple[int, ...] = ()

    def express(self, persona):
        if self.phase == "care":
            return "care", "我现在想安静地陪你一会儿。"
        if self.phase == "anticipation":
            return "calm", LINES[persona][0]
        if self.phase == "delight":
            return "happy", LINES[persona][1]
        if self.phase == "content":
            return "calm", "我现在挺平静的，想起那张三日明信片还有点满足。"
        return "calm", "我这会儿挺平静的。"


def appraise(goal, now):
    ids = tuple(goal["evidence"])
    if (goal["status"], len(ids)) not in {("active", 2), ("done", 3)}:
        return Feeling("calm")
    try:
        age = now - datetime.fromisoformat(goal.get("progress_at")).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return Feeling("calm")
    if len(ids) == 2 and 0 <= age < 86400:
        return Feeling("anticipation", ids)
    if len(ids) == 3 and 0 <= age < 3600:
        return Feeling("delight" if age < 600 else "content", ids)
    return Feeling("calm")


FOLLOWUP = {
    "care": "我在呢，慢慢来。",
    "anticipation": "我还在盼着最后那一天呢。",
    "delight": "我还在高兴呢。",
    "content": "现在更多的是满足感。",
    "calm": "挺放松的。",
}


async def self_report(rapport, bb, persona, history):
    """Only for direct questions. Never schedule speech or write mood to memory."""
    owner = rapport.owner
    day = bb.trip_day
    recent = history[-6:]
    previous = next(
        (m["content"] for m in reversed(recent) if m["role"] == "assistant"), ""
    )
    changed = any(
        m["role"] == "user" and CHANGE_TOPIC.fullmatch(m["content"]) for m in recent
    )
    if persona == "witty_roast" and rapport.state["humor"] < 0:
        persona = "calm_veteran"

    def express(feeling):
        emotion, line = feeling.express(persona)
        if line == previous:
            line = FOLLOWUP[feeling.phase]
        if not rapport.permits(line):
            return Feeling("calm").express(persona)
        return emotion, line

    def override():
        if (
            bb.cognitive_load != "low"
            or bb.quiet_remaining_min
            or bb.trip_id != owner.trip
            or day != bb.trip_day
            or time.monotonic() < owner.quiet_until
        ):
            return ("calm", "")
        if rapport.presence.current() == "care":
            return express(Feeling("care"))
        if changed or not rapport.permits(TOPIC):
            return express(Feeling("calm"))
        return None

    if result := override():
        return result
    try:
        goal = await asyncio.wait_for(
            asyncio.to_thread(owner.postcard, day, timing=True), 0.05
        )
    except (TimeoutError, sqlite3.Error):
        return override() or express(Feeling("calm"))
    return override() or express(appraise(goal, time.time()))


def opinion(question, persona, rapport):
    """Only when asked about our own taste, never when planning for the driver."""
    if (
        persona not in CARDS
        or not rapport
        or rapport.presence.current() == "care"
        or not re.search(r"你(?:自己)?更喜欢(?:哪个|哪一个|哪种|哪边)", question)
        or not re.search(r"街|店|桥|湖|馆子|商场|公园|海边|山里|村庄", question)
        or voice_cue(question) != "闲聊"
        or RISK.search(question)
        or not rapport.permits(question)
        or not rapport.permits(CARDS[persona].taste)
    ):
        return ""
    return (
        "自己的审美："
        + CARDS[persona].taste
        + "这次只问你个人的偏好，两人可以不同。只说选择和一个理由，不描述现场。"
    )
