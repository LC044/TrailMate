"""Trip-scoped prospective memory. Only verified, single-sentence P2 offers leave this module."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..memory.boundaries import PRIVATE, withdrawal
from ..blackboard import WorldStateBlackboard
from .interests import Interests
from .overnight import OvernightPlanner

LABELS = {"rest": "睡眠关怀", "daylight": "天黑前落脚", "snow": "雪山摄影", "meal": "清淡饮食"}
INTEREST = {
    "daylight": r"不喜欢(?:走|开|赶)?夜路|不想(?:摸黑|开夜车|走夜路)|希望天黑前(?:到|住|落脚)",
    "rest": r"(?:昨晚|昨天晚上|昨夜|我|今早).{0,10}(?:没怎么睡|没睡好|没睡够|失眠了|睡得不好)",
    "snow": r"(?:想|希望|打算|期待|愿望).{0,12}(?:看|拍|见).{0,8}(?:雪山|日照金山)",
    "meal": r"(?:喜欢|偏爱|习惯|想吃|口味).{0,6}清淡",
}
CLOSE = {
    "daylight": r"可以开夜车|可以走夜路|不介意走夜路",
    "rest": r"睡得很好|已经休息好|我睡好了|不困了",
    "snow": r"(?:拍到|看到|看见)(?:了|过)?.{0,6}(?:雪山|日照金山)",
    "meal": r"不喜欢清淡|不想吃清淡|不爱吃清淡",
}
SUBJECT = {
    "rest": "休息|睡眠|睡觉",
    "snow": "雪山|日照金山",
    "meal": "清淡|吃饭|饭点",
    "daylight": "天黑前|落脚|住宿",
}
REFUSAL = r"不用|算了|别提|别再|不要再|不想|取消|不需要|不去了|别提醒"


@dataclass(frozen=True)
class Offer:
    topic: str
    key: str
    line: str
    ttl: int
    slot: str = ""
    place: str = ""


def meal_window(bb: WorldStateBlackboard) -> str:
    t = bb.local_time_str or time.strftime("%H:%M")
    slot = "lunch" if "11:50" <= t <= "13:10" else "dinner" if "17:35" <= t <= "19:00" else ""
    return f"{bb.trip_id}:D{bb.trip_day}:{slot}" if slot else ""


def opportunities(bb: WorldStateBlackboard, limit: float, ahead: list[dict] | None = None) -> list[Offer]:
    """No untrusted place names, distances or user text in speech or model input."""
    if bb.gps_unavailable or bb.off_route or bb.speed_kmh <= 10:
        return []
    offers = []
    day = bb.trip_day
    if not bb.is_night_driving and 60 <= bb.continuous_driving_min < limit - 10:
        offers.append(Offer("rest", f"rest:{day}", "你之前说没睡好，要不要找个安全的地方歇一会儿？", 900))
    window = bb.daylight_window or {}
    solar = window.get("solar") or {}
    # Only quote a route town. No inferred ETA, hotel availability or automatic rerouting.
    consider_lodging = (
        not bb.is_night_driving
        and not window.get("should_voice_warn")
        and solar.get("now_hhmm") == bb.local_time_str
        and 60 <= (solar.get("remaining_to_dark_min") or 0) <= 120
    )
    slot = meal_window(bb)
    if slot and bb.nearby.get("nearest_meal"):
        offers.append(Offer("meal", slot, "附近有餐厅，这顿要不要找点你喜欢的清淡口味？",
                            1200, slot, bb.nearby["nearest_meal"]["name"]))
        slot = ""
    for m in bb.ahead_milestones if ahead is None else ahead:
        if m.get("visited_at") or not isinstance(m.get("name"), str) or not m["name"].strip():
            continue
        try:
            distance = float(m.get("direct_dist_km", 999))
        except (TypeError, ValueError):
            continue
        if not 0 < distance <= 38:
            continue
        if consider_lodging and m.get("category") in ("city", "town"):
            offers.append(
                Offer(
                    "daylight",
                    f"daylight:{day}",
                    "你说过想避开夜路，离天黑还有一两个小时，要不要看看前面的落脚城镇？",
                    1200,
                    place=m["name"],
                )
            )
            consider_lodging = False
        if slot and m.get("category") in ("city", "town", "supply"):
            offers.append(
                Offer("meal", slot, "前面有补给点，这顿要不要找点你喜欢的清淡口味？", 1200, slot, m["name"])
            )
            slot = ""
        hint = str(m.get("photo_spot_hint") or "")
        if (
            m.get("category") == "viewpoint"
            and distance <= 15
            and not bb.no_photo_zone
            and re.search("雪山|日照金山", m["name"] + hint)
            and not re.search(
                "禁拍|禁止拍|不能拍|不可拍|严禁拍|禁止摄影|勿拍|不得拍", hint + str(m.get("driving_tips") or "")
            )
        ):
            node = m.get("id", m["name"])
            offers.append(
                Offer(
                    "snow",
                    f"snow:{day}:{node}",
                    "你说过想看雪山，前方路书标了相关观景点，要不要我帮你查查？",
                    600,
                    place=m["name"],
                )
            )
    return offers


def ranking_prompt(topics: list[str], context: str = "") -> str:
    return (
        "你是自驾副驾，选一个最值得现在询问的话题。优先关怀睡眠不足的驾驶者，"
        "再综合机会剩余时间、记忆新鲜度与用户参与度。连续未回答时可暂缓。"
        '不适合则选0。只输出JSON对象 {"choice":1}，编号从1开始，不要解释。\n'
        + context
        + "\n"
        + "\n".join(f"{i}. {LABELS[t]}" for i, t in enumerate(topics, 1))
    )


def parse_choice(raw: str, count: int) -> int:
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"choice"}:
        raise ValueError("unexpected fields")
    value = data["choice"]
    if type(value) is not int or not 0 <= value <= count:
        raise ValueError("invalid offer number")
    return value


class Cognition:
    def __init__(
        self, companion, fatigue_limit: float, infer: Callable[[str], Awaitable[str]] | None = None, roadbook=None
    ):
        self.store = companion
        self.interests = Interests(companion)
        self.planner = OvernightPlanner(companion, roadbook) if companion and roadbook else None
        self.limit = fatigue_limit
        self.infer = infer
        try:
            saved = json.loads(companion.get(0, "cognition", "items") or "{}") if companion else {}
            self.items = {
                key: item
                for key, item in (saved.items() if isinstance(saved, dict) else ())
                if key in LABELS
                and isinstance(item, dict)
                and type(item.get("day")) is int
                and isinstance(item.get("last"), str)
                and isinstance(item.get("status"), str)
            }
        except (ValueError, sqlite3.Error):
            self.items = {}
        self.dirty = False
        self.pool: dict[str, tuple[Offer, float]] = {}
        self.expired = set()
        self.history = deque(maxlen=12)
        self.calls = deque(maxlen=6)
        self.heard = deque(maxlen=4)
        self.followup = None
        self.pending: asyncio.Task | None = None
        self.signature = ()
        self.choice = 1
        self.day = None

    def log(self, event):
        self.history.appendleft(f"{time.strftime('%H:%M:%S')}  {event}")

    def save(self):
        if not self.store:
            return
        try:
            self.store.save(0, "cognition", "items", json.dumps(self.items, ensure_ascii=False), nonblocking=True)
            self.dirty = False
        except sqlite3.Error:
            self.dirty = True
            self.log("等待本地存储恢复")

    def observe(self, text: str, day: int, uid: str, now: float):
        """Record only explicit user statements. Never infer completion from silence or playback."""
        word = withdrawal(text)
        if word:
            text = "别再提" + word
        elif PRIVATE.search(text):
            return
        changed = False
        reply = self.followup
        self.followup = None
        if reply and now <= reply[1]:
            if re.fullmatch(
                r"(好[啊的呀]?|行|可以|要|查查|帮我看看|看看|哪里|在哪儿?|说说看|详细说说)[。！?？]*", text.strip()
            ):
                self.interests.adjust(reply[0].topic, 1)
            elif re.fullmatch(r"(不用了?|算了|不需要|不去了|别再提了|不想听)[吧啊。！]*", text.strip()):
                self.interests.adjust(reply[0].topic, -1)
        for topic, label in LABELS.items():
            current = self.items.get(topic)
            direct = reply and now <= reply[1] and reply[0].topic == topic and len(text) <= 18
            if (
                re.search("恢复|可以再", text)
                and re.search(SUBJECT[topic], text)
                and current
                or (
                    topic == "daylight"
                    and re.search(INTEREST[topic], text)
                    and not re.search("如果|吗|提醒我|[?？]", text)
                )
            ):
                status = "watching"
            elif re.search(REFUSAL, text) and (re.search(SUBJECT[topic], text) or direct):
                status = "muted" if re.search("以后|别再|不要再|别提", text) else "dismissed"
            elif re.search(CLOSE[topic], text) and not re.search("没|想|希望|期待|打算|如果|吗|[?？]", text):
                status = "resolved"
            elif re.search(INTEREST[topic], text) and not re.search(
                "不想|不喜欢|不爱|假如|如果|提醒我|吗|[?？]", text
            ):
                status = "watching"
            else:
                continue
            if status != "watching" and not current:
                continue
            if current and current["status"] == "muted" and "恢复" not in text and "可以再" not in text:
                continue
            last = current["last"] if current else ""
            self.items[topic] = {"status": status, "day": day, "source": uid, "last": last}
            self.pool.pop(topic, None)
            self.log(f"{label} · {status}")
            changed = True
        if changed:
            self.cancel()
            self.save()

    def cancel(self):
        if self.pending and not self.pending.done():
            self.pending.cancel()
        self.pending = None
        self.signature = ()
        self.choice = 1

    def refresh(self, bb: WorldStateBlackboard, now: float):
        if self.dirty:
            self.save()
        if self.store and self.store.trip != bb.trip_id:
            self.cancel()
            self.pool.clear()
            return
        if self.day != bb.trip_day:
            self.day = bb.trip_day
            self.expired.clear()
            self.pool.clear()
            self.cancel()
            rest = self.items.get("rest")
            if rest and rest["status"] == "watching" and bb.trip_day - rest["day"] > 1:
                rest["status"] = "expired"
                self.save()
        possible = {}
        rapport = self.store.rapport.state if self.store else {}
        if self.items and not rapport.get("listening"):
            ahead = self.planner.sections(bb)[0] if self.planner else None
            offers = opportunities(bb, self.limit, ahead)
            if self.planner and (line := self.planner.conflict(bb)):
                offers.insert(
                    0,
                    Offer(
                        "daylight", f"daylight:{bb.trip_day}", line, 300, place=self.planner.view(bb)[0]["name"]
                    ),
                )
            for offer in offers:
                if offer.topic == "daylight" and self.planner and self.planner.current(bb):
                    continue
                if any(w in offer.line for w in rapport.get("muted", [])):
                    continue
                item = self.items.get(offer.topic)
                if not item or item["status"] != "watching" or item["day"] > bb.trip_day:
                    continue
                if offer.topic == "rest" and bb.trip_day - item["day"] > 1:
                    continue
                if item["last"] != offer.key and offer.key not in self.expired:
                    possible.setdefault(offer.topic, offer)
        for topic, (old, deadline) in list(self.pool.items()):
            if now >= deadline or possible.get(topic) != old:
                if now >= deadline:
                    self.expired.add(old.key)
                del self.pool[topic]
                self.log(f"{LABELS[topic]} · 已撤销")
        for topic, offer in possible.items():
            if topic not in self.pool and offer.key not in self.expired:
                self.pool[topic] = (offer, now + offer.ttl)
                self.log(f"{LABELS[topic]} · 匹配")
        order = sorted(LABELS, key=lambda k: (k != "rest", -self.interests.weights.get(k, 0)))
        self.pool = {k: self.pool[k] for k in order if k in self.pool}
        keys = tuple(o for o, _ in self.pool.values())
        if self.signature != keys:
            self.cancel()
            self.signature = keys

    async def _rank(self, topics, context):
        try:
            raw = await asyncio.wait_for(self.infer(ranking_prompt(topics, context)), timeout=6)
            choice = parse_choice(raw, len(topics))
        except (TimeoutError, ValueError, TypeError, OSError, RuntimeError):
            choice = 1
            self.log("推理不可用，采用规则")
        if asyncio.current_task() is self.pending:
            self.choice = choice
            self.log("暂缓" if not choice else f"选择 · {LABELS[topics[choice - 1]]}")

    def owns_meal(self, slot: str) -> bool:
        item = self.items.get("meal", {})
        return "meal" in self.pool or item.get("last") == slot or item.get("status") == "muted"

    def select(self, bb: WorldStateBlackboard, now: float, unanswered: int = 0) -> Offer | None:
        self.refresh(bb, now)
        if not self.pool or bb.cognitive_load != "low":
            return None
        if self.heard and (now - self.heard[-1] < 600 or sum(now - t < 3600 for t in self.heard) >= 4):
            return None
        budget = 6 if bb.network_tier == "L1" else 3
        if (
            len(self.pool) > 1
            and self.infer
            and not self.pending
            and bb.silence_min >= 0.5
            and (not self.calls or now - self.calls[-1] >= 180)
            and sum(now - t < 3600 for t in self.calls) < budget
        ):
            self.calls.append(now)
            context = f"连续驾驶{int(bb.continuous_driving_min)}分钟，连续未答{unanswered}次。"
            for topic, (_, end) in self.pool.items():
                age = bb.trip_day - self.items[topic]["day"]
                context += f"{LABELS[topic]}来自{age}天前，建议有效期剩{int(end - now)}秒。"
            self.pending = asyncio.create_task(self._rank(list(self.pool), context))
        if (self.pending and not self.pending.done()) or not self.choice:
            return None
        return list(self.pool.values())[self.choice - 1][0]

    def valid(self, offer: Offer, bb: WorldStateBlackboard, now: float):
        self.refresh(bb, now)
        return self.pool.get(offer.topic, (None,))[0] == offer

    def confirm(self, offer: Offer, now: float):
        self.heard.append(now)
        self.followup = (offer, now + 45)
        self.items[offer.topic]["last"] = offer.key
        self.pool.pop(offer.topic, None)
        self.cancel()
        self.log(f"{LABELS[offer.topic]} · 已听")
        self.save()

    def prepared_reply(self, text: str, bb: WorldStateBlackboard, now: float) -> str | None:
        if not self.followup or now > self.followup[1] or bb.cognitive_load != "low":
            return None
        offer = self.followup[0]
        if not offer.place or not re.fullmatch(
            r"(?:好[啊的呀]?|行|可以|要|查查|帮我看看|看看|哪里|在哪儿?)[。！?？]*", text.strip()
        ):
            return None
        if offer.topic == "daylight" and self.planner and self.planner.view(bb):
            return self.planner.describe(bb)
        ahead = self.planner.sections(bb)[0] if self.planner else None
        if (self.store and self.store.trip != bb.trip_id) or offer not in opportunities(bb, self.limit, ahead):
            return "刚才的路书信息已经变化了，我先不报地点。"
        if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·（）() ]{1,24}", offer.place):
            return None
        if offer.topic == "snow":
            return f"路书上标的是{offer.place}，能不能看到雪山还得看现场天气。"
        if offer.topic == "daylight":
            return f"路书上前面有{offer.place}，可以先考虑那里，住宿和到达时间还没确认。"
        if offer.topic == "meal" and bb.nearby.get("nearest_meal", {}).get("name") == offer.place:
            return f"附近有{offer.place}，营业情况还没确认。"
        return f"路书上前面的补给点是{offer.place}，具体餐馆还没确认。"

    def snapshot(self, now: float):
        return {
            "shared": bool(self.interests.weights),
            "weights": {LABELS[k]: v for k, v in self.interests.weights.items() if k in LABELS},
            "items": [{"label": LABELS[k], "day": v["day"], "status": v["status"]} for k, v in self.items.items()],
            "offers": [
                {"label": LABELS[o.topic], "seconds": max(0, int(end - now))} for o, end in self.pool.values()
            ],
            "ranking": bool(self.pending and not self.pending.done()),
            "calls": sum(now - t < 3600 for t in self.calls),
            "history": list(self.history),
        }
