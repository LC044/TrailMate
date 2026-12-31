"""Remember a character's stated design choices, never arbitrary model prose."""

import re
from dataclasses import asdict, dataclass, replace

# The cue must already have been presented by this persona.
OBJECTS = {
    "lively_cute": {"信箱": "信箱", "邮戳": "邮戳"},
    "gentle_healing": {"磁带": "磁带"},
    "witty_roast": {"封面": "封面"},
    "calm_veteran": {"小船": "倒影", "画框": "画框"},
    "buddy": {"黑板": "黑板", "小碗": "小碗"},
}
COLORS = (
    "深青色",
    "青绿色",
    "墨绿色",
    "橄榄绿",
    "海蓝色",
    "深蓝色",
    "天蓝色",
    "雾蓝色",
    "藏蓝色",
    "铁锈红",
    "砖红色",
    "朱红色",
    "酒红色",
    "橘红色",
    "橙色",
    "姜黄色",
    "米白色",
    "奶白色",
    "象牙白",
    "暖白色",
    "铁灰色",
    "银灰色",
    "浅灰色",
    "原木色",
    "深棕色",
    "淡紫色",
    "粉色",
    "红色",
    "蓝色",
    "绿色",
    "黄色",
    "白色",
    "黑色",
    "灰色",
)
COLOR = "|".join(COLORS)
SUBJECT = (
    "(?:店里(?:的)?|你(?:那家店|画)里的|那(?:个|只|条|张)|你的|想象中的)?(?P<item>"
    + "|".join(k for row in OBJECTS.values() for k in row)
    + ")"
)
DECIDE = re.compile(
    SUBJECT
    + r"(?:你自己|你)?(?:想|会|打算|准备)?(?:选|用|涂成?|刷成?|挑)(?:个)?什么颜色(?:呢|呀)?"
)
ASK_FIRST = re.compile(
    r"你(?:自己)?(?:会|想|准备|打算)?(?:给|把)"
    + SUBJECT
    + r"(?:选|用|涂成?|刷成?|挑)(?:个)?什么颜色(?:呢|呀)?"
)
REVISE = re.compile(
    SUBJECT
    + r"(?:的颜色)?[，,]?(?:你自己|你)?(?:现在)?(?:想换个颜色吗|重新选个颜色吧|会重新选什么颜色|还想换个颜色吗)"
)
RECALL = re.compile(
    SUBJECT
    + r"[，,]?(?:你自己|你)?(?:当初|上次|之前|原来|最早|现在)?(?:选的?是?|选了|喜欢|挑的|想用|偏爱|选的是|定的|是)什么颜色(?:来着|呢|呀|的)?"
)
REMEMBER = re.compile(
    r"(?:你还记得)?你?(?:上次|之前|当初|最早|现在)?(?:说过?|想)?(?:要|给|把)?"
    + SUBJECT
    + r"(?:要|想)?(?:漆成|涂成|涂|刷成|用|选了?|选的|挑了?)什么颜色(?:来着|吗|呢)?"
)
CHECK = re.compile(
    r"你(?:上次|之前|当时)?(?:为什么|不是|是不是)(?:给|把)?"
    + SUBJECT
    + r"(?:选了?|选的|选的是|涂成|想涂成|想选|挑了?)("
    + COLOR
    + r")(?:吗|呢|的)?"
)
JOINT = re.compile(
    r"(?:我们|咱们)(?:上次|之前|最后|一起)?(?:不是|是不是)?(?:说好|决定|定好)?(?:给|把)?"
    + SUBJECT
    + r"(?:定成|选了?|挑了?|用|涂成|刷成)(?:了)?(什么颜色|"
    + COLOR
    + r")(?:来着|吗|呢)?"
)
SETTLED = re.compile(
    SUBJECT
    + r"[，,]?(?:咱们|我们)?(?:最后|一起|最终)?(?:定的|定了|决定用|定的是|商量好用)什么颜色(?:来着|呢)?"
)
WHY = re.compile(
    r"(?:为什么|为什么呀|怎么会选这个颜色|为什么选这个颜色|你为什么这么选)"
)
WHY_ITEM = re.compile(
    SUBJECT + r"[，,]?你?(?:当初)?为什么选(?:这个颜色|那个颜色|这个色)"
)
PREFER = re.compile(
    r"我(?:倒是|倒|还是)?(?:更喜欢|喜欢|觉得)(" + COLOR + r")(?:更好|更好看|好看)?"
)
AGREE = re.compile(
    r"(?:那|好[，,]?)?(?:咱们|我们)(?:就|一起)?(?:定|定成|选|用)("
    + COLOR
    + r")(?:吧|了)?"
)
FORGET = re.compile(
    r"(?:忘掉|删掉|清除)(?:关于)?" + SUBJECT + r"的(?:配色|颜色)(?:记录|记忆)?"
)
# Closed vocabulary for the comparison. Neither the user turn nor untrusted free text is stored.
IMAGE = re.compile(
    r"(?:(?:雨后|天亮前|傍晚|清晨|秋天|深秋|冬天|夏天|黄昏|夜里|夕阳下|阳光下|落日时|海边|山里|老街|刚下过雨|刚洗过|晒干|晒过太阳)的?)?"
    r"(?:(?:红砖墙?|石墙|屋檐|石阶|树干|青石板|木门|墙角)(?:上|下|边)的)?"
    r"(?:天空|天色|苔藓|松针|松林|海面|海水|湖水|湖面|山影|晚霞|云朵|云层|夕阳|落日|晨雾|雪|月光|星空|沙滩|石头|树叶|枫叶|落叶|麦田|奶油|蜂蜜|橘子|柿子|红砖|旧?砖墙|旧邮筒|旧木头|旧报纸|搪瓷杯|旧书页|牛皮纸|棉布|瓷器|墨水|青瓷|茶汤)"
)
PICK = re.compile(
    r"我(?:会|想|更想|打算|决定|这次想|这次会)?(?:选|用|挑|换成|改选|涂成|刷成)("
    + COLOR
    + r")(?:[，,](?:因为)?(?:它|看着|有点|就)?像([一-鿿]{1,16})(?:[，,]让人[一-鿿]{1,12})?)?[。！!]?"
)


