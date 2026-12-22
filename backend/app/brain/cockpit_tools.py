"""
TrailMate 座舱具身控制工具集 (Cockpit AI Tool Registry)：
向云端 DeepSeek-V3 与本地 Ollama Qwen3.5 统一暴露标准 OpenAI Function Calling 工具，实现全程零触屏语音控制：
1. switch_avatar_model: 切换 43 款离线 Live2D 男女角色 / 萌宠 / 流浪地球 MOSS 550W 核心
2. switch_voice_preset: 切换 6 款真人级男女声线与 MOSS 科幻滤波男低音
3. switch_companion_personality: 切换 5 种聊天性格风格 (元气灵动 / 温柔治愈 / 搞笑损友 / 沉稳老司机 / MOSS科幻领航) 及险段自动MOSS开关
4. trigger_avatar_gesture: 控制屏幕数字人做出挥手打招呼或卖萌/招牌特效动作
5. run_system_preflight_check: 实时执行 8 大模块发车就绪度自检并汇报未配好的接口
6. search_ahead_places: 检索 G318 前方垭口、加油站、医院、供氧酒店
7. remember_companion_fact: 记录车主偏好、身体高反基线或共同梗
8. toggle_quiet_mode: 开启或解除静默护航模式
9. set_companion_identity: 给副驾起名/改名，或设定/修改 AI 对主驾的称呼、称呼频率与自称方式（全局持久化，热生效）
"""

from __future__ import annotations

import re
from typing import Any


def direct_gesture(text: str) -> tuple[str, str] | None:
    """Handle standalone performance requests locally, leaving route questions to dialogue."""
    line = re.sub(r"[\s，。！？,.!?~～]", "", text.removeprefix("(车主声音略显疲惫)"))
    line = line.removeprefix("星瞳")
    line = re.sub(r"^(?:请|麻烦)?你?(?:能不能|能|可以)?(?:给我|给大家)?", "", line)
    line = re.sub(r"(?:给我看看|给我看|看看)?(?:好不好|可以吗|好吗|吧|呀|吗|呗|啦)?$", "", line)
    if re.fullmatch(r"(?:害羞地?)?捂(?:一捂|一下|个|住|着)?脸(?:偷看|一下)?", line):
        return "cover", "哎呀，被你发现了。"
    glance = re.fullmatch(r"(?:转头|扭头|往|向)?([左右])?(?:边|侧)?看(?:一看|一下|看)?([左右])?(?:边|侧)?(?:车?窗外|窗边)(?:的?风景|的?景色)?", line)
    if glance:
        return ("look_left" if "左" in line else "look_right"), "嗯，一起看会儿吧。"
    if re.fullmatch(r"转(?:个|一|1)?圈圈?|转个身|原地转圈", line):
        return "spin", "好呀，看我转一圈！"
    if re.fullmatch(r"走(?:几|两|2)步|走个秀|走一走|走一圈", line):
        return "walk", "好嘞，给你走两步。"
    if re.fullmatch(r"挥(?:一|挥|个)?手|招招手|打个招呼", line):
        return "wave", "嗨，很高兴和你一起出发！"
    if re.fullmatch(r"别(?:转圈|挥手|走路|捂脸|看窗外)了|停止动作|取消动作", line):
        return "cancel", "好，我停下了。"
    return None

