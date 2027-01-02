"""Bounded, local dialogue routing. Do not infer side effects from conversational fragments."""

import asyncio
import math
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

from ..agent.track import summarize
from ..config import settings
from ..roadbook.terrain import region_name
from .cockpit_tools import COCKPIT_TOOLS_SCHEMA
from .trip_math import NUMBER, _integer, calculate_trip_answer

# A turn only advertises capabilities relevant to this request.
MATCHES = {
    "configure_wakeword_mode": r"唤醒|小爱同学|喊名字才|叫名字才",
    "set_companion_identity": r"外号|起名|取名|改名|名字|称呼|自称|叫你|喊你|叫我(?!.*(?:点|分钟|提醒|小时|起床))",
    "toggle_quiet_mode": r"安静|闭嘴|别说话|别吵|消停|静音|勿扰|专心开|恢复聊天",
    "create_custom_trigger": r"提醒|闹钟|叫我|倒计时|到点|到了.*告诉|海拔.*告诉",
    "record_expense_or_energy": r"记账|记一笔|算一笔|花了|支付|表显|加了.*油|充满|(?:加油|充电|住宿|停车|门票).*\d+.*[元块]",
    "query_expense_ledger": r"花销|开销|费用|费了|账本|账单|花费|续航|还能跑|剩多少|花了多少|油费|电费|过路费|高速费|停车费|房费",
    "update_trip_itinerary": r"改道|改去|修改路线|规划|改.{0,5}目的地|绕道|绕开|绕行|改走|换条路|折返|不去|先去|再去|顺道|拐去|途经|接下来去|路线.*改|调整行程|追加站点",
    "recall_timeline_moment": r"时间轴|回溯|翻一下|那会儿|原话|拍到了啥|聊了|刚才|说过|之前.*(?:说|拍)|几点.*出发",
    "query_live_weather_and_location": r"天气|气温|几度|多少度|冷不冷|热不热|起雾|下雨|下雪|暴雪|刮风|在哪|位置|什么路|哪条街|实况",
    "query_daylight_and_lodging_plan": r"日落|天黑|日出|天亮|日照金山|夜路|摸黑|夜翻|来得及|来不来得及|赶到|赶去|住哪|落脚|过夜|好睡",
    "search_ahead_places": r"加油|油站|油箱|见底|没油|亏电|没电|柴油|充电|快充|超充|补能|医院|卫生院|诊所|吸氧|酒店|宾馆|民宿|客栈|住宿|餐馆|面馆|火锅|修车|救援|服务区|附近|周边|哪有|哪里有|垭口|景点",
    "switch_voice_preset": r"声音|音色|声线|口音|陕西|男声|女声|晓伊|晓晓|晓妮|云希|云健|moss",
    "switch_avatar_model": r"换人|选形象|人物|模型|形象|角色|钟离|公子|星野|仙狐|柴犬|小春|名取|阿凯|星瞳|moss|550",
    "switch_companion_personality": r"性格|人设|毒舌|损友|治愈|沉稳|moss|550",
    "trigger_avatar_gesture": r"动作|捂.{0,3}脸|看.{0,6}窗外|挥挥?手|招招?手|打个招呼|转[个一两几]?圈|转个身|走[几两2]?步|走个秀|卖萌|比耶|比心|星星眼",
    "run_system_preflight_check": r"自检|检查|体检|就绪|接口|配置|模块",
    "remember_companion_fact": r"记住|记下|别忘|不喝|不吃|习惯|偏好",
}
SCHEMAS = {x["function"]["name"]: x for x in COCKPIT_TOOLS_SCHEMA}
WITHDRAW = re.compile(
    r"算了|按原路线|取消改道|别改|不改了|不要改|不设了|别提醒|没让你|不用提醒|先不记"
)


def select_tools(text):
    if WITHDRAW.search(text):
        return []
    return [
        SCHEMAS[name]
        for name, pattern in MATCHES.items()
        if re.search(pattern, text, re.IGNORECASE)
    ][:6]


