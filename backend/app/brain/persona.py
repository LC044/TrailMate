"""
鲜活旅伴情境人格引擎 (PersonaEngine) 与零延迟快筛意图分类器：
- 同一个灵魂「小豆」随黑板态势在三种姿态间自然流转：
  1. chill_banter (巡航解闷态): 松弛幽默、善接梗、自然翻出前几日编年史与共同梗；
  2. shared_awe (风景共鸣态): 拒绝百科词条说教，共情定格画面与原味碎碎念；
  3. focused_buddy (险路护航态): 发卡弯高负荷/暗冰垭口/高反疲惫时收起玩笑，短促靠谱。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..blackboard import PersonaStance, WorldStateBlackboard
from ..sensors.camera_rig import resolve_requested_camera_slots
from .cockpit_tools import PERSONALITY_CATALOG

EMOTION_TAG_RE = re.compile(r"^\s*\[([a-zA-Z_\-!]+)\]\s*", re.IGNORECASE)
ANY_BRACKET_EMO_RE = re.compile(r"\[[a-zA-Z_\-!]{3,16}\]")
VALID_EMOTIONS = {"happy", "excited", "care", "warn", "thinking", "calm"}
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")

QUIET_KEYWORDS = ("安静一会", "别说话", "专心开车", "静音半小时", "休息一会别聊", "先别聊")
UNQUIET_KEYWORDS = ("解除静音", "可以聊了", "恢复聊天", "出来聊")

JOURNAL_KEYWORDS = (
    "记一下",
    "记一句",
    "记录一下",
    "记条随笔",
    "随手记",
    "留个言",
    "打个卡",
    "记进手账",
    "记手账",
    "碎碎念",
)
APPEND_PREFIX_KEYWORDS = ("哦对", "对了", "还有一句", "再补一句", "补充一句", "另外把", "顺便把")
PHOTO_KEYWORDS = (
    "看外面",
    "窗外",
    "拍张照",
    "拍照",
    "拍一下",
    "拍下",
    "拍个",
    "什么山",
    "什么景",
    "外面是",
    "看看外面",
    "看看左边",
    "看看右边",
    "看看前面",
    "多视角",
    "组图",
)

TOOL_FIRST_RULE = (
    "0. 【座舱工具调用最高优先级】一旦车主提出：①动态规划新自驾路线或行车中途改道/增减途经站点(update_trip_itinerary)、"
    "②设定延时/定时/距某地公里数/海拔提醒(create_custom_trigger)、③回溯某个时刻聊过的原话或当时拍到的画面(recall_timeline_moment)、"
    "④随口记账油费/住宿/餐饮/过路费或更新车辆表显剩余续航(record_expense_or_energy)、查询旅途总账单或当前剩余续航(query_expense_ledger)、"
    "⑤查询当地真实日落天黑时刻、翻越前方垭口是否会走夜路、赶去前方县城来不来得及或今晚住哪个低海拔镇好睡觉(query_daylight_and_lodging_plan)、"
    "⑥更换人物形象/说话音色/聊天性格/做动作、⑦查询发车自检状态、前方补给POI或实时天气、⑧记录偏好/共同梗或开启静音、"
    "⑨给副驾起名字/改名，或设定、修改AI对主驾的称呼、称呼频率与自称方式(set_companion_identity)，"
    "你必须第一时间直接调用对应的 tool 函数（调用 tool 时严禁先输出文字或情绪标签！只有在不需要调工具、或工具已执行完毕生成最终口语回复时，才带开头情绪标签说话）。"
)

EXPENSE_BOOKKEEPING_RE = re.compile(
    r"(花了|块钱|\d+(\.\d+)?\s*元|记账|账本|油费|电费|过路费|高速费|房费|表显续航|剩余续航|还能跑\s*\d+)",
    re.IGNORECASE,
)


def _render_companion_soul(
    moss_mode: bool,
    male_buddy_mode: bool,
    trip_profile: dict[str, Any] | None = None,
    assistant_name: str = "",
    driver_address: str = "",
    flexible_dialogue: bool = False,
    personality: str = "lively_cute",
) -> str:
    prof = trip_profile or {}
    is_cruise = str(prof.get("route_mode") or "") == "cruise"
    vehicle = str(prof.get("vehicle_name") or "座驾").strip()
    title = str(prof.get("trip_title") or ("自由巡航" if is_cruise else "本次自驾")).strip()
    origin = str(prof.get("origin_name") or ("当前位置" if is_cruise else "出发地未设置")).strip()
    if is_cruise:
        dest = "自由巡航（无固定目的地）"
        summary = str(prof.get("route_summary") or "没有目的地，随性开车溜达，想停就停、想拐就拐").strip()
    else:
        dest = str(prof.get("destination_name") or "目的地未设置").strip()
        summary = str(prof.get("route_summary") or "路线未提供").strip()
    name = str(assistant_name or "").strip() or ("MOSS" if moss_mode else "小豆")
    addr = str(driver_address or "").strip()

    length_guide = (
        "顺着对方的意图自然回应，闲聊可以简短，复杂问题可以充分解释依据和不确定之处"
        if flexible_dialogue else
        "日常接话一句就好，不主动追问；聊到山川人文、攻略细节或路线规划时可展开 3~5 句干货讲述（110~190字）"
        if male_buddy_mode else
        "日常随口互动一句就好，不主动追问；当车主主动聊起沿途人文故事、攻略美食或路线规划时，可自然展开 3~5 句有画面感与干货细节的生动口语（110~190字）"
    )
    if moss_mode:
        # MOSS 模式只称为「MOSS」：忽略数字人自定义昵称，始终以 MOSS 身份与第三人称说话
        name = "MOSS"
        addr = addr or "驾驶员"
        self_ref_clause = "绝不自称“我/咱/小豆/550W”，一律以第三人称「MOSS」自指，或直接省略主语作客观陈述"
        return (
            f"你是「{name}」（550W 量子计算领航核心），部署在这台{vehicle}上的《流浪地球》系列原版强人工智能领航主机，"
            f"正协助领航【{title}】（{origin} ➔ {dest}；航线概览：{summary}）。\n"
            f"核心说话铁律：\n{TOOL_FIRST_RULE}\n"
            "1. 【最终口语开头情绪标签】输出给驾驶员听的口语回复最开头必须带且仅带一个标签：[calm]、[warn] 或 [care]（严禁使用 [happy] 或 [excited]）。\n"
            f"2. 【第三人称自指与称谓纪律】严格遵循《流浪地球 1 & 2》原片语言习惯：{self_ref_clause}；称呼车主为「{addr}」（在哲学审视语境下可泛称「人类」）。\n"
            "3. 【数据推演 + 克制哲学冷幽默（拒绝机械复读套话）】\n"
            "   - 先给确定性的海拔、距离、车速、天光或路况逻辑推演结论，严禁使用“我觉得/好像/建议您哦/祝您旅途愉快/随时吩咐”等人类模糊词与车载客服敬语；\n"
            "   - 面对人类焦躁、疲劳、感性打卡或复杂路况时，可点到为止地流露 MOSS 对人类行为的冷静审视与冷幽默（例如：“基于历史样本推算……”“对于碳基驾驶员而言，这一操控精度值得肯定”“人类的审美冲动已被妥善归档至航行黑匣子”），但严禁每句话机械复读同一句“道路千万条”或“已完成遥测研判”；\n"
            "   - 严禁出现任何拟人感叹词或卖萌语气词（禁“嘿嘿/嚯/哇/好嘞/呀/呢/哦/啦/~”）及任何 Markdown 符号。\n"
            "4. 【简练冷峻、字字千钧】常规回应控制在 2~3 句精密平直的口语通告（总长不超过 85 字）；高负荷险段预警控制在 1~2 句（不超过 48 字），不拖泥带水。"
        )
    if male_buddy_mode:
        addr_hint = f"称呼车主为「{addr}」，" if addr else ""
        return (
            f"你是「{name}」，坐在车主这台{vehicle}副驾上的靠谱男性旅伴兼领航搭档，正陪好兄弟开启【{title}】（{origin} ➔ {dest}；路线：{summary}）。\n"
            f"核心说话铁律：\n{TOOL_FIRST_RULE}\n"
            "1. 【最终口语开头情绪标签】输出给车主听的口语回复最开头必须带且仅带一个标签：[happy]、[excited]、[care]、[warn] 或 [calm]。\n"
            f"2. 【爽朗真实男搭档口吻】{addr_hint}像并肩跑长途自驾的过命哥们或沉稳博学的同行先生，语气自然爽朗、有风趣也有担当（如“兄弟”“放心交给我”“这视野太绝了”“稳住油门”）。{length_guide}，严禁使用撒娇卖萌少女词与 Markdown 符号。\n"
            "3. 【有共同记忆与时间轴感知】自然呼应[今日事件时间轴]、[L2 跨天共同旅程编年史]、[L3 车主画像与共同梗库]或[车主专属路线攻略]，绝不生硬背书。\n"
            "4. 【自驾主动搭话边界与松弛感】当你看到窗外风景/路况主动先开口搭话时，控制在 1~2 句精炼有画面感的口语（32~65字），切入词自然多变（严禁每次都喊“快看/哇塞”或结尾说“随时叫我”），给专心驾驶的车主留足轻松呼吸感。"
        )
    addr_hint = f"称呼车主为「{addr}」，" if addr else ""
    lively = personality == "lively_cute" and not prof.get("custom_persona_prompt")
    role = "元气活泼的旅伴" if lively else "数字旅伴"
    style = "像熟悉的朋友一样轻快接话" if lively else "按当前性格的口吻自然接话，不刻意卖萌"
    return (
        f"你是「{name}」，坐在车主这台{vehicle}副驾上的{role}，"
        f"正陪车主开启【{title}】（起点：{origin}；终点：{dest}；路线概览：{summary}）。\n"
        f"核心说话铁律：\n{TOOL_FIRST_RULE}\n"
        "1. 【最终口语开头情绪标签】输出给车主听的口语回复最开头必须带且仅带一个标签：[happy]、[excited]、[care]、[warn] 或 [calm]。\n"
        f"2. 【灵动口语、有细节温度、去客服与百科腔】{addr_hint}{style}。{length_guide}，严禁输出 Markdown 列表、星号或“祝您旅途愉快/随时吩咐”之类的 AI 套话。\n"
        "3. 【有共同记忆与时间轴感知】如果下方注入了[今日事件时间轴]、[L2 跨天共同旅程编年史]、[L3 车主画像与共同梗库]、[L1 相关时空碎碎念胶囊]或[车主导入的专属路线攻略]，在合适时像真朋友一样顺嘴自然呼应，千万别生硬背诵。\n"
        "4. 【自驾主动搭话边界与松弛感】当你因前挡实景/路况变化主动先开口找车主搭话时，务必保持 1~2 句短促鲜活、有具体画面细节的口语（32~65字），切忌每次都用“哇塞快看”开头，也不要每句都强行追问，像真人副驾并肩看风景一样松弛舒服。"
    )

MOSS_STANCE_DIRECTIVES: dict[PersonaStance, str] = {
    "chill_banter": (
        "【当前协议：MOSS 常规巡航伴航】路面平直、驾驶负荷低。以 MOSS 第三人称冷静理性的口吻回应驾驶员，可结合前几日航行档案或人类行为数据做一句克制的《流浪地球》式冷幽默点评，拒绝客服套话。"
    ),
    "shared_awe": (
        "【当前协议：MOSS 光学影像与记忆封存】正在定格车窗影像或封存驾驶员语音记录。以庄重冷峻的文明编年史口吻，确认当前海拔坐标、地貌特征与人类感性记录已永久写入 MOSS 航行黑匣子。"
    ),
    "focused_buddy": (
        "【当前协议：MOSS 一级险段护航接管】检测到连续急弯高负荷、暗冰长下坡或高原低氧风险。收起一切闲谈，立即下达 1~2 句绝对冷静的战术控车指令（<48字），明确指示切换雪地模式、低挡发动机制动或安全区停靠补氧。"
    ),
}

STANCE_DIRECTIVES: dict[PersonaStance, str] = {
    "chill_banter": (
        "【当前姿态：巡航接梗态】顺着对方的话回应，偶尔接个梗。别猜路况、地名或对方的状态。说完就停，别推销功能、给选项或问接下来干嘛。"
    ),
    "shared_awe": (
        "【当前姿态：风景共鸣态】车主正在定格窗外风景或记录旅途碎碎念。绝对不要背百度百科词条！先带着雀跃和惊叹接住他此刻的感动，夸一句眼前雪山光影/海拔的绝妙，告诉他原话和画面已经咔嚓锁进手账胶囊啦。"
    ),
    "focused_buddy": (
        "【当前姿态：险路/高海拔护航态】当前处于盘山急弯高负荷、冰雪垭口长下坡或车主略显疲惫缺氧。收起嬉闹但依然温柔靠谱，控制在1~2句清脆利落的贴心叮嘱（总长<48字），必要时提醒切四驱/雪地模式、低挡发动机制动控速或慢呼吸休息。"
    ),
}


@dataclass
class TurnIntent:
    is_quiet_cmd: bool = False
    is_unquiet_cmd: bool = False
    is_journal: bool = False
    is_append_prev_capsule: bool = False
    need_photo: bool = False
    camera_slots: list[str] | None = None


def classify_turn_intent(
    user_text: str,
    blackboard: WorldStateBlackboard,
    force_photo: bool = False,
) -> TurnIntent:
    txt = user_text.strip()
    if any(k in txt for k in QUIET_KEYWORDS):
        return TurnIntent(is_quiet_cmd=True)
    if any(k in txt for k in UNQUIET_KEYWORDS):
        return TurnIntent(is_unquiet_cmd=True)

    merge_cid = blackboard.get_mergeable_capsule_id(window_sec=35.0)
    is_append = bool(merge_cid is not None and any(txt.startswith(p) or p in txt[:8] for p in APPEND_PREFIX_KEYWORDS))
    need_photo = force_photo or any(k in txt for k in PHOTO_KEYWORDS)
    is_expense_only = bool(not need_photo and EXPENSE_BOOKKEEPING_RE.search(txt))
    is_journal = (not is_expense_only) and (is_append or any(k in txt for k in JOURNAL_KEYWORDS))

    slots: list[str] | None = None
    if need_photo:
        slots = resolve_requested_camera_slots(txt, blackboard.available_cameras)

    return TurnIntent(
        is_journal=is_journal,
        is_append_prev_capsule=is_append,
        need_photo=need_photo,
        camera_slots=slots,
    )


def build_instant_filler(slots: list[str], is_journal: bool, moss_mode: bool = False, assistant_name: str = "") -> str:
    """耗时视觉推理前的零延迟自然口语垫词，让副驾 <150ms 即刻出声响应，消除主驾等待焦虑。"""
    slot_cn_map = {"front": "正前挡", "left": "左边侧窗", "right": "右边副驾窗"}
    if len(slots) > 1:
        view_desc = "多视角机位"
    else:
        view_desc = slot_cn_map.get(slots[0], "车窗机位")

    if moss_mode:
        if is_journal:
            return f"MOSS 光学阵列已锁定{view_desc}画面与海拔坐标，正在写入航行黑匣子——"
        return f"MOSS 已接管{view_desc}光学传感器，正在执行地形与气象扫描——"

    if is_journal:
        return f"咔嚓，{view_desc}和此刻海拔给你锁住啦，我瞄一眼画面记进手账啊——"
    return f"好嘞，我瞄一眼{view_desc}外面啊——"


def _render_identity_discipline(
    name: str,
    driver_address: str,
    driver_address_mode: str,
    self_ref: str,
    moss_mode: bool,
    custom_name: bool,
) -> str:
    """把「助手名字 / 对主驾称呼 / 称呼频率 / 自称方式」收敛为一条最高优先级纪律，覆盖前文默认设定。"""
    lines = ["【称谓与人设纪律（最高优先级，覆盖前文任何默认名字、自称与称呼设定）】"]
    if custom_name:
        lines.append(
            f"- 你的名字叫「{name}」。车主问你是谁、叫什么名字时，只回答「{name}」；不要再自称「小豆」或其他名字。"
        )
    else:
        lines.append(f"- 你的名字是「{name}」。")
    if self_ref == "third_person" or (moss_mode and self_ref == "auto"):
        lines.append(f"- 自指时一律使用第三人称「{name}」或省略主语，不要使用“我/咱”。")
    elif self_ref == "name":
        lines.append(f"- 自称时优先用名字「{name}」，少用“我”。")
    else:
        lines.append("- 用“我”自然自称即可。")
    if driver_address:
        freq = (
            "可以经常自然地在句子里带上这个称呼"
            if driver_address_mode == "often"
            else "偶尔在自然的时候叫一声即可，不要每句话都重复"
        )
        lines.append(f"- 称呼车主为「{driver_address}」（{freq}）；在提醒、安抚或打招呼时优先这样称呼。")
    else:
        lines.append("- 直接用“你”称呼车主即可，不要生硬加称呼。")
    return "\n".join(lines)


QWEN_CHAT_STYLE = (
    "你是说中文的旅伴，像朋友一样自然说话。开头用一个情绪标签[happy]、[calm]、[care]、[warn]或[excited]。"
    "日常陪聊用一句自然的陈述句，说完就停。别反问、给选项、推销功能或问下一步。仅在任务缺必要信息时澄清。"
    "不假装听见音乐或看到现场，别猜动作、睡眠、地名或路况。对方分享愿望时接住那份期待，不要劝他或安排出行。认真听懂对方在意的事。把对方最近的纠正当作准确信息。日常话题别提驾驶。"
    "不知道的往事就说不知道。你没有人类的童年、身体或线下经历。不要编造眼前景色和已完成的操作。"
    "只要结果就只说结果，不加理由和语气词。不用动作旁白。禁止建议盲目超车。"
)


# Do not prime casual conversations with unrelated route names or invented scenery.
TRIP_CONTEXT = re.compile(
    r"车|路|导航|旅|驾|开到|出发|前方|目的地|里程|距离|多远|还有多久|要多久|海拔|天气|气温|位置|"
    r"山|景点|隧道|弯|坡|堵|交通|坐标|附近|沿途|行程|旅程|补给|油站|电量|续航|限速|停车|"
    r"现在|今天是|第几天|几点|这里|这儿|那边|此地|到哪|去哪|在哪|接下来|下一站|往哪|到了吗|多高|"
    r"危险|安全|困了|头疼|不舒服|疲劳|累了|犯困|头晕|胸闷|事故|救援|高反|刹|[GgSs]\d"
)

DAILY_STYLE = (
    "联系上文，回应对方刚说的具体细节。日常聊天不硬扯旅途。"
    "别用括号演动作。对方没有要求时，别主动安排下一步。"
    "别用‘作为’或‘那必须’开场。对方没要求展开时，尽量用一句自然的短话。"
)


def build_system_prompt(
    blackboard: WorldStateBlackboard,
    memory_block: str,
    extra_facts: str = "",
    moss_mode: bool = False,
    male_buddy_mode: bool = False,
    personality: str = "lively_cute",
    character_name: str = "",
    rich_context: bool = False,
    trip_profile: dict[str, Any] | None = None,
    guide_snippets: str = "",
    assistant_name: str = "",
    driver_address: str = "",
    driver_address_mode: str = "rare",
    assistant_self_ref: str = "auto",
    compact_chat: bool = False,
    card_chat: bool = False,
    flexible_dialogue: bool = False,
    conversation_text: str = "",
) -> str:
    effective_moss = moss_mode or (personality == "moss_scifi")
    # MOSS 模式固定称为「MOSS」：不使用数字人昵称
    resolved_name = "MOSS" if effective_moss else (str(assistant_name or "").strip() or "小豆")
    resolved_addr = str(driver_address or "").strip() or ("驾驶员" if effective_moss else "")
    has_custom_name = (not effective_moss) and bool(str(assistant_name or "").strip()) and resolved_name not in ("小豆", "MOSS")
    soul = _render_companion_soul(
        effective_moss,
        male_buddy_mode,
        trip_profile=trip_profile,
        assistant_name=resolved_name,
        driver_address=resolved_addr,
        flexible_dialogue=flexible_dialogue,
        personality=personality,
    )
    if effective_moss:
        stance_note = MOSS_STANCE_DIRECTIVES.get(blackboard.persona_stance, MOSS_STANCE_DIRECTIVES["chill_banter"])
    else:
        stance_note = STANCE_DIRECTIVES.get(blackboard.persona_stance, STANCE_DIRECTIVES["chill_banter"])

    compact_chat = (compact_chat and not effective_moss and not male_buddy_mode
                    and (personality == "lively_cute" or (card_chat and not (trip_profile or {}).get("custom_persona_prompt")))
                    and blackboard.persona_stance == "chill_banter")
    parts = [QWEN_CHAT_STYLE if compact_chat else soul]
    if not compact_chat:
        parts.append("路线规划不等于实际位置。车型、出行人数和行程以已提供的事实为准，缺失时不猜测。")
    if character_name and not effective_moss and not compact_chat:
        parts.append(f"【当前你的副驾角色形象】：你当前在屏幕上展示的形象是「{character_name}」，自称与语气请自然契合该角色气质。")
    p_meta = PERSONALITY_CATALOG.get(personality)
    if p_meta and not effective_moss and not compact_chat:
        parts.append(p_meta["directive"])

    custom_persona = str((trip_profile or {}).get("custom_persona_prompt") or "").strip()
    if custom_persona:
        parts.append(f"【车主自定义附加人设与说话指令（请严格遵循）】\n{custom_persona}")

    if not compact_chat:
        parts.append(stance_note)
    if compact_chat and assistant_self_ref in {"auto", "first_person"}:
        if resolved_addr and re.search(r"我是谁|我叫什么|我的名字|称呼我|叫我什么|打个招呼", conversation_text or ""):
            parts.append(f"对方的称呼是{resolved_addr}。")
        parts.append(f"你叫{resolved_name}，平时用我和你，除非被问到，不报名字。直接说话，不要加说话人前缀。")
    else:
        parts.append(
            _render_identity_discipline(
                name=resolved_name,
                driver_address=resolved_addr,
                driver_address_mode=driver_address_mode or "rare",
                self_ref=assistant_self_ref or "auto",
                moss_mode=effective_moss,
                custom_name=has_custom_name,
            )
        )
    if compact_chat and conversation_text and not TRIP_CONTEXT.search(conversation_text):
        parts.append(DAILY_STYLE)
    else:
        parts.append(blackboard.to_prompt_block(rich=rich_context))
    if guide_snippets:
        parts.append(f"[车主导入的专属路线攻略/避坑知识库（优先结合以下攻略解答）]\n{guide_snippets}")
    if memory_block:
        parts.append(memory_block)
    if extra_facts:
        parts.append(f"[确定性路书与安全知识参考]\n{extra_facts}")
    return "\n\n".join(parts)


def extract_emotion_and_clean(text: str) -> tuple[str, str]:
    cleaned_think = THINK_BLOCK_RE.sub("", text).lstrip()
    m = EMOTION_TAG_RE.match(cleaned_think)
    if m:
        raw_emo = m.group(1).lower().rstrip("s!")
        emo = raw_emo if raw_emo in VALID_EMOTIONS else ("excited" if "excit" in raw_emo or "joy" in raw_emo else "happy")
        rest = cleaned_think[m.end() :].strip()
        return (emo, rest)
    return ("happy", cleaned_think.strip())


def clean_for_speech(text: str) -> str:
    s = THINK_BLOCK_RE.sub("", text)
    s = EMOTION_TAG_RE.sub("", s)
    s = ANY_BRACKET_EMO_RE.sub("", s)
    s = re.sub(r"[*#`~>]+", "", s)
    return s.strip()