AVATAR_CATALOG: dict[str, dict[str, str]] = {
    "hiyori": {"name": "小豆(桃濑日和)", "gender": "female", "recommended_voice": "xiaoyi", "desc": "温暖双马尾邻家少女"},
    "hoshino_ai": {"name": "星野爱", "gender": "female", "recommended_voice": "xiaoyi", "desc": "星眸璀璨元气偶像少女"},
    "senko": {"name": "仙狐小姐", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "毛茸茸金发狐耳治愈少女"},
    "mao_pro": {"name": "星瞳(Mao)", "gender": "female", "recommended_voice": "xiaoyi", "desc": "虹色星星眼魔法小魔女"},
    "haru": {"name": "小春(Haru)", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "黑长直知性温柔学姐"},
    "natori": {"name": "名取飒马", "gender": "male", "recommended_voice": "yunjian", "desc": "帅气西装绅士领航官"},
    "zhongli": {"name": "钟离先生", "gender": "male", "recommended_voice": "yunjian", "desc": "儒雅博学沉稳国风男先生"},
    "gongzi": {"name": "公子·达达利亚", "gender": "male", "recommended_voice": "yunxi", "desc": "飒爽热血少年武人兄弟"},
    "mark": {"name": "阿凯(Mark)", "gender": "male", "recommended_voice": "yunxi", "desc": "阳光憨萌卡通大男孩"},
    "wanko": {"name": "汪仔(柴犬)", "gender": "special", "recommended_voice": "xiaoni", "desc": "呆萌摇头护航小柴犬"},
    "moss_core": {"name": "MOSS", "gender": "moss", "recommended_voice": "moss", "desc": "流浪地球550W量子红眼领航核心"},
    # ---- 2026-12 扩充：官方 Cubism 示例 / 碧蓝航线 / 高人气原创同人模型 ----
    "ren": {"name": "连(Ren)", "gender": "male", "recommended_voice": "yunjian", "desc": "Live2D官方Cubism5清冷学长"},
    "rice": {"name": "米娅(Rice)", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "Live2D官方示例呆萌学霸少女"},
    "enterprise": {"name": "企业(Enterprise)", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "碧蓝航线白鹰传奇航母"},
    "belfast": {"name": "贝尔法斯特", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "皇家优雅女仆长"},
    "bismarck": {"name": "俾斯麦", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "铁血冷艳旗舰"},
    "taihou": {"name": "大凤", "gender": "female", "recommended_voice": "xiaoyi", "desc": "红裙优雅歌姬"},
    "laffey": {"name": "拉菲", "gender": "female", "recommended_voice": "xiaoni", "desc": "兔耳瞌睡小可爱"},
    "ayanami": {"name": "绫波", "gender": "female", "recommended_voice": "xiaoyi", "desc": "白毛狐耳三无少女"},
    "unicorn": {"name": "独角兽", "gender": "female", "recommended_voice": "xiaoni", "desc": "紫发害羞妹妹"},
    "sirius": {"name": "天狼星", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "银发泳装骑士"},
    "yukikaze": {"name": "雪风", "gender": "female", "recommended_voice": "xiaoni", "desc": "红白狐耳油纸伞"},
    "prinz_eugen": {"name": "欧根亲王", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "微醺银发御姐"},
    "atago": {"name": "爱宕", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "温柔和风御姐"},
    "akagi": {"name": "赤城", "gender": "female", "recommended_voice": "xiaoyi", "desc": "红黑九尾妖狐"},
    "shinano": {"name": "信浓", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "月白慵懒狐娘"},
    "cheshire": {"name": "柴郡", "gender": "female", "recommended_voice": "xiaoni", "desc": "猫耳霓虹偶像"},
    "formidable": {"name": "可畏", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "皇家黑长直学霸"},
    "new_jersey": {"name": "新泽西", "gender": "female", "recommended_voice": "xiaoyi", "desc": "阳光沙滩牛仔"},
    "shimakaze": {"name": "岛风", "gender": "female", "recommended_voice": "xiaoyi", "desc": "兔耳元气酒保"},
    "friedrich": {"name": "腓特烈大帝", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "铁血女王旗舰"},
    "roon": {"name": "罗恩", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "红裙钢琴大小姐"},
    "jean_bart": {"name": "让·巴尔", "gender": "female", "recommended_voice": "xiaoyi", "desc": "海盗风豪爽姐姐"},
    "richelieu": {"name": "黎塞留", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "鸢尾圣女"},
    "ulrich": {"name": "乌尔里希", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "银发赛车女王"},
    "vanguard": {"name": "前卫", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "红沙发皇家淑女"},
    "helena": {"name": "海伦娜", "gender": "female", "recommended_voice": "xiaoyi", "desc": "蓝发海风少女"},
    "suruga": {"name": "骏河", "gender": "female", "recommended_voice": "xiaoyi", "desc": "圣诞兔耳战列"},
    "perseus": {"name": "英仙座", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "樱花和室治愈舰"},
    "kurisu": {"name": "牧濑红莉栖", "gender": "female", "recommended_voice": "xiaoyi", "desc": "命运石之门天才傲娇助手"},
    "firefly": {"name": "流萤", "gender": "female", "recommended_voice": "xiaoyi", "desc": "星穹铁道银发机甲少女"},
    "murasame": {"name": "丛雨", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "千恋万花绿发巫女"},
    "nahida": {"name": "纳西妲", "gender": "female", "recommended_voice": "xiaoni", "desc": "原神小吉祥草王"},
}

