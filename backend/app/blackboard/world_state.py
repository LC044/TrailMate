"""
世界状态黑板 (WorldStateBlackboard) 与主驾认知负荷估算器 (CognitiveLoadEstimator)：
- 将多路传感器、G318 空间路书、跨天行程进度、慢脑预囤天气路况汇总为内存单例热快照；
- 把 80% 的高频行车提问转化为零额外工具 RTT 的直出上下文；
- 通过近 2 分钟航向角累计偏转度与车速变化实时识别盘山急弯（如怒江 72 拐/觉巴山）高负荷驾驶状态。
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from .driving import DrivingWindow

CognitiveLoadLevel = Literal["low", "medium", "high"]
PersonaStance = Literal["chill_banter", "shared_awe", "focused_buddy"]


def shortest_angle_diff_deg(h1: float, h2: float) -> float:
    """计算两个航向角 [0, 360) 之间的最小夹角绝对值 [0, 180]。"""
    diff = (h2 - h1 + 180.0) % 360.0 - 180.0
    return abs(diff)



class CognitiveLoadEstimator:
    """
    基于连续运动轨迹估算主驾当前注意力负荷：
    - high: 车速 > 95km/h (高速超车) | 近 2 分钟航向角累计偏转 >= 200° 且车速 >= 18km/h (连续发卡弯) | 3秒急刹骤降 >= 25km/h
    - medium: 夜间行车 (19:30~06:00) 或车速 72~95km/h
    - low: 平直缓速巡航或观景停车
    """

    def __init__(self, window_sec: float = 120.0) -> None:
        self.stable_cruise = False
        self.window_sec = window_sec
        self._samples: deque[tuple[float, float, float]] = deque()  # (monotonic_ts, speed_kmh, heading_deg)

    def push_sample(self, speed_kmh: float, heading_deg: float, now_mono: float | None = None, *, night: bool | None = None) -> tuple[CognitiveLoadLevel, float, float]:
        ts = now_mono if now_mono is not None else time.monotonic()
        self._samples.append((ts, float(speed_kmh), float(heading_deg)))
        cutoff = ts - self.window_sec
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()

        yaw_sum = 0.0
        pts = list(self._samples)
        for i in range(1, len(pts)):
            # 静止微漂不计入转向负荷
            if pts[i][1] >= 12.0 or pts[i - 1][1] >= 12.0:
                yaw_sum += shortest_angle_diff_deg(pts[i - 1][2], pts[i][2])

        decel_3s = 0.0
        for old_ts, old_spd, _ in reversed(pts):
            if ts - old_ts <= 3.5:
                decel_3s = max(decel_3s, old_spd - speed_kmh)
            else:
                break

        hour = time.localtime().tm_hour
        minute = time.localtime().tm_min
        is_night = (hour > 19 or (hour == 19 and minute >= 30)) or (hour < 6)

        if night is not None:
            is_night = night
        # Require continuous observations. Speed alone cannot establish a clear road.
        recent = [p for p in pts if ts - p[0] <= 65]
        speeds = [p[1] for p in recent]
        steady = (
            not is_night and yaw_sum < 15 and min(speeds) >= 72 and max(speeds) <= 110
            and max(speeds) - min(speeds) <= 6 and ts - recent[0][0] >= 60
            and all(b[0] - a[0] <= 3 for a, b in zip(recent, recent[1:]))
        )
        if (speed_kmh > 95.0 and not steady) or (yaw_sum >= 200.0 and speed_kmh >= 18.0) or decel_3s >= 25.0:
            level: CognitiveLoadLevel = "high"
        elif is_night or speed_kmh >= 72.0 or yaw_sum >= 110.0:
            level = "medium"
        else:
            level = "low"

        self.stable_cruise = steady and level == "medium"
        return (level, round(yaw_sum, 1), round(decel_3s, 1))

    def reset(self) -> None:
        self.stable_cruise = False
        self._samples.clear()


@dataclass
class WorldStateBlackboard:
    trip_id: str = "202701_xian_lhasa_g318"
    trip_day: int = 1
    local_time_str: str = "12:00"
    is_night_driving: bool = False

    # 空间与海拔态势
    lat: float = 30.0508
    lng: float = 101.9625
    altitude_m: float = 2560.0
    altitude_source: str = "sensor"
    gps_source: str = "unknown"
    gps_fix_fresh: bool = False
    off_route: bool = False
    climb_30m_m: float = 0.0
    current_section: str = "路段待定位"
    destination_name: str = "目的地未设置"
    dist_to_lhasa_km: float = 1825.0
    is_cruise_mode: bool = False
    current_place: str = ""
    current_address: str = ""
    local_weather: str = ""
    temporary_stop: dict | None = None
    nearby: dict = field(default_factory=dict)
    nearest_milestone: dict[str, Any] | None = None
    ahead_milestones: list[dict[str, Any]] = field(default_factory=list)
    nearest_gas: dict[str, Any] | None = None
    nearest_hospital: dict[str, Any] | None = None
    nearest_oxygen_hotel: dict[str, Any] | None = None
    no_photo_zone: bool = False
    daylight_window: dict[str, Any] = field(default_factory=dict)

    # 运动与主驾认知负荷
    speed_kmh: float = 52.0
    heading_deg: float = 275.0
    satellites: int = 16
    continuous_driving_min: float = 0.0
    silence_min: float = 0.0
    yaw_change_2min_deg: float = 0.0
    decel_3s_kmh: float = 0.0
    cognitive_load: CognitiveLoadLevel = "low"
    persona_stance: PersonaStance = "chill_banter"
    stable_cruise: bool = False
    driver_mood_hint: str = "neutral"
    quiet_remaining_min: int = 0

    # 网络与边缘外设态势
    network_tier: str = "L1"
    rtt_ms: int = 65
    available_cameras: list[str] = field(default_factory=lambda: ["front", "left", "right"])
    prefetched_brief: str = ""

    # 最近一次随手记胶囊指针（用于 35 秒内跨轮补充合并）
    recent_capsule_id: int | None = None
    recent_capsule_mono: float = 0.0

    live_views: tuple[str, ...] = ()
    driving: DrivingWindow = field(default_factory=DrivingWindow, repr=False)
    _load_estimator: CognitiveLoadEstimator = field(default_factory=CognitiveLoadEstimator, repr=False)

    def update_from_sensors(
        self,
        telemetry: dict[str, Any],
        route_ctx: dict[str, Any],
        climb_30m: float,
        network_tier: str,
        rtt_ms: int,
        quiet_remaining_min: int,
        last_user_active_mono: float,
        available_cameras: list[str] | None = None,
        prefetched_brief: str = "",
        now_mono: float | None = None,
    ) -> None:
        mono = now_mono if now_mono is not None else time.monotonic()
        lt = time.localtime()
        self.local_time_str = time.strftime("%H:%M", lt)
        self.is_night_driving = (lt.tm_hour > 19 or (lt.tm_hour == 19 and lt.tm_min >= 30)) or (lt.tm_hour < 6)

        if telemetry.get("gps_source") == "mock_g318" and telemetry.get("scenario_name") == "highway":
            self.local_time_str = "10:30"
            self.is_night_driving = False

        self.lat = float(telemetry.get("lat", self.lat))
        self.lng = float(telemetry.get("lng", self.lng))
        self.altitude_m = float(telemetry.get("altitude_m", self.altitude_m))
        self.speed_kmh = float(telemetry.get("speed_kmh", self.speed_kmh))
        self.heading_deg = float(telemetry.get("heading_deg", self.heading_deg))
        self.satellites = int(telemetry.get("satellites", self.satellites))
        self.continuous_driving_min = float(telemetry.get("continuous_driving_min", 0.0))
        if telemetry.get("trip_day"):
            self.trip_day = int(telemetry["trip_day"])

        source = telemetry.get("gps_source", "unknown")
        if source != self.gps_source:
            self._load_estimator.reset()
        self.gps_source = source
        self.gps_fix_fresh = bool(telemetry.get("gps_fix_fresh"))
        self.altitude_source = telemetry.get("altitude_source", "sensor")
        self.off_route = bool(route_ctx.get("off_route"))
        self.climb_30m_m = float(climb_30m)
        self.current_section = str(route_ctx.get("current_section") or self.current_section)
        self.is_cruise_mode = bool(route_ctx.get("cruise_mode"))
        self.current_place = route_ctx.get("current_place", "")
        self.current_address = route_ctx.get("current_address", "")
        self.temporary_stop = route_ctx.get("temporary_stop")
        self.local_weather = route_ctx.get("local_weather", "")
        self.nearby = {key: item for key, item in route_ctx.items() if key.startswith("nearest_") and item}
        if self.is_cruise_mode:
            self.destination_name = str(route_ctx.get("destination_name") or "自由巡航")
            self.dist_to_lhasa_km = 0.0
        else:
            if route_ctx.get("destination_name"):
                self.destination_name = str(route_ctx["destination_name"])
            self.dist_to_lhasa_km = float(route_ctx.get("dist_to_lhasa_km") or self.dist_to_lhasa_km)
        if self.off_route:
            self.dist_to_lhasa_km = 0.0
        self.nearest_milestone = route_ctx.get("nearest")
        self.ahead_milestones = list(route_ctx.get("ahead") or [])
        self.nearest_gas = route_ctx.get("nearest_gas")
        self.nearest_hospital = route_ctx.get("nearest_hospital")
        self.nearest_oxygen_hotel = route_ctx.get("nearest_oxygen_hotel")
        self.no_photo_zone = bool(route_ctx.get("no_photo_zone", False))
        self.daylight_window = dict(route_ctx.get("daylight_window") or {})
        solar_info = self.daylight_window.get("solar") or {}
        if "is_night_driving" in solar_info:
            self.is_night_driving = bool(solar_info["is_night_driving"])

        self.network_tier = network_tier
        self.rtt_ms = rtt_ms
        self.quiet_remaining_min = quiet_remaining_min
        self.silence_min = round(max(0.0, (mono - last_user_active_mono) / 60.0), 1)
        if available_cameras is not None:
            self.available_cameras = available_cameras
        if self.off_route or self.gps_unavailable:
            self.prefetched_brief = ""
        else:
            self.prefetched_brief = prefetched_brief

        if self.gps_unavailable:
            self._load_estimator.reset()
        load_lvl, yaw_sum, decel = self._load_estimator.push_sample(
            self.speed_kmh, self.heading_deg, now_mono=mono, night=self.is_night_driving
        )
        self.stable_cruise = self._load_estimator.stable_cruise
        self.cognitive_load = load_lvl
        self.yaw_change_2min_deg = yaw_sum
        self.decel_3s_kmh = decel
        self.driving.sample(self, mono, telemetry.get("phone_push_age_sec") or 0)
        self.persona_stance = self._derive_persona_stance()

    def _derive_persona_stance(self) -> PersonaStance:
        if self.cognitive_load == "high" or self.driver_mood_hint in ("tired", "mild_ams"):
            return "focused_buddy"
        primary = self.ahead_milestones[0] if self.ahead_milestones else self.nearest_milestone
        if primary:
            dist = float(primary.get("direct_dist_km", 99.0))
            if dist <= 8.0 and primary.get("winter_ice_risk") in ("high", "extreme"):
                return "focused_buddy"
            if dist <= 3.8 and primary.get("category") == "viewpoint":
                return "shared_awe"
        return "chill_banter"

    def mark_recent_capsule(self, capsule_id: int, now_mono: float | None = None) -> None:
        self.recent_capsule_id = capsule_id
        self.recent_capsule_mono = now_mono if now_mono is not None else time.monotonic()

    def get_mergeable_capsule_id(self, window_sec: float = 35.0, now_mono: float | None = None) -> int | None:
        if self.recent_capsule_id is None:
            return None
        mono = now_mono if now_mono is not None else time.monotonic()
        if (mono - self.recent_capsule_mono) <= window_sec:
            return self.recent_capsule_id
        return None

    @property
    def gps_unavailable(self) -> bool:
        return self.gps_source in ("waiting", "phone_push", "usb_serial") and not self.gps_fix_fresh

    def to_prompt_block(self, rich: bool = False) -> str:
        """
        生成世界状态黑板快照：
        - `rich=False` (~160 tokens): 供本地小模型或 L2 极弱网紧凑直出；
        - `rich=True` (~550 tokens): 供 L1 高速云端大模型注入完整的前方里程碑人文典故、冬季控车贴士、最佳摄影机位与三类补给点详情，大幅提升导游与陪伴深度！
        """
        if self.gps_unavailable:
            return (f"[世界状态黑板] Day{self.trip_day} {self.local_time_str} | {self.current_section}。"
                    "没有有效实时定位，坐标、道路、海拔和车速未知，不得按路书、仿真或历史位置推断。")
        ahead_limit = 4 if rich else 2
        ahead_desc = "；".join(
            f"{m['name']}({m['direct_dist_km']}km,海拔{m['altitude_m']}m,暗冰:{m['winter_ice_risk']})"
            for m in self.ahead_milestones[:ahead_limit]
        ) or ("自由巡航(无固定目的地，随性驾驶)" if self.is_cruise_mode else f"{self.destination_name}终点在望")
        route_line = (
            "模式:自由巡航(无固定目的地)"
            if self.is_cruise_mode
            else f"距{self.destination_name}:{int(self.dist_to_lhasa_km)}km"
        )
        if self.temporary_stop:
            route_line = f"临时目的地:{self.temporary_stop['name']}，直线约{self.temporary_stop.get('direct_dist_km', '未知')}公里"
            ahead_desc = "原行程暂挂，到达或取消后恢复"
        gas_desc = f"{self.nearest_gas['name']}({self.nearest_gas['direct_dist_km']}km)" if self.nearest_gas else "未知"
        hosp_desc = (
            f"{self.nearest_hospital['name']}({self.nearest_hospital['direct_dist_km']}km)"
            if self.nearest_hospital
            else "未知"
        )
        oxy_desc = (
            f"{self.nearest_oxygen_hotel['name']}({self.nearest_oxygen_hotel['direct_dist_km']}km)"
            if self.nearest_oxygen_hotel
            else "未知"
        )
        load_cn = {"low": "平直低负荷", "medium": "中负荷", "high": "高负荷(急弯/高速,须精炼)"}[self.cognitive_load]
        prefetch_line = f"\n[预囤前方天气路况] {self.prefetched_brief}" if self.prefetched_brief else ""
        if self.local_weather:
            prefetch_line += f"\n[所在地天气] {self.local_weather}"
        if self.current_place and self.current_place != self.current_section:
            prefetch_line += f"\n[当前位置] {self.current_place}"
        if self.nearby:
            prefetch_line += "\n[周边直线距离，方向和可达性未知] " + "、".join(
                f"{p['name']} {p['direct_dist_km']}km" for p in self.nearby.values()
                if p.get("name") and "direct_dist_km" in p)
        dl_line = ""
        if self.daylight_window:
            sol = self.daylight_window.get("solar") or {}
            dl_line = (
                f"\n[冬季天光与落脚窗] 当地日出:{sol.get('sunrise_hhmm','--:--')} | "
                f"黄金光线:{sol.get('golden_hour_start_hhmm','--:--')} | 日落:{sol.get('sunset_hhmm','--:--')} | "
                f"彻底天黑:{sol.get('civil_dusk_hhmm','--:--')} | 研判:{self.daylight_window.get('advice','')}"
            )
        if self.off_route:
            route_line = "已偏航，无法确定剩余里程"
            ahead_desc = gas_desc = hosp_desc = oxy_desc = "未知"
        altitude = f"{int(self.altitude_m)}m"
        if self.altitude_source == "unknown":
            altitude = "未知"
        elif self.altitude_source == "terrain":
            altitude = "地形估算" + altitude
        elif self.altitude_source == "roadbook":
            altitude = "路书估算" + altitude
        base_block = (
            f"[世界状态黑板] 行程:Day{self.trip_day} {self.local_time_str} | 路段:{self.current_section} | "
            f"禁止猜测所在地名或路况 | 海拔:{altitude}(30min爬升+{int(self.climb_30m_m)}m) | "
            f"车速:{int(self.speed_kmh)}km/h | 驾驶负荷:{load_cn}(2min转向累计{int(self.yaw_change_2min_deg)}°) | "
            f"连续驾驶:{int(self.continuous_driving_min)}min | {route_line} | "
            f"前方节点:{ahead_desc} | 最近92#油站:{gas_desc} | 最近医疗吸氧:{hosp_desc} | 最近供氧住宿:{oxy_desc} | "
            f"可用视角:{','.join(self.available_cameras)} | 网况:{self.network_tier}"
            f"{dl_line}{prefetch_line}"
        )
        if not rich:
            return base_block

        # L1 增强档案：把当前及前方核心节点的路书人文故事、控车技巧与摄影机位一并给足大模型
        dossier_nodes: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        if self.nearest_milestone:
            dossier_nodes.append(self.nearest_milestone)
            seen_names.add(str(self.nearest_milestone.get("name", "")))
        for m in self.ahead_milestones[:3]:
            nm = str(m.get("name", ""))
            if nm and nm not in seen_names:
                dossier_nodes.append(m)
                seen_names.add(nm)

        if not dossier_nodes:
            return base_block

        lines = ["[当前与前方路段深度路书档案]"]
        for node in dossier_nodes:
            seg = f"- {node.get('name','')} (距此{node.get('direct_dist_km',0)}km, 海拔{node.get('altitude_m',0)}m)"
            details = []
            if node.get("cultural_story"):
                details.append(f"人文风物：{node['cultural_story']}")
            if node.get("driving_tips"):
                details.append(f"冬季行车要领：{node['driving_tips']}")
            if node.get("photo_spot_hint"):
                details.append(f"机位建议：{node['photo_spot_hint']}")
            lines.append(f"{seg}：{' ｜ '.join(details)}" if details else seg)
        return base_block + "\n" + "\n".join(lines)

    def to_hud_dict(self) -> dict[str, Any]:
        return {
            "trip_id": self.trip_id,
            "trip_day": self.trip_day,
            "local_time": self.local_time_str,
            "cognitive_load": self.cognitive_load,
            "yaw_change_2min_deg": self.yaw_change_2min_deg,
            "persona_stance": self.persona_stance,
            "available_cameras": self.available_cameras,
            "prefetched_brief": self.prefetched_brief,
            "local_weather": self.local_weather,
            "current_place": self.current_place,
        }
