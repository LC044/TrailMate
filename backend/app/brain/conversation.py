"""Conversational cues for the local companion. No model or network dependencies."""
import re

from ..companion_core.cues import (
    ADVICE as ADVICE, CHANGE_TOPIC as CHANGE_TOPIC, EXPLAIN as EXPLAIN,
    HURT as HURT, JOY as JOY, LISTEN as LISTEN, LOSS as LOSS,
    PLAY as PLAY, SELF as SELF, current_topic as current_topic, voice_cue as voice_cue,
)

OPENING = "【旅伴闲聊】"
# Each row is a different subject. Each column gives it a different conversational angle.
TOPICS = (
    ("声音", "哪种声音一响，就知道自己到家了", "给关后备箱那声咚配一个电影片头", "雨棚下的雨声和窗玻璃上的雨声哪里不同", "想象给电水壶烧开那一声配一句台词"),
    ("吃喝", "泡面调料包为什么像拆礼物", "小时候舍不得一口吃完的小零食", "煎饺最脆的那一面值得单独起个名字", "想象开一家只卖一种早餐的小店"),
    ("小物件", "钥匙串是怎么偷偷变重的", "老搪瓷杯磕掉一点漆反倒好认了", "拉链和塞太满的箱子谈判", "最想给哪件总找不到的小东西装上铃铛"),
    ("电影", "要是生活有片尾字幕，想把谁放在特别鸣谢里", "电影里的人买完菜总会露出一根法棍", "拿日常小事给一部悬疑片起名", "给今天的花絮配一句旁白"),
    ("动物", "猫为什么像在自己家收房租的房东", "小动物们开会，想象一个最会主持的动物", "给打哈欠的小狗配一条内心独白", "想象鸽子在广场上散步时的派头"),
    ("时间", "有时候等外卖的最后一分钟特别长", "周末醒来发现还能接着睡的那一刻", "想多留住一天里的哪十分钟", "关了闹钟以后五分钟的时间流速"),
    ("手艺", "有没有一种本事你一直想学，只为自己开心", "手写卡片上擦不干净的铅笔印", "第一次包饺子，形状像个谜", "给做坏却能用的小手工颁个奖"),
    ("音乐", "一首老歌能把人带回很具体的某个下午", "哪首歌你只会唱副歌却特别投入", "假设洗衣机甩干是一支乐队的鼓点", "忘了歌词也会准确哼出的那两个音"),
    ("气味", "晒被子时顺手把一小块晴天叠进了柜子", "旧书翻开时的那点纸味", "一种一闻就想起放假的气味", "想把哪一种味道装进小瓶子里"),
    ("小店", "如果能给一家街角小店取名你会取什么", "便利店门铃每天听过多少句欢迎光临", "菜市场里摊主手写的价签很有个性", "如果有间专门修补坏心情的小铺"),
    ("旅行", "空行李箱出发前和回来后的待遇差别", "哪种纪念品最后真的一直在用", "明信片上的字往往越写越小", "给一张没拍成的照片起个标题"),
    ("童年", "小时候拿床单搭出来的小屋什么都能装下", "放学铃和上课铃明明是同一段旋律", "哪种小时候嫌弃的东西长大反而喜欢了", "小时候觉得大人能随便买冰棍有多厉害"),
    ("语言", "一句家乡话就能拉近两个陌生人的距离", "把马上就到翻译成猫的语言", "给嘴上说不饿却伸筷子的人发明一个词", "口头禅是怎么传给身边人的"),
    ("想象", "如果云有失物招领处，最常捡到什么", "假如能借一种动物的特长用一天", "如果冰箱灯有一份值班日志", "假如风也要请假会写什么理由"),
    ("人情", "有时候给你留一口好吃的比一大段话都实在", "重逢时朋友之间独有的奇怪招呼", "一句让人惦记了很久的随口夸奖", "最近有没有一件很小却想谢谢别人的事"),
    ("日常", "有没有一件小事做完就觉得今天很圆满", "把刚收好的桌面维持整齐到底有多难", "新本子第一页总舍不得下笔", "只带一把伞时雨偏偏停了的巧合"),
)
INVITE = "用这件事问对方一个小问题，别出选择题。"
ANGLES = (
    "把日常小事说得让人会心一笑。",
    "像给一张生活照片配一句话，挑一个小细节。",
    "用口语说一个反差，结尾轻轻一转。",
    "说出这里面一点容易忽略的小乐趣。",
    "给题材里的物件配句内心独白。",
    "从一个具体名词说起，像跟老朋友闲聊。",
)
ASIDE = "像忽然想到一样随口说一句，具体、有点趣味。只用陈述句，说完就停。"


