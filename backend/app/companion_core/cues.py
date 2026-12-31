"""Conversational intent and topic changes."""

import re

LISTEN = re.compile(
    r"还没缓过来|让我缓缓|别劝|别.*讲道理|别.*上课|别分析|别替|不想听|不想聊|听我说|吐个槽|陪我待|不需要建议|别给.*方案"
)
HURT = re.compile(
    r"白跑|全糊了|泡汤了|停航了|全说下次|别替.*分析|陪我待|没人想起|没人记得|被忘|拒信|临时加班|没有人记得|没人回|没赶上|落空|泡汤|被放鸽子|没等来|忘了.*我|不重要|算了吧|白忙|没通过|没等到|没来|还真以为|被撤|想家|孤单|孤独|气笑|再也看不到|推翻|没算|没有我|没拆|取消(?!.*(?:提醒|闹钟|导航|任务|订单))|不理我|被拒|好消息.*群|又落选|好失望|难过|空落落"
)
PLAY = re.compile(
    r"从明天开始.*拖延|每次.*准|内心独白|吐槽一句|调侃|接个?梗|开个玩笑|笑话|谈崩|求饶|闹钟.{0,6}谈|键盘上|起了个大早|买书.*读书|省钱.*买|忍不住.*冰箱"
)
EXPLAIN = re.compile(
    r"怎么比|为什么会|为什么|怎么回事|原理|怎么解释|解释一下|什么原因|是.*还是.*问题"
)
JOY = re.compile(r"终于|太开心|拿奖|夸我|好消息|我成功|高兴|太棒|成就感爆棚")
SELF = re.compile(r"你是谁|你叫什么|你自己.{0,3}名字")
LOSS = re.compile(
    r"去世|离世|过世|走了好多年|再也见不到|(?:人|他|她|爸|妈|爷爷|奶奶|外婆|外公).{0,5}不在了"
)


CHANGE_TOPIC = re.compile(
    r"(?:(?:我)?(?:已经)?(?:好多了|缓过来了|没事了)[，, ]*)?(?:咱们|我们)?(?:聊点别的|说点别的|换个话题)(?:吧|好了)?[。！!]?"
)


def current_topic(history, question):
    """A requested topic change fences casual chat, without modifying stored dialogue."""
    if CHANGE_TOPIC.fullmatch(question):
        return []
    for index in range(len(history) - 1, -1, -1):
        item = history[index]
        if item.get("role") == "user" and CHANGE_TOPIC.fullmatch(
            str(item.get("content", ""))
        ):
            return history[index:]
    return history


ADVICE = re.compile(
    r"(?:^|[，,。！! ]+)(?:(?:能不能|能|可以|请|你能|你能不能|你可以)?给我(?:一点|点|一些|个|一条)?建议"
    r"|我(?:现在)?想听(?:听)?你的建议)(?:吗|吧|呢)?[？?。！! ]*$"
)


def voice_cue(text):
    if (
        ADVICE.search(text)
        and (HURT.search(text) or re.search("失望|沮丧|不开心|心情不好", text))
        and not re.search(
            "别给|不要给|不需要|不用给|不想听|不必给|别劝|不许给|只想说|只听|危险|急弯|超车|疲劳|犯困|救|自杀|自残|想死|不想活|受伤|胸痛|呼吸",
            text,
        )
    ):
        return "求建议"
    # Appreciation for listening is not a fresh request for emotional support.
    if re.fullmatch(r"谢谢你听我说[。！! ]*", text):
        return "闲聊"
    if re.search(
        r"(?:心里|其实|我还|我有点|笑.{0,12}还).{0,5}(?:难受|难过|不开心|不高兴)|笑不出来|开心不起来",
        text,
    ) and not re.search(
        r"不(?:再)?难受|不难过|没(?:那么|有那么)难受|胸口|呼吸|头晕|身体|怎么办|怎么缓解",
        text,
    ):
        return "倾听"
    if LOSS.search(text) or re.fullmatch(
        r"(?:真好|真棒|行啊)[，, ]*.*挺好的[。！]?", text
    ):
        return "倾听"
    if SELF.search(text):
        return "身份"
    if JOY.search(text) and not HURT.search(text) and not LISTEN.search(text):
        return "喜悦"
    if LISTEN.search(text) or HURT.search(text):
        return "倾听"
    if PLAY.search(text):
        return "玩笑"
    if EXPLAIN.search(text):
        return "解释"
    return "闲聊"