def valid_args(schema, args):
    if not schema or not isinstance(args, dict):
        return False
    params = schema["parameters"]
    if any(k not in args for k in params.get("required", [])):
        return False
    types = {
        "string": str,
        "number": (float, int),
        "integer": int,
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    for key, value in args.items():
        spec = params.get("properties", {}).get(key)
        if not spec or not isinstance(value, types.get(spec.get("type"), object)):
            return False
        if type(value) is bool and spec.get("type") != "boolean":
            return False
        if isinstance(value, float) and not math.isfinite(value):
            return False
        if "enum" in spec and value not in spec["enum"]:
            return False
        if (
            isinstance(value, list)
            and spec.get("items", {}).get("type") == "object"
            and not all(valid_args({"parameters": spec["items"]}, v) for v in value)
        ):
            return False
    if schema.get("name") == "create_custom_trigger":
        if not args["remind_message"].strip():
            return False
        match args["trigger_kind"]:
            case "clock_time":
                return bool(
                    re.fullmatch(
                        r"(?:[01]\d|2[0-3]):[0-5]\d", args.get("clock_hhmm", "")
                    )
                )
            case "delay_minutes":
                return 0 < args.get("delay_minutes", 0) <= 1440
            case "near_place":
                return (
                    bool(args.get("target_place", "").strip())
                    and args.get("radius_km", 1) > 0
                )
            case "altitude_cross":
                return "altitude_threshold_m" in args
    return True


def today_distance(path, trip, simulated):
    today = date.today()
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)
    ) as db:
        rows = db.execute(
            """SELECT recorded_at,lat,lng,altitude_m FROM telemetry_logs
            WHERE trip_id=? AND is_simulated=? AND recorded_at>=? AND recorded_at<?
            ORDER BY recorded_at,id""",
            (
                trip,
                simulated,
                today.isoformat(),
                (today + timedelta(days=1)).isoformat(),
            ),
        )
        return summarize(rows)["days"].get(today.isoformat())


def digits(s):
    return NUMBER.sub(_integer, s)


def reminder(s):
    m = re.fullmatch(
        r"(?:请|帮我)?([零〇一二两三四五六七八九十百\d]+)(分钟|小时)后[，,]?(?:提醒我|叫我)(.{1,60})",
        s,
    )
    if m:
        n = digits(m[1])
        if not n.isdecimal() or not 0 < int(n) * (60 if m[2] == "小时" else 1) <= 1440:
            return None
        minutes = int(n) * (60 if m[2] == "小时" else 1)
        args = {"trigger_kind": "delay_minutes", "delay_minutes": minutes}
        label = f"{minutes}分钟后"
    else:
        m = re.fullmatch(
            r"(?:请|帮我)?(?:今天)?(上午|下午|晚上|早上)?([零〇一二两三四五六七八九十\d]{1,3})(?:点(半|[零〇一二两三四五六七八九十\d]{1,3}分?)?|[:：](\d\d))[，,]?(?:提醒我|叫我)(.{1,60})",
            s,
        )
        if not m:
            return None
        h = digits(m[2])
        minute = digits((m[3] or m[4] or "0").replace("半", "30").rstrip("分"))
        if (
            not h.isdecimal()
            or not minute.isdecimal()
            or int(minute) >= 60
            or int(h) >= 24
        ):
            return None
        h = int(h)
        if m[1] and not 1 <= h <= 12:
            return None
        if m[1] == "晚上" and h == 12:
            h = 0
        elif m[1] in ("下午", "晚上") and h < 12:
            h += 12
        label = f"{h:02}:{int(minute):02}"
        args = {"trigger_kind": "clock_time", "clock_hhmm": label}
    msg = m[m.lastindex].strip()
    if not msg or re.search(
        r"[,，。！？?；;]|不对|取消|算了|然后|顺便|再提醒|如果|改成|不用|别提醒|不要|并且",
        msg,
    ):
        return None
    return args | {"remind_message": msg}, label