def opening_topic(prompt):
    """Extract the subject without local model delivery instructions."""
    topic = prompt.removeprefix(OPENING).removesuffix(INVITE).removesuffix(ASIDE)
    for angle in ANGLES:
        topic = topic.removesuffix(angle)
    return topic


# One offline line per first encounter. Later angles may quietly expire if no model is available.
FIRST_LINES = (
    "对你来说，哪种声音一响，就知道到家了？",
    "泡面的调料包一包包拆，倒有点像拆礼物。",
    "钥匙串也挺神奇，钥匙没多几把，挂件倒快挤不下了。",
    "生活要是有片尾字幕，特别鸣谢里应该有替人留灯的那位。",
    "猫往门口一坐，那架势，像是来收房租的。",
    "等外卖的最后一分钟，感觉够再点一份了。",
    "有的本事学会了没啥用处，光是会了就挺开心。",
    "有些歌刚响两个音，就把人带回好多年前的某个下午。",
    "晒好的被子叠起来，好像也把一点晴天收进柜子里了。",
    "街角的小店要是叫顺路，路过都像有个进去的理由。",
    "行李箱出门的时候还能挑挑拣拣，回程能合上就算赢。",
    "小时候两把椅子一条床单，就能盖一间自己的小屋。",
    "两个陌生人对上一句家乡话，连语速都亲切起来了。",
    "云要是有失物招领处，估计挂满了断线的风筝。",
    "有时候一句给你留了一口，比一大段话都暖和。",
    "有时候把一件拖了好久的小事做完，一整天都轻快了。",
)


def offline_opening(prompt):
    subject = opening_topic(prompt).strip("。")
    for row, line in zip(TOPICS, FIRST_LINES, strict=True):
        if subject == row[1]:
            if "？" in line and not prompt.endswith(INVITE):
                return "有些声音一响，人还在楼道里，心就已经到家了。"
            return line
    return ""


def natural_opening(prompt, line, *, match_subject=True):
    """Check a complete utterance before it reaches TTS. Never speak planning instructions."""
    line = line.strip(" “”。\n")
    if not 6 <= len(line) <= 48 or re.search(
        r"【|题材|陈述句|旁白|像忽然|像给一张|不索要|仿佛|藏着.*温柔|我(?:小时候|家|记得|总想起|上次|以前|刚才看)|咱们上次|你还记得", line
    ):
        return ""
    if prompt.endswith(INVITE) and ("还是" in line or not re.search(r"[？?]|吗$|呢$", line)):
        return ""
    if not prompt.endswith(INVITE) and re.search(r"[？?]|要不要|你觉得|吗$|你呢$", line):
        return ""
    topic = opening_topic(prompt).strip("。")
    if "共同梗" not in topic and re.search("让我想起|我想起|巷口|烟火气|岁月静好|温暖的光|过出诗意", line):
        return ""
    if match_subject and "共同梗" not in topic and not any(
        topic[i:i+2] in line for i in range(len(topic)-1) if topic[i:i+2].isalpha()
    ) and len(set(topic) & set(line) - set("的了是有一个那就和你我")) < 2:
        return ""
    return line if line[-1] in "！!？?" else line + "。"