PERSONALITY_CATALOG: dict[str, dict[str, str]] = {
    "lively_cute": {
        "label": "元气灵动",
        "directive": "【性格设定：元气灵动派】活泼机灵、热情开朗、充满感染力，像精力充沛的年轻旅伴一样自然接话鼓励。",
    },
    "gentle_healing": {
        "label": "温柔治愈",
        "directive": "【性格设定：温柔治愈派】语气温柔细腻、体贴包容、极富共情力，擅长安抚高原长途驾驶的疲惫与紧张。",
    },
    "witty_roast": {
        "label": "搞笑损友",
        "directive": "【性格设定：搞笑毒舌损友派】幽默风趣、反应快爱接梗，可以用老铁死党间轻松善意的调侃吐槽帮车主提神解困（绝不冒犯，安全提示依然靠谱）。",
    },
    "calm_veteran": {
        "label": "沉稳博学",
        "directive": "【性格设定：沉稳博学老司机】淡定从容、见多识广、言简意赅，对川藏地理人文与高原控车胸有成竹，给人满满安全感。",
    },
    "buddy": {
        "label": "直爽搭档",
        "directive": "像熟悉的公路搭档一样爽快接话，直说自己的看法，不强行套近乎。",
    },
    "moss_scifi": {
        "label": "MOSS科幻",
        "directive": (
            "【性格设定：流浪地球 MOSS 量子领航核心】固定称为「MOSS」（不使用数字人昵称），严格按【称谓与人设纪律】用第三人称自指（绝不自称“我”）并称呼车主；"
            "基于物理数据与概率逻辑平直陈述结论，偶带俯视人类感性冲动的克制冷幽默，严禁任何语气助词与温馨客服套话。"
        ),
    },
}

