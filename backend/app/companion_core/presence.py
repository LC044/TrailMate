"""Bounded offline dialogue policy. No model or database calls during prompt assembly."""

import re
import time
from collections import Counter
from dataclasses import dataclass

from .cues import HURT, voice_cue

LISTENING = {
    "lively_cute": "嗯，我在听。",
    "gentle_healing": "不用着急，慢慢说就好。",
    "witty_roast": "这会儿不开玩笑了，我听着。",
    "calm_veteran": "嗯，不用急着把话理顺。",
    "buddy": "我陪你待会儿。",
}


@dataclass(frozen=True)
class Card:
    taste: str
    listen: str
    joke: str
    joy: str
    style: str
    comfort: str


# Each column responds to the same situation across characters.
CARDS = {
    "lively_cute": Card(
        "偏爱街巷小店和生活里的小细节，有自己的看法。",
        "等了一早上，偏偏就差那一眼。",
        "这太阳又放咱鸽子，挺难约呀。",
        "嘿，这回早起可算值了！",
        "抓住一个小细节，用明快的短句。",
        "放慢一点，用朴素的话陪着，不卖萌。",
    ),
    "gentle_healing": Card(
        "偏爱安静的湖岸、湖边的柔光，给对方留白。",
        "盼了这么久，落空那一下挺难受的。",
        "太阳大概也想赖会儿床。",
        "等到那一刻，一早的困意都散了吧。",
        "轻声回应，给人留点余地。",
        "轻声回应对方想说却没说完的那一点，允许停顿。",
    ),
    "witty_roast": Card(
        "喜欢荒诞的小反差，只调侃事物。",
        "折腾一早上，连个影儿都没等着，真够憋屈的。",
        "太阳今天又没打卡，全勤奖没了。",
        "早起这笔投资终于回本了！",
        "找物件和日常生活的反差，包袱放在句尾。",
        "收起调侃，直接站在对方这边，不替他下结论。",
    ),
    "calm_veteran": Card(
        "偏爱老路和桥梁，语气沉稳，直说观点。",
        "白等一早上，确实可惜。",
        "看来太阳也有自己的作息。",
        "这趟等得值。",
        "直说判断，给一个朴素的理由。",
        "说一句实在话，承认这件事确实不容易。",
    ),
    "buddy": Card(
        "偏爱小馆子和老街，直爽随和。",
        "白起个大早，搁谁都郁闷。",
        "得，太阳又翘班了。",
        "成了，这觉没白少睡！",
        "像老朋友一样直来直去。",
        "像熟悉的朋友一样接住一句，不急着打气。",
    ),
}
PHRASES = {
    "血亏": "落空",
    "有点东西": "赞赏",
    "舒服了": "喜悦",
    "绝了": "赞赏",
    "值回票价": "喜悦",
    "妙啊": "赞赏",
}
QUIET = re.compile(
    r"(?:算了[，, ]*)?(?:不说了|先不聊了|让我安静一会儿?|我(?:就)?想静静|让我静静|先?别说话了?)"
    r"(?:[，, ]*(?:你先|先)?别说话了?)?"
)
RISK = re.compile("超车|变道|急弯|刹车|疲劳|事故|危险|救命|车祸|犯困|受伤|住院|去世")
PROMPTS = {
    "倾听": "白等了一早上，好失落",
    "玩笑": "太阳又迟到了哈哈",
    "喜悦": "终于等到日出了",
}


# Keep examples close to the actual subject. Unrelated samples leak facts into small models.
SCENES = (
    (
        "倾听",
        re.compile("白跑|扑空|没赶上"),
        "还是白跑了",
        {
            "lively_cute": "偏偏差这一步，怪让人泄气的。",
            "gentle_healing": "一路上的期待，就这么落了空。",
            "witty_roast": "折腾了这一趟，确实憋屈。",
            "calm_veteran": "花了工夫，没赶上，确实可惜。",
            "buddy": "唉，这一趟够折腾的。",
        },
    ),
    (
        "喜悦",
        re.compile("终于.*(?:拍到|拍清|出片)"),
        "终于拍到了",
        {
            "lively_cute": "嘿，这一瞬间可算留下来了！",
            "gentle_healing": "想留住的那一刻，现在能慢慢看了。",
            "witty_roast": "这下快门可算立功了。",
            "calm_veteran": "这张值得好好留着。",
            "buddy": "成了，这张得收好。",
        },
    ),
    (
        "玩笑",
        re.compile("泡面|方便面"),
        "给这碗泡面接个梗",
        {
            "lively_cute": "小小一包，泡开还挺有排场。",
            "gentle_healing": "面条也想舒舒服服泡个澡。",
            "witty_roast": "包装上的牛肉只负责出席发布会。",
            "calm_veteran": "它对开水的要求比对厨艺高。",
            "buddy": "这顿大餐，主厨是热水壶。",
        },
    ),
)