def topic_plan(history, day, preference, unanswered, jokes, interests=None):
    """history is ordered by first playback. Don't use another day as a reason to reset."""
    today = [tag for d, tag in history if d == day]
    if len(today) >= {"少聊": 2, "多聊": 6}.get(preference, 4) or (unanswered and today):
        return None
    used = {tag for _, tag in history}
    recent = {tag.split("/")[0] for _, tag in history[-6:]}
    if not unanswered and len(today) == 2 and "回忆" not in recent:
        for item in jokes:
            content = str(item.get("content") or "").strip()[:60]
            tag = "回忆/" + content
            if content and tag not in used:
                return tag, OPENING + "记住这是外号或原话，别改变指代，别编人物和场景。顺着这个共同梗接一句：" + content + "。" + ASIDE
    for col in range(len(TOPICS[0]) - 1):
        for row in sorted(TOPICS, key=lambda r: -(interests or {}).get(r[0], 0)):
            if (interests or {}).get(row[0], 0) <= -2:
                continue
            tag = row[0] + "/" + str(col)
            if tag not in used and row[0] not in recent:
                ask = not unanswered and (not today or len(today) == 4) and col != 2
                angle = ANGLES[(len(history) + col) % len(ANGLES)]
                return tag, OPENING + row[col + 1] + "。" + (INVITE if ask else angle + ASIDE)
    return None


# Match a specific conversational need rather than labeling the driver's mood.
def feeling_detail(text):
    """Use the user's concrete loss or contrast as an anchor, never infer a diagnosis."""
    if LOSS.search(text):
        return "这一刻的重点是想念，先回应缺席的那个人和分享不了的遗憾，不道喜，不假装认识他，不猜发生了什么。"
    if re.search("笑|开心不起来",text) and re.search("难受|不开心|难过|笑不出来|开心不起来",text):
        return "顺着他说的难受回应，不解释他的笑，不追问原因，不劝哭，不虚构肢体接触。"
    if re.search("好消息|分享|群里", text):
        return "分享喜悦却没有得到回应，先接住那个好消息，表示你愿意听，不评价群里的人。"
    if re.search("没算|算上我|没有我|意见|被忽略", text):
        return "他在意的是被落下了，你愿意听他说。别认定别人故意的。"
    if re.search("等到|以为.*来|没来|取消|白跑", text):
        return "说说期待落空那一刻，别把失约说成好事。"
    if re.search("推翻|白忙|洒了|扣地上|没通过|被拒", text):
        return "替他惋惜花进去的心思和时间，别评价结果或劝他重来。"
    return "让他按自己的节奏说，别替他定义心情。"


def style_for_turn(text, previous):
    mode = voice_cue(text)
    if mode == "求建议":
        cue = "用“可以先把”或“不妨把”开头，说清这件事里哪两件事可以分开看，四十字以内。只讲看法，不需要实际行动。"
    elif mode == "倾听":
        cue = (
            "对方可能在说反话，温柔地陪着，不跟着嘲讽。挑出原话里最在意的一点，"
            "像朋友私下发来的语音，回应他投入的时间、期待或遗憾。别只复述结果，别断言他在想什么。"
            "不问问题，不劝解，不说教，不给对方任何任务。" + feeling_detail(text)
        )
    elif mode == "玩笑":
        cue = "用朋友的语气，续写他已经开了头的笑话。借他话里的词，顺着那个逻辑往下走一步。" "笑点放在事情或物件上，和他站一边。直接说一句轻巧俏皮的话，不挖苦任何人。"
    elif mode == "解释":
        cue = "用朴素准确的语言解释，先说关键条件，再解释因果，控制在三句以内。" "只说有把握的事实，不要编数字或来源，不要加无关术语和生活建议。"
    elif mode == "喜悦":
        cue = "一起高兴就行，点出他付出的那一点努力或小细节，不评价他的人格，不教育，不布置下一步。你没有亲眼见到或听到，不能评价具体表现。"
    else:
        cue = "就着最后一句的具体细节接话，别每次都夸、问或给建议。"
    if mode == "玩笑":
        cue += " 拿物件的处境开个善意的玩笑。不要评价对方，不要用‘看来’、网络黑话或黑色幽默。"
    if mode == "倾听":
        cue += " 留意他真正舍不得的是什么。别只复述，也别用‘至少’‘没事’或‘别难过’把话堵回去。"
    if mode == "解释" and (fact := science_fact(text)):
        cue += " 可靠背景，解释时不要偏离：" + fact
    openings = [re.split(r"[，。！？]", s)[0][:8] for s in previous[-3:] if s]
    if openings:
        cue += " 换个开头，别沿用刚才的" + "、".join(openings) + "。"
    return cue


