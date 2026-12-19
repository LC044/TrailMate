"""Local expression commands shared by the HUD and the speech pipeline."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Expression:
    label: str
    avatar: str
    voice: str
    personality: str
    emotion: str
    line: str
    aliases: tuple[str, ...]


STATES = {
    "joy": Expression("开心", "hiyori", "xiaoyi", "lively_cute", "excited", "开心上线！今天一起收集好心情。", ("喜", "乐", "快乐", "高兴", "活泼")),
    "gentle": Expression("温柔", "haru", "xiaoxiao", "gentle_healing", "care", "好呀，我会轻声陪着你。", ("温柔治愈", "治愈", "柔和")),
    "playful": Expression("调皮", "mao_pro", "xiaoni", "witty_roast", "happy", "调皮模式开启，今天的笑点归我管。", ("坏", "调皮捣蛋", "俏皮", "搞怪", "淘气", "搞笑")),
    "serious": Expression("严肃", "natori", "yunjian", "calm_veteran", "calm", "严肃模式，接下来我会简明扼要。", ("怒", "生气", "认真", "严谨")),
    "sweet": Expression("乖巧", "senko", "xiaoxiao", "gentle_healing", "happy", "好，我乖乖听你说。", ("乖", "乖乖", "可爱")),
    "cool": Expression("冷酷", "mark", "yunxi", "calm_veteran", "calm", "收到。冷酷模式，直说重点。", ("酷", "酷酷", "高冷", "冷静")),
    "shy": Expression("害羞", "hiyori", "xiaoxiao", "gentle_healing", "care", "嗯，突然有点不好意思了。", ("羞", "羞涩", "腼腆")),
    "sad": Expression("忧伤", "haru", "xiaoyi", "gentle_healing", "care", "我在，想说什么都可以。", ("哀", "悲伤", "伤心", "难过")),
}

_LABELS = {word: key for key, state in STATES.items() for word in (state.label, *state.aliases)}
_LABELS.update({"自动": "auto", "正常": "auto", "默认": "auto", "自然": "auto"})


def expression_command(text: str, name: str, choosing: bool = False) -> str | None:
    cmd = re.sub(r"[\s，。！？、,.!?：:]", "", text)
    for prefix in (name + name, name, "傻妞"):
        if prefix and cmd.startswith(prefix):
            cmd = cmd[len(prefix):]
            break
    if cmd in {"表情状态", "表情状态选择", "选择表情状态", "切换表情状态", "有哪些表情状态"}:
        return "choose"
    if choosing:
        answer = re.sub(r"^(?:我选|选择|就选|我要)", "", cmd).removesuffix("吧")
        if answer in _LABELS:
            return _LABELS[answer]
    if cmd in {"恢复自动表情", "恢复自动", "恢复默认表情", "退出表情模式", "恢复原来的样子"}:
        return "auto"
    if cmd.startswith("表情状态选择"):
        return _LABELS.get(cmd.removeprefix("表情状态选择"))
    cmd = re.sub(r"^(?:请|帮我)?(?:把)?(?:切换到|切换成|切换|换成|换到|开启|进入|变成|设置为|调成)?", "", cmd)
    cmd = re.sub(r"(?:吧|一下)$", "", cmd)
    for tag in ("表情状态", "表情模式", "表情", "状态", "模式"):
        if cmd.startswith(tag):
            value = re.sub(r"^(?:切换到|切换成|换成|设置为|选择|调成|变成|改为)", "", cmd[len(tag):])
            return _LABELS.get(value.removesuffix("模式"))
        if cmd.endswith(tag):
            return _LABELS.get(cmd[:-len(tag)].removesuffix("的"))
    return None


def custom_command(text: str, name: str, avatars: dict, personalities: dict) -> dict[str, str]:
    """Accept only complete, unambiguous appearance/voice/personality commands."""
    cmd = re.sub(r"[\s，。！？、,.!?：:]", "", text)
    if name and cmd.startswith(name):
        cmd = cmd[len(name):]
    cmd = re.sub(r"^(?:请|帮我)", "", cmd)
    fields = {
        "avatar": ("形象|角色", {meta["name"].split("(")[0]: key for key, meta in avatars.items()}),
        "voice": ("声音|声线|音色", {"晓伊": "xiaoyi", "晓晓": "xiaoxiao", "晓妮": "xiaoni",
                                  "云希": "yunxi", "云健": "yunjian", "男声": "yunxi", "女声": "xiaoyi"}),
        "personality": ("性格|风格", {**{meta["label"]: key for key, meta in personalities.items()},
                                "温柔": "gentle_healing", "活泼": "lively_cute",
                                "搞笑": "witty_roast", "沉稳": "calm_veteran"}),
    }
    action = r"(?:切换到|切换成|切换|换成|换为|改成|设置为|调成|换|用|选|为)"
    selected = {}
    while cmd:
        for field, (labels, options) in fields.items():
            if field in selected:
                continue
            values = "|".join(re.escape(word) for word in sorted(options, key=len, reverse=True))
            match = re.match(
                rf"(?:把)?(?:(?:{labels}){action}?|{action}(?:{labels})?(?:为)?)({values})", cmd
            )
            if match:
                selected[field] = options[match[1]]
                cmd = cmd[match.end():]
                break
        else:
            return {}
    return selected