async def direct_reply(host, text):
    s = re.sub(r"\s+", "", text).strip("。？！!?")
    if not s or len(s) > 100:
        return None
    bb = host.blackboard
    identity = getattr(host, "get_companion_identity", None)
    name = identity().get("assistant_name") if callable(identity) else None
    if isinstance(name, str) and name:
        s = re.sub(rf"^(?:{re.escape(name)}[，,]?){{1,2}}", "", s)
        if not s:
            return "嗯，我在。"
    daily_question = re.fullmatch(
        r"(?:我|我们|咱们)?(?:最近|平时|一般)?(常去哪儿?|常去哪些地方|最常去哪儿?|有哪些常去地点|"
        r"几点出门|几点出发|有什么出行习惯|这里来过几次|来过这里吗|来过这儿吗|这附近停过几次|常在这里做什么|什么时候常来这里|"
        r"今天开了几趟|这周开了几趟|近七天开了几趟|七天开了多久)", s)
    if daily_question:
        parking = host.parking
        key = parking.memory_key()
        daily = await asyncio.to_thread(parking.read_memory, key)
        if host.parking is not parking or parking.memory_key() != key:
            return "驾驶记录刚更新，稍后再查一下吧。"
        question = daily_question[1]
        prefix = "按仿真记录，" if key[0] else ""
        if question.endswith(("几趟", "多久")):
            days = daily.week
            label = "近七天"
            if question.startswith("今天"):
                days, label = days[-1:], "今天"
            elif question.startswith("这周"):
                days, label = days[-1-date.today().weekday():], "本周"
            return (f"{prefix}{label}记录了{sum(d['drives'] for d in days)}段行驶，"
                    f"约{sum(d['km'] for d in days):.1f}公里，共{sum(d['seconds'] for d in days)//60}分钟。")
        if not daily.enabled:
            return "常去地点和习惯记忆已关闭。"
        if "这" in question:
            if not bb.gps_fix_fresh or bb.gps_unavailable:
                return "等定位恢复后，才能核对这里的停车记录。"
            place = daily.near((bb.lat, bb.lng))
            if not place:
                return prefix + "近九十天没查到这附近的停车记录。"
            info = place.summary()
            if question == "常在这里做什么":
                if info["activity"]:
                    return f"{prefix}你之前在这附近多次提到过{info['activity']}。"
                return prefix + "没有足够的记录说明你常在这里做什么。"
            if question == "什么时候常来这里":
                if info["period"]:
                    return f"{prefix}近九十天多在{info['period']}来这附近停车。"
                return prefix + "还没看出固定的到访时段。"
            return f"{prefix}近九十天在这附近停过{info['visits']}次，分布在{info['days']}天。"
        if "几点" in question or "习惯" in question:
            if daily.departure:
                return f"{prefix}近九十天有行驶记录的日子里，多数是在{daily.departure}第一次出发。"
            return prefix + "还没看出稳定的出发时段。"
        frequent = daily.overview()["frequent"]
        if not frequent:
            return prefix + "近九十天还没有在三个不同日期停过车的已知地点。"
        return prefix + "近九十天常停车的地方有" + "、".join(
            f"{p['name']}，停过{p['days']}天" for p in frequent[:2]) + "。"
    if re.fullmatch(r"(?:取消临时目的地|结束临时行程|取消临时停靠|恢复原行程|回到原路线)", s):
        return await host.temporary_destination("")
    stop = re.fullmatch(
        r"(?:请|帮我)?(?:临时目的地(?:设为|改成|设置为)?|临时去|先去|带我去|导航到|临时前往)([^，,。！？?]{1,50})", s)
    if stop and not re.search("然后|再去|提醒|还是|或者|改道|不去|取消|怎么|好吗|吗$|行程|途经", stop[1]):
        return await host.temporary_destination(stop[1])
    if s in {"不需要", "不用了", "不用啦", "没事了", "不用了谢谢", "不用了，谢谢"}:
        return "好。"
    if re.fullmatch(r"(?:现在)?几点(?:钟)?(?:了|啊|啦|呢)?", s):
        return f"现在是{bb.local_time_str}。"
    if re.fullmatch(r"你确定(?:咱们|我们|我)?(?:现在)?在.{2,9}吗", s) or re.fullmatch(
        r"(?:你确定|你知道|告诉我|请问)?[，,]?(?:现在)?(?:咱们|我们|我|车子)?(?:现在|当前|这是)?"
        r"(?:到哪[里儿]?了?|在哪[里儿]?了?|在什么地方|在哪个城市|到什么地方了|"
        r"(?:真的|真|到底|不是|不)在[\u4e00-\u9fff]{2,9}(?:吗|么))"
        r"(?:啊|呀|呢|啦|吗)?", s
    ):
        if bb.gps_source == "mock_g318":
            if bb.current_place:
                return f"仿真位置显示为{bb.current_place}，不是车辆真实定位。"
            return "现在是模拟行程，没法确认真实位置。"
        if bb.gps_unavailable or not bb.gps_fix_fresh:
            return "还没有新的定位，暂时不知道到哪儿了。"
        if bb.current_place:
            if bb.current_place.startswith("刚经过"):
                return f"按定位看，咱们{bb.current_place}。"
            return f"按刚才的定位，咱们在{bb.current_place}。"
        place = await asyncio.to_thread(region_name, settings.db_path.parent / "terrain", bb.lat, bb.lng)
        if place and bb.gps_fix_fresh:
            return f"按刚才的定位，咱们在{place}附近。"
        return "有定位坐标，但还没核实地名。"
    if WITHDRAW.search(s) and re.search("改道|按原路线|目的地|提醒|记账|行程", s):
        return "好，这次不做新操作。"
    m = re.fullmatch(
        r"(?:请|先)?(?:安静|静音|别说话|别聊)(\d{1,4}|[一二两三四五六七八九十百]+)分钟",
        s,
    )
    if m:
        n = digits(m[1])
        if n.isdecimal() and 0 < int(n) <= 1440:
            host.gatekeeper.set_quiet_mode(int(n))
            return f"好，安静{int(n)}分钟。"
        return "请再说一遍要安静几分钟。"
    if re.fullmatch(
        r"(?:现在|当前|咱们|这里|咱们现在)?(?:的)?(?:海拔|车速|速度)(?:有|是)?(?:多少|多高|多快)(?:米|公里|码|啊|了|呢)?",
        s,
    ):
        if bb.gps_unavailable:
            return "定位还没恢复，暂时读不到。"
        if "海拔" in s:
            if bb.altitude_source in ("unknown", "unavailable", "none"):
                return "暂时没有可靠的海拔数据。"
            if bb.altitude_source == "terrain":
                return f"按地形估算，这里地面海拔约{bb.altitude_m:.0f}米。"
            if bb.altitude_source == "roadbook":
                return f"按附近路书点估算，海拔约{bb.altitude_m:.0f}米。"
            return f"当前海拔约{bb.altitude_m:.0f}米。"
        return f"当前时速约{bb.speed_kmh:.0f}公里。"
    if re.fullmatch(
        r"(?:现在|到终点|离终点|到目的地)?还(?:有|剩)多少公里(?:了|呢)?", s
    ):
        if bb.temporary_stop and not bb.gps_unavailable and "direct_dist_km" in bb.temporary_stop:
            return f"到临时目的地{bb.temporary_stop['name']}直线约{bb.temporary_stop['direct_dist_km']}公里。"
        if bb.gps_unavailable or bb.is_cruise_mode or bb.off_route:
            return "暂时没有可靠的剩余里程。"
        return f"到{bb.destination_name}还有约{bb.dist_to_lhasa_km:.0f}公里。"
    if re.fullmatch(
        r"(?:咱们|我们)?今天(?:已经|一共)?(?:开|走|跑|行驶)了?多少公里(?:了|呢)?", s
    ):
        trip = host.active_trip_id
        try:
            stats = await asyncio.wait_for(
                asyncio.to_thread(
                    today_distance,
                    host.roadbook.db_path,
                    trip,
                    host.gps.state.simulated,
                ),
                0.5,
            )
        except (TimeoutError, sqlite3.Error, ValueError, TypeError):
            stats = None
        if trip != host.active_trip_id or not stats or stats["points"] < 2:
            return "今天的轨迹还不足以估算里程。"
        return f"按今天记录的轨迹估算，约{stats['km']:.1f}公里。" + (
            "中途有断点，里程可能偏少。" if stats["gaps"] else ""
        )
    if voice := re.fullmatch(
        r"(?:请|帮我)?(?:把声音)?(?:换成|切换到|切换成|换回)(晓伊|晓晓|晓妮|云希|云健)(?:的声音|的音色)?",
        s,
    ):
        voices = {
            "晓伊": "xiaoyi",
            "晓晓": "xiaoxiao",
            "晓妮": "xiaoni",
            "云希": "yunxi",
            "云健": "yunjian",
        }
        result = await host.handle_cockpit_tool(
            "switch_voice_preset", {"voice_preset": voices[voice[1]]}
        )
        return (
            f"换成{voice[1]}了。"
            if result.get("preset") == voices[voice[1]]
            else "这次没有切换成功。"
        )
    if reply := calculate_trip_answer(text):
        return reply
    if parsed := reminder(s):
        args, label = parsed
        result = await host.handle_cockpit_tool("create_custom_trigger", args)
        return (
            f"好，{label}提醒你{args['remind_message']}。"
            if result.get("trigger_id")
            else "提醒没有设置成功。"
        )
    m = re.fullmatch(
        r"(?:帮我)?(?:记一笔|记账)[，,:：]?(加油|充电|停车费|过路费|餐费|住宿|门票)([零一二两三四五六七八九十百千\d]+(?:\.\d{1,2})?)(?:元|块钱|块)?",
        s,
    )
    if (
        m
        and re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", digits(m[2]))
        and float(digits(m[2])) > 0
    ):
        categories = {
            "加油": "fuel_energy",
            "充电": "fuel_energy",
            "停车费": "toll",
            "过路费": "toll",
            "餐费": "food",
            "住宿": "lodging",
            "门票": "ticket",
        }
        result = await host.handle_cockpit_tool(
            "record_expense_or_energy",
            {
                "amount_cny": float(digits(m[2])),
                "category": categories[m[1]],
                "title": m[1],
            },
        )
        return (
            f"记好了，{m[1]}{digits(m[2])}元。"
            if result.get("recorded_entry")
            else "这笔没有记好。"
        )
    return None