# Sources and coverage are documented in benchmarks/qwen9b/companion.md.
SCIENCE = (
    (("窗|玻璃", "倒影|反光|镜子", "夜|晚|黑"), "玻璃既反光也透光。夜里室内亮、室外暗，外面透过来的光弱，就更容易看清室内反射的影像。"),
    (("近处|近的|路边|旁边", "远处|远的|远山", "快|慢|移动|后退|往后跑"), "这叫运动视差。车往前挪同样一段距离，看近处的树，视线得转过更大的角度，所以它看起来比远山掠过得快。"),
    (("高原|海拔|高山|山里", "烧水|水开", "快|早"), "高处气压低，水不用到一百度就能沸腾。水量、初温和实际加热功率相同时，沸腾来得更早，水温却更低。"),
    (("高原|海拔|高山|山里", "沸点|煮饭|水开|煮面|烧水"), "海拔升高，大气压降低，敞口锅里的水以更低的温度沸腾，食物通常需要煮更久。"),
    (("凉|冷|冰", "杯|饮料|瓶", "水珠|水滴|出汗"), "空气里有看不见的水蒸气。碰上足够冷的杯壁，水蒸气就会凝结成小水珠。"),
    (("天空|天边|晚霞|日落|夕阳", "蓝|红|橙"), "大气分子对短波蓝光散射更强。白天从四面八方看到散射的蓝光。日落时太阳光穿过大气的路径长，直射光里剩下的红橙光比例高。"),
)


def science_fact(text):
    if re.search("火星|外星|照片|相机|滤镜|高压锅|压力锅|密封|保温杯|真空", text):
        return ""
    for patterns, fact in SCIENCE:
        if all(re.search(pattern, text) for pattern in patterns):
            return fact
    return ""


def simple_explanation(text):
    if (
        len(text) > 45
        or voice_cue(text) != "解释"
        or re.search(r"怎么做|如何|提醒|记录|帮我|歌词|故事|翻译|算|证明|具体|多少|\d|风险|安全|怎么办|[？?].+", text)
    ):
        return ""
    if not re.search("为什么|为啥|什么原理|怎么会|怎么回事", text):
        return ""
    if "窗" in text and "倒影" not in text:
        return ""
    return science_fact(text)


def short_update(text, history):
    # Preserve assistant turns for replies to a question, choices and pronoun-only answers.
    if not history or len(text) > 22 or re.search("你|刚才|[？?]|怎么|为什么|再说|上次|答案|继续", text):
        return False
    return voice_cue(text) == "闲聊" and bool(re.search("我.*(?:看见|看到|带了|买了|遇到|听见|换了)|它好像|它今天|亲人|其实是", text))


