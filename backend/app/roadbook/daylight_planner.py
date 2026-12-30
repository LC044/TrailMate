"""
1月川藏南线 G318 单人冬驾专项：「当地真实天文日落/昏影计算 + 禁摸黑翻 4000m 垭口 / 天黑前落脚县城」时间窗推演引擎。

解决单人冬季开 318 的两大核心时空盲区：
1. 经度真太阳时差修正：从西安(108.9°E, 1月日落~17:55) 一路向西到色季拉山(94.6°E, 日落~19:04) 与拉萨(91.1°E, 日落~19:18)，
   纯离线 NOAA 太阳赤纬与均时差方程精确计算当地日出、日照金山黄金时刻、日落与民用昏影终(彻底天黑结暗冰临界点)，误差 < 2 分钟；
2. 冬季山路真实均速与垭口/住宿镇双窗口推演：
   - 结合 G318 真实公路里程差与冬季山路保守均速（高速 76km/h、河谷国道 48km/h、冰雪高海拔垭口段 35km/h）推算到达前方 4000m+ 垭口与备选住宿镇的时刻；
   - 一旦预判翻越前方高危垭口将落入日落前 15 分钟至入夜黑冰期，立即触发 `danger_night_pass` 禁夜翻预警，并推荐垭口前的低海拔富氧落脚镇（如如美竹卡 2640m、康定 2560m、巴塘 2580m、八宿 3280m、波密 2725m）。
"""

from __future__ import annotations

import datetime as dt
import math
import time
from typing import Any


def _hhmm_to_minutes(hhmm: str) -> int:
    try:
        parts = hhmm.strip().split(":")
        h = int(parts[0])
        m = int(parts[1])
        return max(0, min(1439, h * 60 + m))
    except Exception:
        lt = time.localtime()
        return lt.tm_hour * 60 + lt.tm_min


def _minutes_to_hhmm(total_min: float | int) -> str:
    m_int = int(round(float(total_min))) % 1440
    return f"{m_int // 60:02d}:{m_int % 60:02d}"


def _format_duration_cn(minutes: int) -> str:
    m = abs(int(minutes))
    if m < 60:
        return f"{m}分钟"
    h, rem = divmod(m, 60)
    return f"{h}小时{rem:02d}分" if rem > 0 else f"{h}小时"


def classify_sleep_altitude(altitude_m: int | float) -> dict[str, str]:
    """评估单人进藏住宿海拔含氧舒适度等级。"""
    alt = int(round(float(altitude_m or 0)))
    if alt <= 2900:
        return {"grade": "oxygen_rich", "tag": "富氧极佳过夜点", "short": "富氧好睡"}
    if alt <= 3680:
        return {"grade": "moderate_plateau", "tag": "标准高原适应点", "short": "适宜住宿"}
    return {"grade": "high_hypoxia", "tag": "高海拔谨慎过夜(须选弥散供氧)", "short": "高海拔慎住"}