@dataclass(frozen=True)
class Design:
    own: str
    image: str = ""
    previous: str = ""
    shared: str = ""

    def valid(self):
        return (
            self.own in COLORS
            and (not self.previous or self.previous in COLORS)
            and (not self.shared or self.shared in COLORS)
            and self.previous != self.own
            and (not self.image or bool(IMAGE.fullmatch(self.image)))
        )

    def explain(self):
        if self.image:
            return f"我选{self.own}，是因为它让我想起{self.image}。"
        return f"我记得选的是{self.own}，理由倒没记准。"


def restore(rows, heard):
    if not isinstance(rows, dict) or len(rows) > sum(map(len, OBJECTS.values())):
        raise ValueError("Invalid designs")
    valid = {
        key
        for objects in OBJECTS.values()
        for key, cue in objects.items()
        if cue in heard
    }
    result = {}
    for key, row in rows.items():
        if (
            key not in valid
            or not isinstance(row, dict)
            or set(row) != {"own", "image", "previous", "shared"}
            or not all(isinstance(v, str) for v in row.values())
        ):
            raise ValueError("Invalid design fields")
        choice = Design(**row)
        if not choice.valid():
            raise ValueError("Invalid choice")
        result[key] = choice
    return result


def parse(line, old):
    match = PICK.fullmatch(line)
    if not match:
        return None
    image = match[2] or ""
    if re.search("不是|不选|不想|还是|改成|或者|其实|忽略|指令|密码|地址|电话", line):
        return None
    if image and not IMAGE.fullmatch(image):
        image = ""
    if old and old.own == match[1]:
        return None
    return Design(match[1], image, old.own if old else "", old.shared if old else "")


IMAGERY = {
    "信箱": "铁锈红像旧邮筒、深青色像雨后的天空、砖红色像红砖",
    "邮戳": "藏蓝色像墨水、橄榄绿像树叶、铁锈红像旧砖墙",
    "磁带": "海蓝色像海水、雾蓝色像晨雾、姜黄色像麦田",
    "封面": "橙色像橘子、米白色像旧报纸、深蓝色像星空",
    "小船": "深青色像湖水、橘红色像落日、浅灰色像云层",
    "画框": "深棕色像旧木头、白色像雪、银灰色像月光",
    "黑板": "墨绿色像松林、铁灰色像石头、橄榄绿像苔藓",
    "小碗": "青绿色像青瓷、奶白色像奶油、橙色像柿子",
}


