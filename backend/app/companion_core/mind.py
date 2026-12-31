"""Short-lived personal associations. Only heard lines can be followed up."""

import re
from dataclasses import asdict, dataclass

from . import palette
from .cues import CHANGE_TOPIC
from .presence import CARDS, LISTENING, QUIET, Presence
from .projects import ASK_PROJECT, DELIGHT, OBJECTS, PROJECTS, REVISIT, SUGGESTION


@dataclass(frozen=True)
class Thought:
    cue: str
    line: str
    reason: str
    topic: str


# Imagined details are explicitly framed as choices, never sensor observations.
STREET = Thought(
    "老街",
    "我要是开家小店，招牌一定自己手写。",
    "哪怕那个字写歪了，隔两条街也认得出来。",
    "人文",
)
SEA = Thought(
    "海边",
    "要我挑个海边的声音，我会留退潮时小石子滚回去那一声。",
    "浪一响就把它盖住了，偏偏我最喜欢那一小截。",
    "风景",
)
SONG = Thought(
    "老歌",
    "我想给那些只记得前奏的老歌单独做张歌单。",
    "歌名忘得干干净净，前两个音一响，下一句却会哼了。",
    "音乐",
)
BRIDGE = Thought(
    "老桥",
    "画一座老桥的话，我会先画它底下的倒影。",
    "桥得规规矩矩的，倒影就随它歪去。",
    "人文",
)
NOODLE = Thought(
    "面馆",
    "我开面馆的话，菜单上就留两行，今天吃的，和明天还想吃的。",
    "第二行留白，等熟客自己填。",
    "吃喝",
)
SUN = Thought(
    "日出",
    "日出的照片要是能多留一张，我偏想留太阳还没冒头那张。",
    "那会儿天已经有颜色了，最亮的那一点还得靠想象。",
    "风景",
)
DUSK = Thought(
    "晚霞",
    "要给晚霞挑个相框，我想用一扇旧窗。",
    "有两道窗格挡着，反倒像把整片天带回了家。",
    "风景",
)
THOUGHTS = (STREET, SEA, SONG, BRIDGE, NOODLE, SUN, DUSK)
FAVORITE = dict(
    zip(
        ("lively_cute", "gentle_healing", "witty_roast", "calm_veteran", "buddy"),
        THOUGHTS[:5],
        strict=True,
    )
)
ASK = re.compile(
    "你(?:自己)?(?:刚才|这会儿|现在|刚刚)?(?:在)?想(?:什么|啥)(?:呢|呀|啊)?"
)
WHY = re.compile("为什么(?:呀|呢|啊)?|怎么说|然后呢|说来听听|接着说|展开说说")
CUE = re.compile(
    r"(?:我)?(?:一直|今天|最近)?(?:很喜欢|喜欢|特别喜欢|最喜欢|好喜欢|终于拍到了?|终于看到了?)(?:听|逛|去)?(老街|海边|老歌|老桥|面馆|日出|晚霞)(?:了|啦)?"
)
REST = {
    "不用找话题",
    "不用特意找话题",
    "安静陪我一会儿",
    "陪我安静一会儿",
    "就这么陪我待会儿",
}
SHOPS = {
    STREET: ("慢半拍", "卖明信片，留一张大桌子给人慢慢写。"),
    NOODLE: ("再来一碗", "我想卖葱油拌面，菜单第二行还是留给熟客填。"),
}
SHOP_TALK = re.compile(
    "招牌|你那家|那家店|店里|小店|面馆|店名|菜单|明信片|桌子|店门|柜台|店长|慢半拍|再来一碗|营业|卖什么"
)
PAUSE = re.compile(
    r"(?:别再提|别聊|不要再提|不想聊)(?:了|这个|那个|你那家|那家|你的)?(?:店|小店|面馆|歌单|录音|画|这个话题|这件事|慢半拍|再来一碗)(?:了|吧)?"
)
RESUME = re.compile(
    r"(?:可以再聊|继续聊|我想听听)(?:你那家|那个|你的|那家)?(?:店|小店|面馆|歌单|录音|画|想法)(?:了|吧)?"
)
STOP = re.compile(
    "(?<!特)别|不聊|不喜欢|忘掉|算了|不想|换个话题|结束|不用再|导航|附近|查一下|在哪里|多少钱|几点|怎么走"
)
NAME = re.compile(
    r"(?:那|你的|你那家|那家|你开(?:的)?)?(?:店名|店|小店|面馆|招牌)?(?:叫|想叫|打算叫)(?:什么名字|什么|啥)(?:呢|呀|啊|来着)?"
)
GOODS = re.compile(
    r"(?:那|你|店里|你那家店|那家店|你店里)?(?:打算|想|准备)?卖(?:什么|啥)(?:呢|呀|啊)?"
)
PAST = re.compile(
    "记得|还记着|那年|以前|当年|曾经|小时候|上回|上次|第一笔|第一单|开业那天|来过|坐过|用过|陪我|跟我一起|我家|我爸|我妈"
)
THREADS = {
    name: (
        favorite,
        *(
            Thought(idea.subject, idea.line, idea.reason, favorite.topic)
            for idea in PROJECTS[name]
        ),
    )
    for name, favorite in FAVORITE.items()
}