def compute_local_solar_window(
    lat: float,
    lng: float,
    date_obj: dt.date | None = None,
    now_hhmm: str | None = None,
    tz_offset_hours: float = 8.0,
) -> dict[str, Any]:
    """
    100% 离线 NOAA 太阳位置算法：计算指定经纬度与日期的北京时间（UTC+8）日出、黄金光线、日落与彻底天黑（民用昏影终 -6°）时刻。
    """
    d = date_obj or dt.date.today()
    day_of_year = d.timetuple().tm_yday
    now_str = (now_hhmm or time.strftime("%H:%M")).strip()
    now_min = _hhmm_to_minutes(now_str)

    # 均时差 (Equation of Time, 分钟) 与太阳赤纬角 (Declination, 弧度)
    gamma = (2.0 * math.pi / 365.0) * (day_of_year - 1)
    eqtime_min = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2.0 * gamma)
        - 0.040849 * math.sin(2.0 * gamma)
    )
    decl_rad = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2.0 * gamma)
        + 0.000907 * math.sin(2.0 * gamma)
        - 0.002697 * math.cos(3.0 * gamma)
        + 0.001480 * math.sin(3.0 * gamma)
    )

    lat_clamped = max(-65.0, min(65.0, float(lat)))
    phi = math.radians(lat_clamped)
    solar_noon_min = 720.0 - 4.0 * float(lng) - eqtime_min + tz_offset_hours * 60.0

    def _half_day_minutes(sun_alt_deg: float) -> float:
        alt_rad = math.radians(sun_alt_deg)
        denom = max(1e-6, math.cos(phi) * math.cos(decl_rad))
        cos_ha = (math.sin(alt_rad) - math.sin(phi) * math.sin(decl_rad)) / denom
        cos_ha = max(-0.999, min(0.999, cos_ha))
        ha_deg = math.degrees(math.acos(cos_ha))
        return ha_deg * 4.0

    half_sun = _half_day_minutes(-0.833)  # 标准天文日出日落（含大气折射）
    half_civil = _half_day_minutes(-6.0)  # 民用晨昏蒙影（地平线下6°，彻底黑透结冰临界线）

    civil_dawn_min = int(round(solar_noon_min - half_civil))
    sunrise_min = int(round(solar_noon_min - half_sun))
    sunset_min = int(round(solar_noon_min + half_sun))
    civil_dusk_min = int(round(solar_noon_min + half_civil))
    golden_start_min = max(sunrise_min + 60, sunset_min - 38)

    rem_to_sunset = sunset_min - now_min
    rem_to_dark = civil_dusk_min - now_min

    if now_min < civil_dawn_min:
        phase = "night"
        phase_cn = "黎明前极寒暗冰期"
    elif now_min < sunrise_min:
        phase = "predawn"
        phase_cn = "破晓晨光(背阴仍有晨冰)"
    elif now_min < golden_start_min:
        phase = "daytime"
        phase_cn = "白天阳坡行车窗"
    elif now_min <= sunset_min:
        phase = "golden_hour"
        phase_cn = "日照金山黄金窗(即将日落降温)"
    elif now_min <= civil_dusk_min:
        phase = "twilight"
        phase_cn = "日落后余晖抢进镇窗(融雪速冻暗冰)"
    else:
        phase = "night"
        phase_cn = "入夜高危暗冰期"

    is_night_or_predawn = (now_min < civil_dawn_min) or (now_min > civil_dusk_min)

    return {
        "date": d.isoformat(),
        "now_hhmm": _minutes_to_hhmm(now_min),
        "now_min": now_min,
        "civil_dawn_hhmm": _minutes_to_hhmm(civil_dawn_min),
        "sunrise_hhmm": _minutes_to_hhmm(sunrise_min),
        "solar_noon_hhmm": _minutes_to_hhmm(solar_noon_min),
        "golden_hour_start_hhmm": _minutes_to_hhmm(golden_start_min),
        "sunset_hhmm": _minutes_to_hhmm(sunset_min),
        "civil_dusk_hhmm": _minutes_to_hhmm(civil_dusk_min),
        "civil_dawn_min": civil_dawn_min,
        "sunrise_min": sunrise_min,
        "golden_start_min": golden_start_min,
        "sunset_min": sunset_min,
        "civil_dusk_min": civil_dusk_min,
        "remaining_to_sunset_min": rem_to_sunset,
        "remaining_to_dark_min": rem_to_dark,
        "phase": phase,
        "phase_cn": phase_cn,
        "is_night_driving": is_night_or_predawn,
    }


def _segment_speed_kmh(section_name: str, target_node: dict[str, Any]) -> float:
    """估算单段相邻里程碑之间的冬季真实安全均速 (km/h)。"""
    is_expressway = any(k in section_name for k in ("G5", "高速", "林拉"))
    risk = str(target_node.get("winter_ice_risk") or "low")
    alt = int(target_node.get("altitude_m") or 0)
    cat = str(target_node.get("category") or "")

    if is_expressway and risk not in ("high", "extreme"):
        return 78.0
    if risk == "extreme" and (cat in ("pass", "tunnel") or "72拐" in str(target_node.get("name", "")) or "觉巴山" in str(target_node.get("name", ""))):
        return 34.0
    if risk in ("high", "extreme") or (cat == "pass" and alt >= 4200):
        return 41.0
    if alt >= 3800:
        return 48.0
    return 52.0