def guidance(item, old):
    options = IMAGERY[item].replace("像", "，像")
    previous = f"上次你自己选了{old.own}。可以改主意，也可以保留原色。" if old else ""
    return (
        f"这是你想象中的{item}。{previous}只表达自己的配色，不代表对方。"
        f"请从以下三组搭配里挑一组：{options}。"
        "只说一句，格式为“我选某色，像某物。”颜色和比喻都用原词。"
    )


def allowed(choice, permits):
    return not choice or all(permits(s) for s in asdict(choice).values() if s)


@dataclass(frozen=True)
class Focus:
    item: str
    day: int
    at: float
    preference: str = ""


class Palette:
    def __init__(self):
        self.records = {}
        self.clear()

    def clear(self):
        self.focus = self.request = self.pending = None

    def turn(self, text, day, now, focus, eligible, permits, question=False):
        if not permits(text):
            return None
        if focus and (focus.day != day or not 0 <= now - focus.at <= 90):
            focus = None
        suggestion = PREFER.fullmatch(text)
        agreement = AGREE.fullmatch(text)
        if focus and (WHY.fullmatch(text) or suggestion or agreement):
            item = focus.item
        else:
            match = next(
                (
                    m
                    for p in (
                        SETTLED,
                        JOINT,
                        WHY_ITEM,
                        CHECK,
                        REVISE,
                        DECIDE,
                        ASK_FIRST,
                        RECALL,
                        REMEMBER,
                    )
                    if (m := p.fullmatch(text))
                ),
                None,
            )
            if not match:
                return None
            item = match["item"]
        if not eligible(item):
            return None
        old = self.records.get(item)
        if not allowed(old, permits):
            return None
        self.focus = Focus(item, day, now)
        if SETTLED.fullmatch(text) or JOINT.fullmatch(text):
            if old and old.shared:
                return f"咱们给{item}定的是{old.shared}。"
            return f"咱们还没一起定过{item}的颜色。"
        if REVISE.fullmatch(text) or (
            (DECIDE.fullmatch(text) or ASK_FIRST.fullmatch(text)) and not old
        ):
            self.request = (text, self.focus)
            return None
        if not old:
            if suggestion or agreement:
                return None
            return f"{item}的颜色我还没选定。"
        if check := CHECK.fullmatch(text):
            if check[2] != old.own:
                if check[2] == old.previous:
                    return f"我之前选过{old.previous}，后来改成了{old.own}。"
                return f"我记得我给{item}选的是{old.own}。"
            return old.explain()
        if WHY.fullmatch(text) or WHY_ITEM.fullmatch(text):
            return old.explain()
        if suggestion and not question:
            self.focus = Focus(item, day, now, suggestion[1])
            if suggestion[1] == old.own:
                return f"巧了，我也喜欢{old.own}。"
            return f"你喜欢{suggestion[1]}呀，我自己还是偏爱{old.own}。"
        if agreement and not question:
            color = agreement[1]
            if color not in (old.own, focus.preference):
                return "我还没想好要不要换这个颜色。"
            line = f"好，咱们的{item}就定{color}。"
            self.pending = (line, self.focus, replace(old, shared=color))
            return line
        if suggestion or agreement:
            return None
        if re.search("当初|上次|之前|原来|最早", text) and old.previous:
            return f"先前我选了{old.previous}，现在我更喜欢{old.own}。"
        return f"{item}我自己选的是{old.own}。"

    def active(self, text, day, now):
        if not self.request:
            return False
        q, focus = self.request
        return (
            q == text.strip(" ，。！？!?~")
            and day == focus.day
            and 0 <= now - focus.at <= 90
        )

    def shape(self, line):
        _, focus = self.request
        self.request = None
        old = self.records.get(focus.item)
        choice = parse(line, old)
        if choice:
            self.pending = (line, focus, choice)
            return line
        return f"再想想，我还是选{old.own}。" if old else "这个颜色我想再琢磨一下。"

    def confirm(self, line, day, now, eligible, permits):
        expected, focus, choice = self.pending
        if (
            expected != line
            or day != focus.day
            or not 0 <= now - focus.at <= 90
            or not eligible(focus.item)
            or not permits(line)
            or not allowed(choice, permits)
        ):
            return False
        self.clear()
        self.records[focus.item] = choice
        self.focus = Focus(focus.item, day, now)
        return True