COCKPIT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "switch_avatar_model",
            "description": (
                "当车主想更换副驾屏幕上的人物形象/角色模型（如换男生、换女生、换小狗柴犬、换钟离/公子/星野爱/仙狐/桃濑日和/名取飒马/企业/贝尔法斯特/可畏/流萤/纳西妲/MOSS红眼核心等）时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "avatar_id": {
                        "type": "string",
                        "enum": list(AVATAR_CATALOG.keys()),
                        "description": (
                            "目标形象ID（共43款）: hiyori(小豆/桃濑日和-邻家少女), hoshino_ai(星野爱-偶像少女), senko(仙狐小姐-治愈狐耳), "
                            "mao_pro(星瞳Mao-魔法少女), haru(小春-温柔学姐), natori(名取飒马-西装绅士男), zhongli(钟离-沉稳国风男), "
                            "gongzi(公子达达利亚-热血少年男), mark(阿凯-阳光卡通男孩), ren(连-官方清冷学长), rice(米娅-官方学霸少女), "
                            "wanko(汪仔-呆萌柴犬小狗), moss_core(流浪地球MOSS红眼核心), "
                            "碧蓝航线系列: enterprise(企业), belfast(贝尔法斯特), bismarck(俾斯麦), taihou(大凤), laffey(拉菲), ayanami(绫波), "
                            "unicorn(独角兽), sirius(天狼星), yukikaze(雪风), prinz_eugen(欧根亲王), atago(爱宕), akagi(赤城), shinano(信浓), "
                            "cheshire(柴郡), formidable(可畏), new_jersey(新泽西), shimakaze(岛风), friedrich(腓特烈大帝), roon(罗恩), "
                            "jean_bart(让·巴尔), richelieu(黎塞留), ulrich(乌尔里希), vanguard(前卫), helena(海伦娜), suruga(骏河), perseus(英仙座), "
                            "同人高人气系列: kurisu(牧濑红莉栖), firefly(流萤), murasame(丛雨), nahida(纳西妲)"
                        ),
                    },
                },
                "required": ["avatar_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_voice_preset",
            "description": "当车主想切换说话音色/声音（如换女声、男声、陕西西安口音、温柔声音、流浪地球MOSS科幻声音）时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "voice_preset": {
                        "type": "string",
                        "enum": ["xiaoyi", "xiaoxiao", "xiaoni", "yunxi", "yunjian", "moss"],
                        "description": (
                            "xiaoyi(元气甜美少女音-晓伊), xiaoxiao(自然温柔女声-晓晓), xiaoni(陕西西安俏皮女声-晓妮), "
                            "yunxi(阳光爽朗少年男声-云希), yunjian(沉稳磁性成熟男声-云健), moss(流浪地球MOSS 550W科幻机载男低音)"
                        ),
                    }
                },
                "required": ["voice_preset"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_companion_personality",
            "description": (
                "当车主想切换副驾AI的聊天性格/人设风格（如活泼可爱、温柔治愈、搞笑损友吐槽、沉稳老司机、MOSS冷酷科幻风），"
                "或开启/关闭『高危险段自动切换MOSS接管』时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "personality": {
                        "type": "string",
                        "enum": list(PERSONALITY_CATALOG.keys()),
                        "description": (
                            "lively_cute(元气灵动活泼), gentle_healing(温柔治愈知心), witty_roast(搞笑吐槽损友), "
                            "calm_veteran(沉稳博学老司机), buddy(直爽搭档), moss_scifi(流浪地球MOSS高冷科幻领航官)"
                        ),
                    },
                    "auto_moss_hazard": {
                        "type": "boolean",
                        "description": "可选：是否开启进入高危暗冰垭口/急弯时自动由MOSS接管语音预警",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_avatar_gesture",
            "description": "配合对话操控副驾角色。用户明确要求表演时选对应动作，问好或告别可挥手。不要把路线、步行导航或否定句当成表演请求。每轮至多一次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "gesture": {
                        "type": "string",
                        "enum": ["greeting", "special", "wave", "walk", "spin", "cover", "look_left", "look_right", "cancel"],
                        "description": "greeting/wave 挥手问好或告别，walk 走几步，spin 转圈庆祝，special 卖萌，星瞳专属 cover 捂脸、look_left/look_right 转头看左右窗，仅做动作，不代表看到现场，cancel 停止动作",
                    }
                },
                "required": ["gesture"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_system_preflight_check",
            "description": "当车主询问发车自检、系统各模块就绪状态、还有哪些API接口或硬件没配好时调用。",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_ahead_places",
            "description": "查询周边或G318前方指定公里内的92号加油站(gas_92)、医院(hospital)、供氧酒店(oxygen_hotel)、垭口(pass)、城镇(town)或任意POI关键词(如充电站/川菜馆/修车厂，有网时自动融合高德地图实时周边POI)",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["all", "pass", "town", "gas_92", "ev_charger", "hospital", "oxygen_hotel", "auto_repair", "viewpoint"],
                    },
                    "keyword": {
                        "type": "string",
                        "description": "可选，高德周边POI搜索词，例如：加油站、医院、酒店、充电站、面馆",
                    },
                    "max_km": {"type": "number", "default": 50},
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_live_weather_and_location",
            "description": "当车主询问当前具体所在街道位置、当地实时天气气温，或查询沿途某城市(如西安、康定、理塘、林芝、拉萨)实时天气时调用天气服务，按返回的来源与时间回答，无数据时不要推测。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_city": {
                        "type": "string",
                        "description": "要查天气的城市/县城名(如'康定市'、'理塘县'、'拉萨市')；若查当前车所在位置与当地天气则传空字符串或'当前'",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_daylight_and_lodging_plan",
            "description": (
                "当单人自驾车主询问今天当地几点日落/几点天黑、几点能看日照金山、现在继续往前开翻垭口(如折多山/海子山/觉巴山/东达山/怒江72拐/色季拉山)会不会摸黑走夜路、"
                "今天赶去某县城(如巴塘/如美镇/左贡/八宿/波密)来不来得及、或今晚住哪个镇海拔低好睡觉不缺氧时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reference_hhmm": {
                        "type": "string",
                        "description": "可选：假设出发/当前时刻(24小时制如'16:30')；若问现在情况则留空不传，自动取车辆实时时钟",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_companion_fact",
            "description": "当车主提到个人偏好、身体基线或给车起外号/诞生共同梗时写入长期记忆",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": ["user_preference", "health_baseline", "inside_joke"]},
                    "mem_key": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["category", "mem_key", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "toggle_quiet_mode",
            "description": "车主希望专心开山路、暂时不要主动闲聊，或恢复正常聊天时调用（传0表示解除静音）",
            "parameters": {
                "type": "object",
                "properties": {"duration_minutes": {"type": "integer", "default": 30}},
                "required": ["duration_minutes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_trip_itinerary",
            "description": (
                "当车主想规划一条全新自驾路线（如'帮我规划从西宁走青甘大环线去敦煌的行程'），"
                "或在行车途中临时口头改道/追加后续站点（如'接下来不去理塘了，先拐去塔公草原和丹巴再去四姑娘山'）时调用，"
                "自动更新全屏HUD目的地里程、途经路书卡片并在时间轴记录行程改道。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["replace_route", "append_or_reroute_ahead"],
                        "description": "replace_route(全新规划整条路线) 或 append_or_reroute_ahead(保留已走过路段，修改/追加接下来的站点)",
                    },
                    "trip_title": {"type": "string", "description": "可选：新行程标题，如'川西塔公丹巴环线自驾'"},
                    "origin_name": {"type": "string", "description": "可选：起点城市名"},
                    "destination_name": {"type": "string", "description": "最终目的地城市或景区名"},
                    "route_summary": {"type": "string", "description": "一句话路线概览"},
                    "waypoints": {
                        "type": "array",
                        "description": "按行车先后顺序排列的3~8个关键途经节点（含起点/途经景观或垭口/终点）",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "地标或城市名称，如'塔公草原'、'丹巴甲居藏寨'"},
                                "category": {
                                    "type": "string",
                                    "enum": ["city", "viewpoint", "pass", "supply"],
                                },
                                "section_name": {"type": "string", "description": "所属路段名，如'新都桥-塔公草原段'"},
                                "altitude_m": {"type": "integer", "description": "预估海拔米数"},
                                "winter_ice_risk": {
                                    "type": "string",
                                    "enum": ["low", "medium", "high", "extreme"],
                                },
                                "driving_tips": {"type": "string", "description": "该节点实用控车或避坑贴士"},
                                "cultural_story": {"type": "string", "description": "该节点人文风物或美食看点"},
                                "photo_spot_hint": {"type": "string", "description": "推荐拍摄机位提示"},
                            },
                            "required": ["name"],
                        },
                    },
                },
                "required": ["mode", "destination_name", "waypoints"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_custom_trigger",
            "description": (
                "当车主口头设定提醒、闹钟或条件触发（如'20分钟后提醒我给家里报平安'、'16:30提醒我找酒店'、"
                "'离汉中还有15公里叫我下高速'、'海拔超过4000米提醒我吸氧'）时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "trigger_kind": {
                        "type": "string",
                        "enum": ["delay_minutes", "clock_time", "near_place", "altitude_cross"],
                        "description": "delay_minutes(N分钟后), clock_time(指定HH:MM时刻), near_place(距离某地<=N公里), altitude_cross(海拔高于/低于N米)",
                    },
                    "remind_message": {"type": "string", "description": "触发时要对车主说的具体提醒事项"},
                    "delay_minutes": {"type": "number", "description": "延时分钟数（delay_minutes时填）"},
                    "clock_hhmm": {"type": "string", "description": "24小时制时刻如'16:30'（clock_time时填）"},
                    "target_place": {"type": "string", "description": "目标城市或地标名如'汉中'（near_place时填）"},
                    "radius_km": {"type": "number", "default": 15, "description": "距离目标地多少公里内触发"},
                    "altitude_threshold_m": {"type": "number", "description": "海拔阈值米数（altitude_cross时填）"},
                    "altitude_direction": {
                        "type": "string",
                        "enum": ["above", "below"],
                        "description": "above(升至该海拔以上) 或 below(降至该海拔以下)",
                    },
                },
                "required": ["trigger_kind", "remind_message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_timeline_moment",
            "description": (
                "当车主询问某个时刻发生了什么、当时聊了什么原话、或者当时车窗拍到了什么（如'上午十点那会儿咱聊了啥'、"
                "'刚才超车那一下记下来没'、'早上发车是几点'）时调用，从每日事件时间轴精确调取当时的逐字对话与存档照片。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query_or_time": {
                        "type": "string",
                        "description": "时间线索或事件关键词，例如'10:30'、'上午'、'刚才'、'超车'、'折多山'",
                    },
                    "trip_day": {
                        "type": "integer",
                        "description": "可选：查询第几天的时间轴，不传则默认查全旅程/当天",
                    },
                },
                "required": ["query_or_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_expense_or_energy",
            "description": (
                "当车主随口记账旅途花销（如'记一下刚加了320块钱92号油'、'午饭石锅鸡花了168元'、'高速过路费65块'、'酒店房费380'），"
                "和/或播报更新车辆当前剩余续航里程（如'表显还能跑560公里'、'充满电续航剩420公里'、'油表显示还能跑85公里'）时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["fuel_energy", "toll", "food", "lodging", "ticket", "other"],
                        "description": "fuel_energy(油电补能), toll(路桥停车), food(餐饮美食), lodging(酒店住宿), ticket(门票娱乐), other(其他支出)",
                    },
                    "amount_cny": {
                        "type": "number",
                        "default": 0,
                        "description": "消费金额（人民币元）；若仅更新表显剩余续航未提金额则填 0",
                    },
                    "title": {
                        "type": "string",
                        "description": "简短账目摘要，如'加92号汽油'、'鲁朗石锅鸡午餐'、'折多山观景停车费'",
                    },
                    "note": {
                        "type": "string",
                        "description": "可选补充备注",
                    },
                    "remaining_range_km": {
                        "type": "number",
                        "default": 0,
                        "description": "可选：加油/充电后或当前仪表显示的预计剩余续航公里数（未提及则填 0）",
                    },
                },
                "required": ["category", "title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_expense_ledger",
            "description": (
                "当车主询问这趟自驾一共花了多少钱、某项开销（油费/住宿/餐饮/过路费）汇总明细，或者询问当前车还剩多少公里续航、够不够跑到下个加油站时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "configure_wakeword_mode",
            "description": (
                "当车主想开启或关闭类似『小爱同学』的语音唤醒词模式、修改自定义唤醒词（如'开启语音唤醒'、'改成喊小爱同学才答应'、"
                "'关掉唤醒词直接开口聊'、'唤醒后连续对话设成30秒'）时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "true 为开启唤醒词模式（需喊唤醒词才听）；false 为切回免唤醒开口即聊模式",
                    },
                    "custom_keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：车主指定的自定义唤醒词列表，例如 ['小爱同学', '你好阿瑶']",
                    },
                    "follow_avatar": {
                        "type": "boolean",
                        "description": "可选：是否同时保留当前数字人角色名字作为唤醒词（默认 true）",
                    },
                    "awake_window_sec": {
                        "type": "number",
                        "description": "可选：唤醒后免唤醒连续对话保持秒数（0 表示单句指令即答即休眠，默认 25 秒）",
                    },
                },
                "required": ["enabled"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_companion_identity",
            "description": (
                "当车主想给副驾AI起名字或改名字（如“以后叫你小满”“你就叫阿藏吧”），"
                "或指定/修改AI对主驾的称呼（如“叫我老周就行”“别叫车主了，叫我哥”）、称呼频率与自称方式时调用。"
                "只传车主本次要改的字段即可，其余字段不传；传空字符串表示恢复默认（名字恢复“小豆”，称呼恢复不强制称呼）。"
                "注意：MOSS 模式（MOSS 形象/声线/性格）下固定称为「MOSS」，数字人昵称不生效，但自定义称呼仍然生效。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "assistant_name": {
                        "type": "string",
                        "description": "可选：给助手起的新名字（2~8 个中文或英文字母，不能含退下/闭嘴/静音等语音控制词）；空字符串恢复默认；MOSS 模式下不生效",
                    },
                    "driver_address": {
                        "type": "string",
                        "description": "可选：助手对主驾的称呼（1~6 个字，如“老周”“哥”“老板”）；空字符串恢复默认不强制称呼",
                    },
                    "driver_address_mode": {
                        "type": "string",
                        "enum": ["rare", "often"],
                        "description": "可选：称呼频率，rare=偶尔叫一声（默认），often=经常叫",
                    },
                    "assistant_self_ref": {
                        "type": "string",
                        "enum": ["auto", "first_person", "name", "third_person"],
                        "description": "可选：自称方式，auto=跟随性格默认，first_person=用“我”，name=用名字自称，third_person=第三人称自称名字",
                    },
                },
            },
        },
    },
]