def _compute_piecewise_ahead_schedule(
    nearest_node: dict[str, Any] | None,
    ahead_nodes: list[dict[str, Any]],
    now_min: int,
    sunset_min: int,
    dusk_min: int,
) -> list[dict[str, Any]]:
    """
    沿路线相邻节点逐段积分推算真实公路里程与冬季分段耗时：
    避免把 150km 外某座垭口的 34km/h 低速错误套用到前段 100km 高原平直草甸巡航路上。
    """
    enriched: list[dict[str, Any]] = []
    cum_road_km = 0.0
    cum_eta_min = 0.0
    prev_node = nearest_node

    for idx, raw_n in enumerate(ahead_nodes):
        sec_text = f"{(prev_node or {}).get('section_name', '')} {raw_n.get('section_name', '')}"
        is_exp = any(k in sec_text for k in ("G5", "高速", "林拉"))
        direct_from_car = float(raw_n.get("direct_dist_km") or 0.0)

        if idx == 0 or prev_node is None:
            seg_km = direct_from_car * (1.16 if is_exp else 1.32)
            if prev_node is not None:
                p_rem = float(prev_node.get("dist_to_lhasa_km") or 0.0)
                t_rem = float(raw_n.get("dist_to_lhasa_km") or 0.0)
                p_off = float(prev_node.get("direct_dist_km") or 0.0)
                if p_rem > t_rem and (p_rem - t_rem) <= 250.0 and p_off <= 15.0:
                    seg_km = max(direct_from_car * 1.05, (p_rem - t_rem) + min(p_off, 6.0))
        else:
            p_rem = float(prev_node.get("dist_to_lhasa_km") or 0.0)
            t_rem = float(raw_n.get("dist_to_lhasa_km") or 0.0)
            if p_rem > t_rem and (p_rem - t_rem) <= 300.0:
                seg_km = p_rem - t_rem
            else:
                # 退化为与上一节点的增量球面距离 × 山路曲折系数
                prev_direct = float(prev_node.get("direct_dist_km") or 0.0)
                seg_km = max(3.0, abs(direct_from_car - prev_direct) * (1.18 if is_exp else 1.35))

        seg_km = max(0.5, seg_km)
        seg_spd = _segment_speed_kmh(sec_text, raw_n)
        seg_min = (seg_km / seg_spd) * 60.0

        cum_road_km += seg_km
        cum_eta_min += seg_min
        eta_int = max(1, int(round(cum_eta_min)))
        arr_min = now_min + eta_int
        eff_avg = round((cum_road_km / max(1.0, cum_eta_min)) * 60.0, 1)
        sleep_meta = classify_sleep_altitude(raw_n.get("altitude_m") or 0)

        enriched.append(
            {
                "id": raw_n.get("id"),
                "route_order": int(raw_n.get("route_order") or 0),
                "name": str(raw_n.get("name") or ""),
                "category": str(raw_n.get("category") or ""),
                "altitude_m": int(raw_n.get("altitude_m") or 0),
                "winter_ice_risk": str(raw_n.get("winter_ice_risk") or "low"),
                "road_km": round(cum_road_km, 1),
                "eta_min": eta_int,
                "est_avg_kmh": eff_avg,
                "arrival_min": arr_min,
                "arrival_hhmm": _minutes_to_hhmm(arr_min),
                "margin_to_sunset_min": sunset_min - arr_min,
                "margin_to_dark_min": dusk_min - arr_min,
                "after_sunset": arr_min >= sunset_min,
                "after_dark": arr_min >= dusk_min,
                "sleep_grade": sleep_meta["grade"],
                "sleep_tag": sleep_meta["tag"],
                "sleep_short": sleep_meta["short"],
            }
        )
        prev_node = raw_n

    return enriched