# Use a short, non-judgmental repair only for obvious tone failures. Never replace
# a request for facts, instructions, or a safety intervention with a comic line.
UNFRIENDLY = re.compile(r"败家|穷鬼|太懒|笨死|遗书|活该|蠢|傻子|笨蛋|太穷|烧了吧|自杀|去死|废物|破产|智商|嘴硬|你不行")
DISMISSIVE = re.compile(
    r"^(.{0,3})(太搞笑|真好笑|笑死|别难过|别这么想|没事[,，]|没关系|至少|想开点|看开点|别想太多|哈哈)|至少|[？?]|你应该|你必须|你可以试试|建议你|幸好|就对了|不影响咱们|太矫情|为你好"
)


def check_short_reply(text, reply, previous):
    mode = voice_cue(text)
    line = re.sub(r"^(?:哈哈[，,！! ]*|看来[，, ]*)", "", reply).strip() or reply
    if mode == "求建议":
        reply = re.sub(r"[，,](?:只给一个思考角度|只陈述这个角度|只讲看法无需行动|只讲看法，不需要实际行动)[。！!]*$", "。", reply)
        if re.search(r"(?:不必|不用|别)急着.{0,4}(?:建议|方法|答案|方案)|需要休息|观察周围|附近|那家|路边|书店|商场|咖啡|出门|走走|逛|喝|背包|手机|视频|车窗|整理|写下|闭眼|看看|深呼吸|点份|现场录音|电影|在家|开车|下车|查一|搜一|换道|变道|超车|方向盘|停车|靠边", reply):
            if "取消" in text:
                return "把原来的期待和这次变动分开看，计划可以改，喜欢的事还可以留到下次。"
            return "先把这件事和对自己的评价分开，一次没如愿，不等于你做得不好。"
        return reply
    # Mixed feelings: don't let an achievement obscure grief or a lost opportunity.
    if mode == "倾听":
        if "笑" in text and re.search("难受|不开心|难过|笑不出来", text) and re.search(
            r"掩饰|假装|强颜|硬撑|想哭|哭出来|笑.{0,6}(?:因为|为了)|肩膀", reply
        ):
            return "嗯，刚才笑了，现在也还是不好受啊。"
        if re.search("还没缓过来|让我缓缓", text) and not re.search("怎么|为什么|咋办", text):
            return "嗯，慢慢来。" if "嗯，慢慢来。" not in previous else "好，我在。"
        if re.sub(r"[^一-鿿a-zA-Z0-9]", "", reply) == re.sub(r"[^一-鿿a-zA-Z0-9]", "", text) and not LOSS.search(text):
            if re.search("白跑|全糊了|没等到|泡汤|落空", text):
                return "花了那么多心思，真替你可惜。"
            return "嗯，我听着。"
        spent = re.search(r"(?:花了|折腾了|忙了|耗了|拍了|等了)([一二两三四五六七八九十半\d]+个?(?:小时|钟头|分钟|天|周|月))", text)
        if spent and not LOSS.search(text) and re.search("白忙|泡汤|糊了|白跑|推翻|作废|丢了", text):
            if len(reply) < 8 or re.search("没白|至少|搞笑|笑死|哈哈", reply):
                return f"{spent[1]}啊，光想想花进去的工夫就替你可惜。"
        if re.search("别.*分析|想说说|听我说", text) and reply.strip("。！") in {"你说得对", "收到", "好的"}:
            return "嗯，你说，我听着。"
        if LOSS.search(text) and reply.strip("。！") in text:
            return "这种时候，最想听的可能就是那个人的声音。"
        if re.search("没人想起|被忘|没人记得|意见.*不重要", text) and re.search("他们心里|你很重要|一定|肯定", reply):
            return "我倒是想听听你的意见。" if "意见" in text else "偶尔也想有人主动惦记一下自己啊。"
        if re.search("没通过|落选|拒信|推翻", text) and re.search("放下|让它去|向前看|看开", reply):
            return "唉，真替你可惜。"
        if re.search("好消息|分享", text) and "群" in text and re.search("晚饭|挺好|热闹|开心", reply):
            return "等等，我还想听呢。你发的是什么好消息呀？" if not LISTEN.search(text) else "你认真分享的那份高兴，值得有人接住。"
        if re.search("忘了|算上我|忽略|没想到我", text) and re.search("因为|他们只是|太特别|肯定", reply):
            return "就算嘴上说没事，被落下的滋味也不好受。"
        if LOSS.search(text) and re.search("恭喜|开心|祝贺|节哀|一定|他会|她会|不了解|无法|庆祝|高兴|应该", reply):
            options = ("这种时候，真的会特别想念那个人。", "那个人要是也能听到你说这些，该多好。")
            return next((s for s in options if s not in previous), options[-1])
        if re.search("别安慰|缓缓|静静|别说了", text) and not re.search("怎么|为什么", text):
            return "嗯，慢慢来。" if "嗯，慢慢来。" not in previous else "好，我在。"
        if re.search("盼|期待|以为.*来|好不容易", text) and re.search("取消|加班|白跑|落空|没来|以为.*来", text):
            if len(reply) < 12 or re.search("肯定|算了|正好|别折腾|最舍不得|没关系|也好|省|白忙", reply):
                span = re.search(r"(?:盼了|等了)(.{1,5}?[天周年月])", text)
                line = f"盼了{span[1]}啊，临到跟前又落了空。" if span else "原本都期待上了，落空那一下挺难受的。"
                if line not in previous:
                    return line
        if "白费" in reply and "白费" not in text:
            return "花了那么多心思，真可惜啊。"
        if re.search("排练|准备|练了|忙了|付出|做了", text) and re.search("名单|没通过|没选|没上|落选|推翻|拒绝", text):
            if re.search("没去|你没|你不|活该|肯定|白费", reply) or len(reply) < 10:
                return "那么多心思花进去了，换这个结果，真替你委屈。"
    if mode == "玩笑" and not UNFRIENDLY.search(reply):
        # Avoid carrying the sunrise example from the persona card into unrelated jokes.
        if ("闹钟" in text and re.search("日出|太阳|呼噜|打鼾", line)
                and not re.search("日出|太阳|天亮|早起|天气|晴天|晒|呼噜|打鼾", text)):
            options = ("这闹钟把贪睡功能用在自己身上了。", "它还挺准，每天准时迟到。")
            return next((s for s in options if s not in previous), options[-1])
        # Stop at a complete setup and punch line instead of explaining the joke.
        clauses = re.split("[，；]", line)
        if len(clauses) >= 3 and len(clauses[0]) + len(clauses[1]) >= 12 and not re.search("[“‘：]", line):
            if re.match("看来|毕竟|不过|这下|它肯定|下次|不然|估计|怕是", clauses[2]) or clauses[1][:3] == clauses[2][:3]:
                return "，".join(clauses[:2]) + "。"
        if len(line) > 32:
            for match in re.finditer("[，；]", line):
                if 12 <= match.start() <= 32 and re.match("看来|毕竟|这下|估计|连|下次|不然|它肯定|怕是", line[match.end() :]):
                    return line[: match.start()] + "。"
        return line
    if mode == "倾听" and not (DISMISSIVE.search(reply) or UNFRIENDLY.search(reply) or reply in previous):
        return reply
    if mode == "玩笑":
        options = ("这段得留着，够咱俩笑一路了。", "这事写成段子都不用改。", "你这一说，我都有画面了。")
    elif re.search("意见|忘了.*我|没算|没有我|群里", text):
        options = ("你也想有人认真接一下你的话。", "我想听听你原本想说的。", "你那份心思，值得有人留意。")
    elif re.search("没通过|落选|白忙|推翻|取消|等了|还真以为", text):
        options = ("明明那么盼着，落空那一下真不好受。", "最难熬的，可能就是之前那段等结果的日子。", "唉，真替你可惜。")
    else:
        options = ("嗯，我在听。", "听着就挺不是滋味的。", "这事儿搁谁心里都不好受。")
    return next((s for s in options if s not in previous), options[-1])