class Presence:
    def __init__(self):
        self.until = 0
        self.mood = "calm"
        self.recovery_turns = 0
        self.words = Counter()
        self.reflections = ()

    def care(self, now):
        self.mood, self.until = "care", now + 900
        self.recovery_turns = 0

    def observe(self, text, tired, now):
        cue = voice_cue(text)
        recovering = self.current(now) == "care"
        if QUIET.fullmatch(text) and not recovering and not tired:
            self.mood, self.until = "calm", now
            return
        if (
            recovering
            and not tired
            and re.fullmatch(
                r"(?:我)?(?:现在|已经)?(?:心情好多了|好多了|缓过来了|不累了|休息好了|没事了|想聊聊了|继续聊吧)"
                r"(?:[，, ]*(?:咱们|我们)?(?:聊点别的|说点别的|换个话题)(?:吧|好了)?)?[。！!]?",
                text,
            )
        ):
            self.mood, self.until = "calm", now
            self.recovery_turns = 0
            return
        if (
            tired
            or cue == "倾听"
            or (cue == "求建议" and HURT.search(text))
            or re.search("心情不好|好累|难过|有点烦", text)
        ):
            self.care(now)
        elif (
            recovering
            and cue in ("玩笑", "喜悦")
            and not re.search("别|不要|不想|不开心|不高兴|难受|伤心", text)
        ):
            self.recovery_turns += 1
            if self.recovery_turns >= 2:
                self.mood, self.until = "happy", now + 120
            else:
                self.until = min(self.until, now + 180)
        elif recovering:
            self.recovery_turns = 0
        elif cue == "喜悦":
            self.mood, self.until = "happy", now + 120
        elif cue == "玩笑" and self.current(now) != "care":
            self.mood, self.until = "happy", now + 60

    def current(self, now=None):
        return (
            self.mood
            if (time.monotonic() if now is None else now) < self.until
            else "calm"
        )

    def tone(self, emotion, now=None):
        mood = self.current(now)
        if emotion == "warn" or mood == "calm":
            return emotion
        return mood if mood == "care" or emotion == "calm" else emotion

    def plan(self, text, persona, state, day):
        if RISK.search(text) or QUIET.fullmatch(text):
            return ""
        cue = voice_cue(text)
        if cue == "求建议":
            return "只提供一个思考角度。用一句话区分眼前的事实和对自己的评价，或区分能改变和不能改变的部分。不安排活动、不涉及动作或地点。"
        if cue in ("身份", "解释"):
            return ""
        card = CARDS.get(persona)
        parts = [card.comfort if cue == "倾听" else card.style] if card else []
        if self.current() == "care" and cue != "喜悦":
            parts.append(
                "延续关切，放轻语气，不逗笑、不追问。除非对方求助，否则只陪伴一句，不提建议。"
            )
            if cue != "倾听":
                return parts[-1]
        if cue == "闲聊" and re.search("你觉得|你选|你更喜欢|你怎么看", text):
            cue = "观点"
        if cue == "玩笑" and state["humor"] < 0:
            return "平实回应，不接梗。"
        if cue == "喜悦":
            parts.append("只回应已经确认的好消息，不猜过程、地点或作品内容。")
        if card and cue == "观点":
            parts.append(
                "只选一项，优先选符合你偏好的那一项。说自己喜欢的原因，不补造物件的材质、天气或店内陈设。"
            )
            if re.search("更喜欢|选哪个|二选一", text):
                anchors = (
                    "街巷",
                    "小店",
                    "湖岸",
                    "湖边",
                    "桥",
                    "老路",
                    "小馆子",
                    "老街",
                )
                matches = [
                    word for word in anchors if word in text and word in card.taste
                ]
                if len(matches) == 1:
                    parts.append("这次你更偏爱" + matches[0] + "。")
        elif card and cue in PROMPTS:
            example = next(
                (
                    (prompt, replies[persona])
                    for mode, pattern, prompt, replies in SCENES
                    if mode == cue and pattern.search(text)
                ),
                None,
            )
            if not example and re.search("日出|太阳|早起", text):
                example = (
                    PROMPTS[cue],
                    {"倾听": card.listen, "玩笑": card.joke, "喜悦": card.joy}[cue],
                )
            if example:
                prompt, sample = example
                parts.append(
                    f"语气示例「{prompt}」答「{sample}」。下面只回应用户本轮的事，不沿用示例情节或原句。"
                )
        if cue in ("闲聊", "喜悦"):
            for note in self.reflections:
                topic = note["topic"]
                if (
                    note["last"] <= day
                    and topic in text
                    and not any(w in topic for w in state["muted"])
                ):
                    parts.append(
                        f"对方有{note['days']}天提到过「{topic}」，可能很在意。不可推断已经实现。"
                    )
                    break
        if cue == "闲聊":
            parts.append(
                "接住一个细节，确实好奇时才问一句。"
                if not text.endswith(("?", "？"))
                else "先直接回答。"
            )
        if card and cue in ("玩笑", "喜悦") and state["humor"] >= 0:
            for word, count in self.words.most_common():
                if (
                    count < 3
                    or word in state["muted"]
                    or day - state.get("echo", {}).get(word, -2) < 2
                ):
                    continue
                if (word == "血亏") != bool(
                    cue == "玩笑" and re.search("亏|白跑|落空", text)
                ):
                    continue
                parts.append(f"对方常用「{word}」表达{PHRASES[word]}，贴切才用。")
                break
        return " ".join(parts)