def evaluate_daylight_and_pass_window(
    lat: float,
    lng: float,
    current_alt_m: float,
    nearest_node: dict[str, Any] | None,
    ahead_nodes: list[dict[str, Any]],
    date_obj: dt.date | None = None,
    now_hhmm: str | None = None,
) -> dict[str, Any]:
    """
    综合推演今日剩余天光、前方第一座高危冰雪垭口过山窗口、以及前方推荐落脚县城的时间余量。
    返回结构直接供：
    - `TelemetryHud` / `RoadbookCard` 右屏一眼可读胶囊展示；
    - `AttentionGatekeeper` 傍晚主动 P1「禁摸黑翻垭口 / 就近住店」语音护航；
    - `query_daylight_and_lodging_plan` AI 语音问答精准报数。
    """
    solar = compute_local_solar_window(lat=lat, lng=lng, date_obj=date_obj, now_hhmm=now_hhmm)
    now_min = int(solar["now_min"])
    sunset_min = int(solar["sunset_min"])
    dusk_min = int(solar["civil_dusk_min"])
    dawn_min = int(solar["civil_dawn_min"])

    enriched_ahead = _compute_piecewise_ahead_schedule(
        nearest_node=nearest_node,
        ahead_nodes=ahead_nodes,
        now_min=now_min,
        sunset_min=sunset_min,
        dusk_min=dusk_min,
    )

    # 1) 识别前方所有高危冰雪垭口 / 悬崖险段（连环垭口承诺区间推演：如芒康/如美之后须连过觉巴山+5130m东达山才到左贡！）
    high_passes_ahead = [
        n
        for n in enriched_ahead
        if n["road_km"] <= 230.0
        and (
            (n["category"] == "pass" and n["altitude_m"] >= 3500)
            or (n["winter_ice_risk"] in ("high", "extreme") and n["altitude_m"] >= 3400)
            or ("72拐" in n["name"] or "七十二拐" in n["name"] or "觉巴山" in n["name"])
        )
    ]

    # 2) 识别前方备选落脚住宿城镇 (city / town)
    lodging_candidates = [n for n in enriched_ahead if n["category"] in ("city", "town") and n["road_km"] <= 290.0]
    next_town = lodging_candidates[0] if lodging_candidates else None
    oxygen_friendly_town = next(
        (t for t in lodging_candidates if t["altitude_m"] <= 3350 and not t["after_dark"]),
        None,
    )

    # 只有当已临近前置小镇 (eta <= 50min) 且处于下午/傍晚决策窗口时，才跨过前置小镇向前预判连环垭口黑冰承诺风险；
    # 白天正午距第一座县城尚远时，不提前跨城误报晚间垭口警报。
    in_afternoon_decision_zone = (now_min >= sunset_min - 180) or (now_min < dawn_min)
    can_look_past_first_town = bool(
        in_afternoon_decision_zone
        and len(lodging_candidates) >= 2
        and high_passes_ahead
        and lodging_candidates[0]["route_order"] < high_passes_ahead[0]["route_order"]
        and lodging_candidates[0]["eta_min"] <= 50
        and not lodging_candidates[0]["after_sunset"]
    )
    post_retreat_town = lodging_candidates[1] if can_look_past_first_town else next_town
    commitment_order_limit = post_retreat_town["route_order"] if post_retreat_town else 9999
    committed_passes = [p for p in high_passes_ahead if p["route_order"] <= commitment_order_limit] or high_passes_ahead[:1]

    # 优先挑出承诺区间内会撞上日落/黑冰的高危垭口（如觉巴山+东达山连翻时，东达山5130m撞上入夜则锁定东达山告警）
    night_hit_passes = [
        p
        for p in committed_passes
        if p["arrival_min"] >= (sunset_min - 22) or (now_min < dawn_min and p["eta_min"] <= 60)
    ]
    next_high_pass = night_hit_passes[-1] if night_hit_passes else (high_passes_ahead[0] if high_passes_ahead else None)

    # 3) 若前方有高危垭口，寻找「翻垭口前可安全就近停宿的退路城镇」（含身后/脚下 <=18km 的刚过县城，或垭口前方的河谷镇）
    retreat_town_before_pass: dict[str, Any] | None = None
    if next_high_pass is not None:
        first_commit_pass_order = committed_passes[0]["route_order"] if committed_passes else next_high_pass["route_order"]
        ahead_before_pass = [
            t
            for t in lodging_candidates
            if t["route_order"] < next_high_pass["route_order"] and not t["after_dark"]
        ]
        # 优先选择进入连环垭口无人区前的最后一个低海拔温暖落脚镇（如如美镇2640m）
        safe_before_chain = [t for t in ahead_before_pass if t["route_order"] <= first_commit_pass_order]
        if safe_before_chain:
            retreat_town_before_pass = safe_before_chain[-1]
        elif ahead_before_pass:
            retreat_town_before_pass = ahead_before_pass[-1]
        elif (
            nearest_node
            and str(nearest_node.get("category") or "") in ("city", "town")
            and float(nearest_node.get("direct_dist_km") or 99.0) <= 18.0
        ):
            sm = classify_sleep_altitude(nearest_node.get("altitude_m") or 0)
            retreat_town_before_pass = {
                "name": str(nearest_node.get("name") or ""),
                "altitude_m": int(nearest_node.get("altitude_m") or 0),
                "road_km": round(float(nearest_node.get("direct_dist_km") or 0.0), 1),
                "eta_min": max(1, int(round(float(nearest_node.get("direct_dist_km") or 1.0) * 1.5))),
                "arrival_hhmm": _minutes_to_hhmm(now_min + 5),
                "sleep_tag": sm["tag"],
                "sleep_short": sm["short"],
            }

    # 4) 核心四级冬季单人天光决策仲裁
    status = "safe_ample"
    level_cls = "ok"
    hud_badge = ""
    advice = ""

    in_evening_or_night = (now_min >= sunset_min - 180) or (now_min < dawn_min)
    pass_hits_dark_zone = bool(night_hit_passes)

    if pass_hits_dark_zone and next_high_pass is not None:
        status = "danger_night_pass"
        level_cls = "danger"
        p_nm = next_high_pass["name"]
        p_alt = next_high_pass["altitude_m"]
        p_arr = next_high_pass["arrival_hhmm"]
        if retreat_town_before_pass:
            r_nm = retreat_town_before_pass["name"]
            r_alt = retreat_town_before_pass["altitude_m"]
            r_short = retreat_town_before_pass["sleep_short"]
            hud_badge = f"🚨 禁夜翻预警：到{p_nm}({p_alt}m)约{p_arr}已入夜结冰 · 建议就近住{r_nm}({r_alt}m)"
            advice = (
                f"当地今日{solar['sunset_hhmm']}日落、{solar['civil_dusk_hhmm']}彻底天黑。"
                f"按冬季山路均速推算，抵达前方高危『{p_nm}({p_alt}m)』约需{_format_duration_cn(next_high_pass['eta_min'])}(约{p_arr})，"
                f"届时背阴弯道融雪极易冻结成透明暗冰！冬驾严禁摸黑翻垭口，强烈建议今晚在垭口前的『{r_nm}(海拔{r_alt}m·{r_short})』落脚休整，明早阳坡天亮再翻山。"
            )
        else:
            dest_t = f"，尽快下撤驶入前方『{next_town['name']}({next_town['altitude_m']}m)』" if next_town else ""
            hud_badge = f"🚨 暗冰夜路预警：{p_nm}({p_alt}m)预计{p_arr}过垭口(日落{solar['sunset_hhmm']}) · 控速勿逗留"
            advice = (
                f"当地{solar['sunset_hhmm']}日落、{solar['civil_dusk_hhmm']}天黑，前方『{p_nm}({p_alt}m)』预计{p_arr}通过，已落入傍晚结冰高危窗！"
                f"若已上山无法退回，请切雪地模式与手动M2/M3低挡控速、取消中途拍照逗留{dest_t}。"
            )
    elif next_town is not None and (next_town["arrival_min"] >= sunset_min - 20 or solar["phase"] in ("twilight", "night")):
        status = "caution_tight_lodging"
        level_cls = "warn"
        t_nm = next_town["name"]
        t_alt = next_town["altitude_m"]
        t_arr = next_town["arrival_hhmm"]
        hud_badge = f"⚠️ 赶镇时间紧：当地{solar['sunset_hhmm']}日落 · 到{t_nm}({t_alt}m)预计{t_arr}"
        advice = (
            f"当地{solar['sunset_hhmm']}日落（{solar['civil_dusk_hhmm']}黑透），距前方落脚点『{t_nm}(海拔{t_alt}m·{next_town['sleep_short']})』"
            f"约{next_town['road_km']:.0f}km（预计{t_arr}到达），天光余量已很紧凑，建议减少停车逗留，抢在路面结晚冰前入城住店。"
        )
    elif solar["phase"] == "golden_hour":
        status = "golden_hour"
        level_cls = "golden"
        rem_dark = max(0, int(solar["remaining_to_dark_min"]))
        town_tail = f" · 距{next_town['name']}{next_town['road_km']:.0f}km" if next_town else ""
        hud_badge = f"🌇 日照金山黄金窗 · {solar['sunset_hhmm']}日落 ({rem_dark}m后天黑){town_tail}"
        advice = (
            f"正值高原日落黄金光线窗口（当地{solar['sunset_hhmm']}日落，{solar['civil_dusk_hhmm']}天黑），"
            "留意雪山日照金山与晚霞，拍完照请在天黑结冰前稳步进镇。"
        )
    else:
        status = "safe_ample"
        level_cls = "ok"
        rem_sun = max(0, int(solar["remaining_to_sunset_min"]))
        rem_str = _format_duration_cn(rem_sun)
        if oxygen_friendly_town and next_town and oxygen_friendly_town["name"] != next_town["name"] and next_town["altitude_m"] >= 3800:
            # 例如在理塘(4014m)附近天光还很充裕，提示可趁天亮翻过去住巴塘(2580m)或如美(2640m)！
            ox = oxygen_friendly_town
            hud_badge = (
                f"🌅 当地{solar['sunset_hhmm']}日落(剩{rem_str}) · 趁天亮可推进至{ox['name']}({ox['altitude_m']}m富氧,约{ox['arrival_hhmm']}到)"
            )
            advice = (
                f"当地今日{solar['sunset_hhmm']}日落（天光还剩{rem_str}）。前方虽先经过高海拔『{next_town['name']}({next_town['altitude_m']}m)』，"
                f"但天光完全来得及在天黑前赶到更低海拔富氧的『{ox['name']}({ox['altitude_m']}m，预计{ox['arrival_hhmm']}到达)』过夜！"
            )
        elif next_town:
            hud_badge = (
                f"🌅 当地{solar['sunset_hhmm']}日落(剩{rem_str}) · 到{next_town['name']}({next_town['altitude_m']}m)约{next_town['arrival_hhmm']} ✅天光充裕"
            )
            advice = (
                f"当地今日{solar['sunset_hhmm']}日落（剩余白昼{rem_str}），预计{next_town['arrival_hhmm']}即可抵达前方『{next_town['name']}(海拔{next_town['altitude_m']}m·{next_town['sleep_short']})』，"
                f"距天黑富余{_format_duration_cn(max(0, next_town['margin_to_dark_min']))}，节奏从容稳健。"
            )
        else:
            hud_badge = f"🌅 当地日落 {solar['sunset_hhmm']} (天黑 {solar['civil_dusk_hhmm']} · 剩 {rem_str})"
            advice = f"当地今日{solar['sunset_hhmm']}日落、{solar['civil_dusk_hhmm']}彻底天黑，当前白昼天光充裕。"

    return {
        "status": status,
        "level_cls": level_cls,
        "should_voice_warn": bool(in_evening_or_night and status in ("danger_night_pass", "caution_tight_lodging")),
        "hud_badge": hud_badge,
        "advice": advice,
        "solar": solar,
        "next_high_pass": next_high_pass,
        "retreat_town_before_pass": retreat_town_before_pass,
        "next_town": next_town,
        "oxygen_friendly_town": oxygen_friendly_town,
        "lodging_candidates": lodging_candidates[:3],
    }