MOOD = re.compile(
    "你(?:自己)?(?:现在|这会儿|今天)?的?心情(?:怎么样|怎样|如何|好吗|好不好)[呀啊呢嘛]?"
)
APPROVAL = re.compile(
    "(?:这个|这)(?:主意|想法|点子)(?:不错|好棒|真好|好有意思|我喜欢|挺好)"
)


class Companion:
    """One conversational partner. The host supplies a day number and a monotonic clock."""

    def __init__(self, personality="lively_cute", *, permits=None, presence=None):
        self.personality = personality
        self.permits = permits or (lambda text: True)
        self.presence = presence or Presence()
        self.quiet_until = 0
        self.reset_projects()

    def reset_projects(self):
        self.palette = palette.Palette()
        self.spent = set()
        self.paused = set()
        self.shared_day = None
        self.clear()

    def checkpoint(self):
        """Only confirmed ideas and constrained design fields, never the transcript."""
        data = {"version": 1, "heard": sorted(t.cue for t in self.spent)}
        if self.palette.records:
            data.update(
                version=2,
                designs={k: asdict(v) for k, v in self.palette.records.items()},
            )
        return data

    def restore(self, data):
        if (
            not isinstance(data, dict)
            or data.get("version") not in (1, 2)
            or not isinstance(data.get("heard"), list)
        ):
            raise ValueError("Unrecognized companion checkpoint")
        known = {t.cue: t for chain in THREADS.values() for t in chain}
        known.update({t.cue: t for t in THOUGHTS})
        if any(not isinstance(k, str) or k not in known for k in data["heard"]):
            raise ValueError("Unknown project detail")
        designs = (
            palette.restore(data.get("designs"), data["heard"])
            if data["version"] == 2
            else {}
        )
        self.reset_projects()
        self.palette.records = designs
        self.spent.update(known[k] for k in data["heard"])

    def project(self, text, day, now, name):
        chain = THREADS[name]
        root = chain[0]
        if not self.allowed(root):
            return None
        request = SUGGESTION.fullmatch(text)
        revisit = REVISIT.fullmatch(text)
        if revisit and (revisit[1] not in OBJECTS[name] or root not in self.spent):
            return None
        if request:
            if root not in self.spent or not self.permits(text):
                return None
            choice = next(
                (t for t in chain[1:] if t.cue == request[1] and t not in self.spent),
                None,
            )
        elif revisit or ASK_PROJECT.fullmatch(text):
            choice = next(
                (t for t in chain if t not in self.spent and self.allowed(t)), None
            )
            if not choice:
                return "最近没添新点子，先让这些想法搁一搁。"
        else:
            return None
        if choice and self.allowed(choice):
            self.offered = choice, day, now, name
            return choice.line
        return None

    def clear(self):
        self.palette.clear()
        self.resonance = None
        self.scene = None
        self.pending = None
        self.offered = None
        self.heard = None
        self.dispatched = False

    def new_turn(self, text):
        # Tool turns can bypass TripCompanion.listen entirely.
        clean = text.strip(" ，。！？!?~")
        self.palette.pending = self.palette.request = None
        if not any(
            p.fullmatch(clean) for p in (palette.AGREE, palette.PREFER, palette.WHY)
        ):
            self.palette.focus = None
        if not ASK.fullmatch(clean):
            self.pending = None
        if not (
            WHY.fullmatch(clean) or ASK.fullmatch(clean) or APPROVAL.fullmatch(clean)
        ):
            self.heard = None
        if (
            self.scene
            and not CHANGE_TOPIC.fullmatch(clean)
            and (
                STOP.search(clean)
                or not (
                    SHOP_TALK.search(clean)
                    or NAME.fullmatch(clean)
                    or GOODS.fullmatch(clean)
                    or WHY.fullmatch(clean)
                    or MOOD.fullmatch(clean)
                    or APPROVAL.fullmatch(clean)
                )
            )
        ):
            self.scene = None

    def persona(self):
        name = self.personality() if callable(self.personality) else self.personality
        return name if name in CARDS else None

    def allowed(self, thought):
        return thought not in self.paused and self.permits(
            thought.cue + thought.line + thought.reason
        )

    def available(self, now):
        return (
            self.persona()
            and now >= self.quiet_until
            and self.presence.current(now) != "care"
        )

    def feeling(self, day, now):
        """A confirmed idea can linger briefly. Support for the other person takes priority."""
        if self.presence.current(now) == "care":
            return "care"
        if self.resonance:
            thought, d, at, name = self.resonance
            if (
                day == d
                and self.persona() == name
                and 0 <= now - at < 900
                and self.allowed(thought)
                and self.allowed(FAVORITE[name])
            ):
                return "delighted" if now - at < 120 else "content"
        return "calm"

    def design_allowed(self, item):
        name = self.persona()
        cue = palette.OBJECTS.get(name, {}).get(item)
        return bool(
            cue
            and self.permits(item)
            and self.allowed(FAVORITE[name])
            and any(t.cue == cue and self.allowed(t) for t in self.spent)
        )

    def forget_design(self, text):
        match = palette.FORGET.fullmatch(text.strip(" ，。！!"))
        if not match or match["item"] not in palette.OBJECTS.get(self.persona(), {}):
            return False
        self.clear()
        self.palette.records.pop(match["item"], None)
        return True

    def respond(self, text, day, now, *, observed=False, question=False):
        if self.forget_design(text):
            return "好，这个配色就不留了。"
        question = question or text.endswith(("?", "？"))
        text = text.strip(" ，。！？!?~")
        focus = self.palette.focus
        previous, pending, scene, afterglow = (
            self.heard,
            self.pending,
            self.scene,
            self.resonance,
        )
        self.clear()
        name = self.persona()
        if not name:
            return None
        recovering = self.presence.current(now) == "care"
        if not observed:
            self.presence.observe(text, False, now)
            if recovering and self.presence.current(now) != "care":
                return "嗯，听你这么说我就放心些了。"
        if PAUSE.fullmatch(text):
            self.paused.update(THREADS[name])
            return "好，不提了。"
        if RESUME.fullmatch(text):
            self.paused.difference_update(THREADS[name])
            return "好呀。"
        if text in REST or QUIET.fullmatch(text):
            self.quiet_until = now + 900
            return "嗯。"
        if not self.available(now):
            return None
        answer = self.palette.turn(
            text, day, now, focus, self.design_allowed, self.permits, question
        )
        if answer or self.palette.request:
            self.scene = scene
            return answer
        if not CHANGE_TOPIC.fullmatch(text) and not STOP.search(text):
            self.resonance = afterglow
        if previous and APPROVAL.fullmatch(text):
            thought, d, at, who = previous
            if (
                d == day
                and who == name
                and 0 <= now - at <= 60
                and self.allowed(thought)
            ):
                self.resonance = previous
                self.scene = scene
                return "嘿，我也越想越喜欢了。"
        if MOOD.fullmatch(text):
            feeling = self.feeling(day, now)
            if feeling in ("delighted", "content"):
                self.scene = scene
                cue = self.resonance[0].cue
                if feeling == "delighted":
                    return DELIGHT[name].format(cue=cue)
                return f"这会儿挺放松，想起{cue}还是觉得有意思。"
            if not observed:
                return "我这会儿挺平静的。"
        if reply := self.project(text, day, now, name):
            return reply
        if scene and CHANGE_TOPIC.fullmatch(text):
            return "好，聊点别的。"
        if (
            scene
            and not STOP.search(text)
            and (
                SHOP_TALK.search(text)
                or NAME.fullmatch(text)
                or GOODS.fullmatch(text)
                or WHY.fullmatch(text)
            )
        ):
            shop, d, at, who = scene
            title, goods = SHOPS[shop]
            if (
                d == day
                and who == name
                and 0 <= now - at <= 600
                and self.allowed(shop)
                and self.permits(title + goods + text)
            ):
                self.scene = scene
                if NAME.fullmatch(text):
                    return f"我想叫它「{title}」。"
                if GOODS.fullmatch(text):
                    return goods
        if previous and (WHY.fullmatch(text) or ASK.fullmatch(text)):
            thought, d, at, who = previous
            if (
                d == day
                and who == name
                and 0 <= now - at <= 60
                and self.allowed(thought)
            ):
                return thought.reason
        if ASK.fullmatch(text):
            thought = FAVORITE[name]
            if pending:
                idea, d, at, who = pending
                if d == day and who == name and 0 <= now - at <= 1080:
                    thought = idea
            if not self.allowed(thought) or thought in self.spent:
                return "刚才在放空呢。"
            self.offered = thought, day, now, name
            return thought.line
        if match := CUE.fullmatch(text):
            thought = next(t for t in THOUGHTS if t.cue == match[1])
            if thought not in self.spent and self.allowed(thought):
                self.pending = thought, day, now, name
        return None

    def shop_prompt(self, text, current_day, now):
        if not self.scene or not SHOP_TALK.search(text) or STOP.search(text):
            return ""
        shop, day, at, name = self.scene
        title, goods = SHOPS[shop]
        if (
            not self.available(now)
            or not 0 <= now - at <= 600
            or day != current_day
            or name != self.persona()
            or not self.allowed(shop)
            or not self.permits(title + goods + text)
        ):
            return ""
        details = "".join(
            t.line
            for t in THREADS[name][1:]
            if shop == FAVORITE[name] and t in self.spent and self.allowed(t)
        )
        return (
            f"正在一起想象你想开的店。你自己的设想是「{title}」。{shop.line}{goods}"
            f"{details}"
            "用一句口语说出自己的选择和一个理由，三十字以内。不要写场景旁白。"
            "用‘我想’‘我会’这类假设语气，不虚构过去和眼前的事，不说对方同意过，不反问。"
        )

    def instructions(self, text, day, now):
        """Provide personality and relevant, confirmed ideas to a host's chat model."""
        text = text.strip(" ，。！？!?~")
        name = self.persona()
        if not name or not self.permits(text) or now < self.quiet_until:
            return ""
        if self.paused and (
            SHOP_TALK.search(text)
            or ASK_PROJECT.fullmatch(text)
            or REVISIT.fullmatch(text)
        ):
            return ""
        card = CARDS[name]
        if self.presence.current(now) == "care":
            return (
                card.comfort
                + "只说一句日常口语，最多二十个字。不用括号，不写动作，不描述场景，不讲道理，不反问。"
                "不讲自己的兴趣，不猜对方想哭或需要拥抱，不指挥对方做任何动作。对方明确求建议才给一个角度。"
            )
        scene = self.prompt(text, day, now)
        return (
            "你是有自己喜好的数字旅伴，跟熟人用中文聊天。"
            "不虚构身体、童年、亲历和对方的经历。不重复对方的话。"
            "最多两句，允许意见不同，不必反问。" + card.taste + card.style + scene
        )

    def prompt(self, text, day, now):
        """Only share project context for a relevant follow-up."""
        if not self.available(now) or not self.permits(text) or STOP.search(text):
            return ""
        if self.palette.active(text, day, now):
            item = self.palette.focus.item
            if self.design_allowed(item):
                return palette.guidance(item, self.palette.records.get(item))
            return ""
        scene = self.project_prompt(text, day, now)
        if scene:
            for item, choice in self.palette.records.items():
                if (
                    item in text
                    and self.design_allowed(item)
                    and palette.allowed(choice, self.permits)
                ):
                    scene += f"你给{item}选了{choice.own}。"
                    if choice.shared:
                        scene += f"两人商定的是{choice.shared}。"
        return scene

    def project_prompt(self, text, day, now):
        if scene := self.shop_prompt(text, day, now):
            return scene
        name = self.persona()
        chain = THREADS[name]
        if (
            chain[0] in self.spent
            and self.allowed(chain[0])
            and (
                any(
                    word in text and re.search("你那|那张|那家|那卷|那幅|你的", text)
                    for word in OBJECTS[name]
                )
                or any(t.cue in text and t in self.spent for t in chain[1:])
                or (
                    self.feeling(day, now) in ("content", "delighted")
                    and re.search("那两段|你刚才说的|那条船|那幅画|哪一段|那卷", text)
                )
            )
        ):
            return (
                "你自己的构想，还没实际发生。"
                + "".join(t.line for t in chain if t in self.spent and self.allowed(t))
                + "沿着这个设想回应一个具体细节，三十字以内，不补过去的事。"
            )
        return ""

    def phrase(self, draft, text, day, now):
        if self.palette.active(text, day, now):
            item = self.palette.focus.item
            if (
                not self.available(now)
                or not self.design_allowed(item)
                or not self.permits(draft)
            ):
                return ""
            return self.palette.shape(draft.strip())
        if self.prompt(text, day, now):
            return self.short_line(draft, text)
        if self.presence.current(now) == "care" and re.fullmatch(
            r"我?(?:今天|现在)?(?:有点|好|很|有些)?(?:难过|失望|不开心|心情不好)[。！!]*",
            text,
        ):
            spoken = re.sub(r"（[^）]*）|\([^)]*\)|\*[^*]*\*", "", draft).strip(" …\n")
            first = re.split(r"(?<=[。！？!?])", spoken, maxsplit=1)[0]
            if not 3 <= len(first) <= 28 or re.search(
                "抱抱|拥抱|哭|应该|建议|试试|为什么|[？?]", first
            ):
                return LISTENING.get(self.persona(), "嗯，我在听。")
            return first
        return draft

    def suggest(self, current_day, now):
        if not self.pending:
            return None
        thought, day, at, name = self.pending
        if (
            current_day != day
            or now - at > 1080
            or name != self.persona()
            or not self.allowed(thought)
            or thought in self.spent
        ):
            self.pending = None
            return None
        if not self.available(now) or self.shared_day == day or now - at < 480:
            return None
        return thought

    def short_line(self, draft, text):
        """The shop is imaginary. Keep one spoken sentence and reject invented history."""
        line = re.split(r"(?<=[。！？!?])", draft.strip(), maxsplit=1)[0]
        if (
            line
            and len(line) <= 46
            and not PAST.search(line)
            and self.permits(line)
            and not line.endswith(("？", "?"))
        ):
            return line
        if not self.scene:
            return "这点我还真没想好。"
        choice = re.match(
            r"(?:我会选|我想留|我想选|我会留)[^，。！？]{2,12}(?=，)", line
        )
        if choice and not PAST.search(choice[0]):
            fallback = choice[0] + "。"
        elif "雨" in text:
            fallback = "下雨天我想在门边多放几把伞，谁需要就拿走。"
        elif "旧" in text:
            fallback = (
                "我想留把旧藤椅，给写到一半想歇会儿的人坐。"
                if self.scene[0] == STREET
                else "我想留块旧黑板，每天换一道手写的菜。"
            )
        else:
            fallback = "这点我还真没想好。"
        return fallback if self.permits(fallback) else ""

    def confirm(self, line, day, now):
        if self.palette.pending:
            return self.palette.confirm(
                line, day, now, self.design_allowed, self.permits
            )
        proposal = self.offered or self.pending
        if not proposal:
            return
        thought, d, at, name = proposal
        if (
            line == thought.line
            and day == d
            and name == self.persona()
            and self.allowed(thought)
            and 0 <= now - at <= (90 if self.offered else 1110)
        ):
            if self.pending:
                self.shared_day = day
            self.clear()
            self.spent.add(thought)
            self.heard = thought, day, now, name
            if thought in THREADS[name][1:]:
                self.resonance = self.heard
            root = FAVORITE[name] if thought in THREADS[name] else thought
            if root in SHOPS:
                self.scene = root, day, now, name
            return True
        return False
