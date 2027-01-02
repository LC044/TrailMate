"""
VK-162 USB 北斗/GPS 双模 NMEA-0183 串口解析器 + G318 川藏南线多天/发卡弯倍速仿真器。
支持：
- Day 1 ~ Day 10 跨天行程推进仿真；
- 真实航向角计算与怒江七十二拐连续发卡弯高频转向仿真（自动触发高驾驶负荷抑制闲聊）。
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import asdict, dataclass, replace
from typing import Any


@dataclass
class TelemetrySnapshot:
    lat: float = 30.0508
    lng: float = 101.9625
    altitude_m: float = 2560.0
    speed_kmh: float = 52.0
    heading_deg: float = 275.0
    satellites: int = 16
    continuous_driving_min: float = 0.0
    trip_day: int = 1
    simulated: bool = True
    altitude_source: str = "sensor"
    gps_source: str = "mock_g318"  # waiting | phone_push | usb_serial | mock_g318
    phone_device: str = ""
    phone_push_age_sec: int = -1
    scenario_name: str = "zheduoshan"
    forced_network_tier: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _nmea_coord_to_decimal(raw: str, direction: str) -> float | None:
    if not raw or "." not in raw:
        return None
    dot = raw.index(".")
    deg_len = dot - 2
    if deg_len <= 0:
        return None
    degrees = float(raw[:deg_len])
    minutes = float(raw[deg_len:])
    val = degrees + minutes / 60.0
    if direction in ("S", "W"):
        val = -val
    return round(val, 6)


def compute_bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlmb = math.radians(lng2 - lng1)
    y = math.sin(dlmb) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlmb)
    brng = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    return round(brng, 1)


def parse_nmea_sentence(line: str, state: TelemetrySnapshot) -> bool:
    """
    解析标准 NMEA-0183 语句 ($GPGGA / $GNGGA / $GPRMC / $GNRMC / $BDGGA)。
    """
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return False

    body, _checksum = line[1:].split("*", 1)
    parts = body.split(",")
    tag = parts[0]

    if tag.endswith("GGA") and len(parts) >= 10:
        fix_quality = int(parts[6] or "0")
        if fix_quality == 0:
            return False
        lat = _nmea_coord_to_decimal(parts[2], parts[3])
        lng = _nmea_coord_to_decimal(parts[4], parts[5])
        if lat is None or lng is None:
            return False
        state.lat = lat
        state.lng = lng
        if parts[7]:
            state.satellites = int(parts[7])
        if parts[9]:
            state.altitude_m = round(float(parts[9]), 1)
            state.altitude_source = "sensor"
        return True

    if tag.endswith("RMC") and len(parts) >= 9:
        if parts[2] != "A":
            return False
        lat = _nmea_coord_to_decimal(parts[3], parts[4])
        lng = _nmea_coord_to_decimal(parts[5], parts[6])
        if lat is None or lng is None:
            return False
        state.lat = lat
        state.lng = lng
        if parts[7]:
            state.speed_kmh = round(float(parts[7]) * 1.852, 1)
        if parts[8]:
            state.heading_deg = round(float(parts[8]), 1)
        return True

    return False


# 预设五条典型 G318 冬季跨天仿真路线: (lat, lng, alt_m, speed_kmh, forced_net_tier_or_None)
SIM_SCENARIOS: dict[str, dict[str, Any]] = {
    "zheduoshan": {
        "title": "Day2 康定翻越折多山至新都桥 (2560m ➔ 4298m 暗冰垭口)",
        "default_day": 2,
        "hairpin": False,
        "waypoints": [
            (30.0508, 101.9625, 2560, 55, None),
            (30.0610, 101.8950, 3250, 48, None),
            (30.0685, 101.8420, 3880, 42, None),
            (30.0731, 101.8039, 4298, 32, None),
            (30.0580, 101.6620, 3820, 46, None),
            (30.0365, 101.4847, 3460, 58, None),
        ],
    },
    "highway": {
        "title": "白天高速 · 100 km/h 稳定巡航 → 减速出弯 → 恢复",
        "default_day": 1,
        "hairpin": False,
        "waypoints": [
            (34.30, 108.90 - i * 0.068, 410, 100 + i % 2, None) for i in range(6)
        ] + [
            (34.29, 108.51, 412, 62, "L2"),
            (34.26, 108.48, 412, 50, "L3"),
            (34.26, 108.41, 412, 100, None),
        ],
    },
    "litang_cruise": {
        "title": "Day4 理塘毛娅大草原至海子山姊妹湖 (4014m ➔ 4685m 平直巡航接梗)",
        "default_day": 4,
        "hairpin": False,
        "waypoints": [
            (29.9965, 100.2700, 4014, 62, None),
            (30.0420, 99.9650, 4210, 66, None),
            (30.1850, 99.6820, 4520, 54, "L2"),
            (30.2512, 99.5418, 4685, 40, "L2"),
            (30.0056, 99.1085, 2580, 56, None),
        ],
    },
    "dongdashan": {
        "title": "Day5 觉巴山悬崖至东达山全线最高点 (3911m ➔ 5130m 无人区断网)",
        "default_day": 5,
        "hairpin": False,
        "waypoints": [
            (29.6488, 98.2255, 3911, 35, "L2"),
            (29.6820, 98.1280, 4560, 40, "L3"),
            (29.7156, 98.0312, 5130, 28, "L3"),
            (29.6920, 97.9350, 4420, 48, "L2"),
            (29.6715, 97.8408, 3877, 56, None),
        ],
    },
    "nujiang72": {
        "title": "Day6 业拉山接怒江72拐连续发卡弯 (4658m ➔ 2730m 高负荷劈弯)",
        "default_day": 6,
        "hairpin": True,
        "waypoints": [
            (30.1235, 97.2845, 4120, 45, None),
            (30.1782, 97.2568, 4658, 32, "L2"),
            (30.1468, 97.2105, 4150, 28, "L3"),
            (30.0886, 97.1082, 2730, 30, "L3"),
            (30.0532, 96.9185, 3280, 52, None),
        ],
    },
    "sejilashan": {
        "title": "Day8 鲁朗林海翻越色季拉山看南迦巴瓦日照金山 (3385m ➔ 4728m)",
        "default_day": 8,
        "hairpin": False,
        "waypoints": [
            (29.7662, 94.7380, 3385, 52, None),
            (29.6850, 94.6920, 4120, 42, "L2"),
            (29.6105, 94.6535, 4728, 30, None),
            (29.6490, 94.3615, 3000, 60, None),
        ],
    },
}


class GPSService:
    def __init__(
        self,
        run_mode: str = "mock_g318",
        serial_port: str = "COM3",
        baudrate: int = 9600,
        initial_day: int = 1,
        mode: str | None = None,
    ) -> None:
        self.run_mode = run_mode
        self.serial_port = serial_port
        self.baudrate = baudrate
        self.state = TelemetrySnapshot(trip_day=initial_day)
        self.mode = ""
        self.altitude_history: list[dict[str, Any]] = []
        self.serial_connected: bool = False
        self.phone_packets_received: int = 0
        self._last_phone_push_mono: float = 0.0
        self.motion_fix: tuple[float, float | None, float | None] | None = None
        self.mock_parked = False
        self._serial_fix_mono = 0.0
        self._gga_mono = 0.0
        self._gsv: dict[tuple[str, int], tuple[float, int]] = {}
        self._accuracy_m: float | None = None
        self._phone_altitude: tuple[float, float, float, float] | None = None
        self._speed_multiplier: float = 8.0
        self._sim_progress: float = 0.0
        self._hairpin_phase: int = 0
        self._active_route_scenario: dict[str, Any] | None = None
        self._running = False
        self._task: asyncio.Task[None] | None = None

        self.set_mode(mode or ("auto" if run_mode == "mock_g318" else "real"))

    def set_mode(self, mode: str) -> None:
        if mode not in ("real", "simulation", "auto"):
            raise ValueError("invalid GPS mode")
        if self.mode == mode:
            return
        self.mode = mode
        self.motion_fix = None
        self.mock_parked = False
        self.state.forced_network_tier = None
        self._scenario_net_hint = None
        # Keep even a stale physical fix when switching between real and auto.
        if mode != "simulation" and self.state.gps_source in ("phone_push", "usb_serial"):
            return
        self.altitude_history.clear()
        self._serial_fix_mono = self._gga_mono = self._last_phone_push_mono = 0.0
        self._gsv.clear()
        self._accuracy_m = None
        self._phone_altitude = None
        self.state = TelemetrySnapshot(
            trip_day=self.state.trip_day, scenario_name=self.state.scenario_name,
            gps_source="waiting", simulated=False, lat=0, lng=0, altitude_m=0,
            altitude_source="unknown", speed_kmh=0, heading_deg=0, satellites=0,
        )
        if mode != "real":
            self.set_simulation(self.state.scenario_name, self._speed_multiplier)

    def get_scenarios_catalog(self) -> dict[str, str]:
        catalog: dict[str, str] = {}
        if self._active_route_scenario and len(self._active_route_scenario.get("waypoints") or []) >= 2:
            catalog["active_route"] = str(self._active_route_scenario["title"])
        for k, v in SIM_SCENARIOS.items():
            catalog[k] = str(v["title"])
        return catalog

    def sync_active_route(
        self,
        trip_title: str,
        route_nodes: list[dict[str, Any]],
        polyline: list[list[float]] | None = None,
        activate: bool = False,
    ) -> dict[str, Any]:
        """
        将任意自定义旅程/全国模板路线动态编译为桌面可倍速试跑的仿真剧本 (`active_route`)：
        - 自动将路线几何折线与里程碑真实海拔插值对齐，并根据折线转向角动态调节巡航/弯道仿真车速；
        - 彻底解除桌面仿真器对 G318 单一路线的耦合！
        """
        valid_nodes = [
            n for n in (route_nodes or []) if abs(float(n.get("lat") or 0.0)) > 0.1 and abs(float(n.get("lng") or 0.0)) > 0.1
        ]
        poly = [
            [float(p[0]), float(p[1])]
            for p in (polyline or [])
            if len(p) >= 2 and abs(float(p[0])) > 0.1 and abs(float(p[1])) > 0.1
        ]
        if len(poly) < 2 and len(valid_nodes) >= 2:
            poly = [[float(n["lat"]), float(n["lng"])] for n in valid_nodes]

        if len(poly) < 2:
            self._active_route_scenario = None
            if self.state.scenario_name == "active_route":
                self.state.scenario_name = "highway"
                self._sim_progress = 0.
            return {"ready": False, "waypoint_count": 0}

        # 控制仿真采样点在 24~96 个之间，兼顾弯道还原度与桌面试跑节奏
        max_pts = 72
        if len(poly) > max_pts:
            stride = (len(poly) - 1) / float(max_pts - 1)
            sampled = [poly[min(len(poly) - 1, int(round(i * stride)))] for i in range(max_pts)]
        else:
            sampled = poly

        def _interp_alt(lat_v: float, lng_v: float) -> float:
            if not valid_nodes:
                return 500.0
            best_n = min(
                valid_nodes,
                key=lambda n: (float(n["lat"]) - lat_v) ** 2 + (float(n["lng"]) - lng_v) ** 2,
            )
            return float(best_n.get("altitude_m") or 500.0)

        wps: list[tuple[float, float, float, float, str | None]] = []
        for i, (p_lat, p_lng) in enumerate(sampled):
            alt_v = round(_interp_alt(p_lat, p_lng), 1)
            spd_v = 64.0
            if 0 < i < len(sampled) - 1:
                b_in = compute_bearing_deg(sampled[i - 1][0], sampled[i - 1][1], p_lat, p_lng)
                b_out = compute_bearing_deg(p_lat, p_lng, sampled[i + 1][0], sampled[i + 1][1])
                turn_deg = abs((b_out - b_in + 180.0) % 360.0 - 180.0)
                if turn_deg >= 35.0:
                    spd_v = 34.0
                elif alt_v >= 4000:
                    spd_v = 46.0
            wps.append((round(p_lat, 6), round(p_lng, 6), alt_v, spd_v, None))

        short_title = (trip_title or "当前规划路线").strip()[:22]
        self._active_route_scenario = {
            "title": f"🚗 当前路线试跑 {short_title}",
            "default_day": self.state.trip_day,
            "hairpin": False,
            "waypoints": wps,
        }
        if activate and self.state.simulated:
            self.set_simulation("active_route", speed_multiplier=self._speed_multiplier)
        return {"ready": True, "waypoint_count": len(wps), "title": self._active_route_scenario["title"]}

    def set_trip_day(self, day: int) -> int:
        self.state.trip_day = max(1, int(day))
        return self.state.trip_day

    def _resolve_scenario(self, name: str | None = None) -> dict[str, Any]:
        target = name or self.state.scenario_name
        if target == "active_route" and self._active_route_scenario:
            return self._active_route_scenario
        if target in SIM_SCENARIOS:
            return SIM_SCENARIOS[target]
        return SIM_SCENARIOS["zheduoshan"]

    def set_simulation(
        self,
        scenario: str,
        speed_multiplier: float = 8.0,
        sync_default_day: bool = False,
    ) -> dict[str, Any]:
        if self.mode == "real":
            raise ValueError("simulation disabled in real GPS mode")
        if scenario == "active_route" and self._active_route_scenario:
            self.state.scenario_name = "active_route"
            self._sim_progress = 0.0
            scen_obj = self._active_route_scenario
        elif scenario in SIM_SCENARIOS:
            self.state.scenario_name = scenario
            self._sim_progress = 0.0
            scen_obj = SIM_SCENARIOS[scenario]
            if sync_default_day:
                self.state.trip_day = int(scen_obj.get("default_day", self.state.trip_day))
        else:
            scen_obj = self._resolve_scenario()

        self._speed_multiplier = max(1.0, min(60.0, speed_multiplier))
        self.altitude_history.clear()
        self._last_phone_push_mono = 0.0
        self._phone_altitude = None
        self.state.simulated = True
        self.state.gps_source = "mock_g318"
        self.state.phone_push_age_sec = -1
        # 切换剧本瞬间立刻对齐首帧坐标海拔，无需苦等下一个 1s tick
        self.step_simulation_once(tick_sec=0.0)
        return {
            "scenario": self.state.scenario_name,
            "title": scen_obj["title"],
            "speed_multiplier": self._speed_multiplier,
            "trip_day": self.state.trip_day,
        }

    def set_forced_network_tier(self, tier: str | None) -> None:
        self.state.forced_network_tier = tier if tier in ("L1", "L2", "L3") else None

    def is_phone_push_active(self, now_mono: float | None = None, stale_sec: float = 60.0) -> bool:
        if self._last_phone_push_mono <= 0:
            return False
        now = now_mono if now_mono is not None else time.monotonic()
        return (now - self._last_phone_push_mono) <= stale_sec

    def ingest_phone_gps(
        self,
        lat: float,
        lng: float,
        altitude_m: float | None = None,
        speed_kmh: float | None = None,
        heading_deg: float | None = None,
        satellites: int | None = None,
        device_id: str = "mobile",
        fallback_altitude_m: float | None = None,
        now_mono: float | None = None,
        accuracy_m: float | None = None,
        terrain_altitude_m: float | None = None,
    ) -> dict[str, Any]:
        """
        接收车内手机/平板 (如开源 GPSLogger / Traccar / 网页直推) 离线北斗/GPS 遥测包：
        - 无需公网，局域网毫秒级接管 HUD 海拔、路书围栏与发卡弯负荷计算；
        - 若手机未上报航向或车速，自动基于前后坐标点球面位移推算；若深峡谷无海拔则由离线路书平滑兜底。
        """
        if self.mode == "simulation":
            return {"ok": False, "ignored": True, "reason": "simulation"}
        now = now_mono if now_mono is not None else time.monotonic()
        had_prev_phone = self.state.gps_source == "phone_push" and self._last_phone_push_mono > 0
        prev_lat, prev_lng = self.state.lat, self.state.lng
        dt = (now - self._last_phone_push_mono) if had_prev_phone else 0.0

        # 计算两点球面距离 (km)
        r = 6371.0088
        p1, p2 = math.radians(prev_lat), math.radians(lat)
        dp, dl = math.radians(lat - prev_lat), math.radians(lng - prev_lng)
        a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
        dist_km = 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)) if had_prev_phone else 0.0

        self.state.lat = round(float(lat), 6)
        self.state.lng = round(float(lng), 6)

        if self.state.gps_source != "phone_push":
            self.altitude_history.clear()
            self.state.heading_deg = 0.0
            self.state.satellites = 0
            self._scenario_net_hint = None
            self.state.forced_network_tier = None
        if not had_prev_phone or self.state.phone_device != (device_id or "mobile"):
            self._phone_altitude = None
        if self._phone_altitude:
            _, old_lat, old_lng, _ = self._phone_altitude
            separation_m = 111_320 * math.hypot(lat - old_lat, (lng - old_lng) * math.cos(p2))
            if separation_m > 50:
                self._phone_altitude = None
        used_roadbook_alt = False
        if altitude_m is not None and math.isfinite(altitude_m):
            self.state.altitude_source = "sensor"
            self.state.altitude_m = round(float(altitude_m), 1)
            self._phone_altitude = (now, lat, lng, self.state.altitude_m)
        elif terrain_altitude_m is not None and math.isfinite(terrain_altitude_m):
            self.state.altitude_m = float(terrain_altitude_m)
            self.state.altitude_source = "terrain"
        elif fallback_altitude_m is not None and fallback_altitude_m > 0:
            self.state.altitude_m = round(float(fallback_altitude_m), 1)
            used_roadbook_alt = True
            self.state.altitude_source = "roadbook"
        else:
            self.state.altitude_m = 0.0
            self.state.altitude_source = "unknown"

        if speed_kmh is not None and speed_kmh >= 0:
            self.state.speed_kmh = round(float(speed_kmh), 1)
        elif had_prev_phone and 2.5 <= dt <= 30.0 and dist_km >= 0.025:
            est_spd = min(160.0, dist_km / (dt / 3600.0))
            self.state.speed_kmh = round(est_spd if est_spd >= 3.0 else 0.0, 1)
        else:
            self.state.speed_kmh = 0.0

        if heading_deg is not None and 0.0 <= heading_deg <= 360.0:
            self.state.heading_deg = round(float(heading_deg) % 360.0, 1)
        elif had_prev_phone and dist_km >= 0.025:
            self.state.heading_deg = compute_bearing_deg(prev_lat, prev_lng, lat, lng)

        if satellites is not None and satellites > 0:
            self.state.satellites = int(satellites)

        self._accuracy_m = accuracy_m if accuracy_m and 0 < accuracy_m < math.inf else None
        self._gsv.clear()
        self.motion_fix = (
            now,
            self.state.speed_kmh if speed_kmh is not None and speed_kmh >= 0 else None,
            self.state.heading_deg if (heading_deg is not None and 0 <= heading_deg <= 360)
            or (had_prev_phone and dist_km >= 0.025 and dt <= 5) else None,
        )
        self._last_phone_push_mono = now
        self.phone_packets_received += 1
        self.state.simulated = False
        self.state.gps_source = "phone_push"
        self.state.phone_device = device_id or "mobile"
        self.state.phone_push_age_sec = 0
        self._record_history()

        return {
            "ok": True,
            "gps_source": "phone_push",
            "altitude_source": self.state.altitude_source,
            "device_altitude_provided": self.state.altitude_source == "sensor",
            "lat": self.state.lat,
            "lng": self.state.lng,
            "altitude_m": self.state.altitude_m,
            "speed_kmh": self.state.speed_kmh,
            "heading_deg": self.state.heading_deg,
            "used_roadbook_altitude_fallback": used_roadbook_alt,
            "packets_received": self.phone_packets_received,
        }

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._sim_loop())
            while self._running:
                if self.mode != "simulation":
                    await self._serial_loop()
                await asyncio.sleep(1 if self.mode == "simulation" else 5)

    def _read_gsv(self, line: str) -> None:
        """GSV 可分多帧发送。仅更新信号，不把它计作定位或轨迹点。"""
        body, _, checksum = line.strip().partition("*")
        if not body.startswith("$") or len(checksum) != 2:
            return
        xor = 0
        for char in body[1:]:
            xor ^= ord(char)
        parts = body[1:].split(",")
        tag = parts[0]
        if checksum.upper() != f"{xor:02X}" or len(tag) != 5 or not tag.endswith("GSV"):
            return
        now = time.monotonic()
        # 每组为卫星号、仰角、方位角、信噪比。末尾可另有信号 ID。
        for i in range(4, len(parts) - 3, 4):
            try:
                satellite = int(parts[i])
                snr = int(parts[i + 3] or 0)
            except ValueError:
                continue
            key = (tag, satellite)
            if 0 < snr <= 99:
                self._gsv[key] = (now, snr)
            else:
                self._gsv.pop(key, None)

    def hud_telemetry(self) -> dict[str, Any]:
        tel = self.state.to_dict()
        # Display-only. Never promote the previous measurement to a live fix or archive it.
        tel["last_measured_altitude_m"] = None
        if self.state.gps_source == "phone_push" and self._phone_altitude:
            measured_at, _, _, altitude = self._phone_altitude
            if 0 <= time.monotonic() - measured_at <= 120:
                tel["last_measured_altitude_m"] = altitude
        tel.update(gps_mode=self.mode, gps_snr_db=None, gps_accuracy_m=None, gps_fix_fresh=self.fix_fresh)
        if self.state.gps_source in ("waiting", "usb_serial") and self.serial_connected:
            now = time.monotonic()
            cutoff = now - 12
            self._gsv = {k: v for k, v in self._gsv.items() if v[0] >= cutoff}
            strongest = sorted((snr for _, snr in self._gsv.values()), reverse=True)[:4]
            if strongest:
                tel["gps_snr_db"] = round(sum(strongest) / len(strongest), 1)
        elif self.state.gps_source == "phone_push" and self.fix_fresh:
            tel["gps_accuracy_m"] = self._accuracy_m
        return tel

    async def _serial_loop(self) -> None:
        ser = None
        try:
            import serial  # type: ignore

            def _read_port() -> serial.Serial:
                return serial.Serial(self.serial_port, self.baudrate, timeout=1.0)

            ser = await asyncio.to_thread(_read_port)
            self.serial_connected = True
            while self._running and self.mode != "simulation":
                raw = await asyncio.to_thread(ser.readline)
                if self.mode == "simulation" or self.is_phone_push_active(stale_sec=30):
                    continue
                line = raw.decode("ascii", errors="ignore")
                if "GSV," in line:
                    self._read_gsv(line)
                    continue
                self._accept_serial_fix(line)
        except Exception:
            # Retry in the supervisor. An unavailable port never selects mock GPS.
            pass
        finally:
            self.serial_connected = False
            if ser is not None:
                try:
                    ser.close()
                except OSError:
                    pass

    def _accept_serial_fix(self, line: str) -> None:
        if self.mode == "simulation" or self.is_phone_push_active(stale_sec=30):
            return
        switching = self.state.gps_source != "usb_serial"
        candidate = replace(self.state)
        if switching:
            candidate = TelemetrySnapshot(
                trip_day=self.state.trip_day, simulated=False, gps_source="usb_serial",
                altitude_source="unknown", altitude_m=0, speed_kmh=0, heading_deg=0, satellites=0,
            )
        if not parse_nmea_sentence(line, candidate):
            return
        if not (-90 <= candidate.lat <= 90 and -180 <= candidate.lng <= 180):
            return
        if not all(math.isfinite(x) for x in (candidate.speed_kmh, candidate.heading_deg, candidate.altitude_m)):
            return
        if switching:
            self.altitude_history.clear()
            self._scenario_net_hint = None
            self._last_phone_push_mono = 0.0
        self.state = candidate
        if "GGA," in line:
            self._gga_mono = time.monotonic()
        if "RMC," in line:
            self._serial_fix_mono = time.monotonic()
            fields = line.split(",")
            self.motion_fix = (self._serial_fix_mono, candidate.speed_kmh if fields[7] else None,
                               candidate.heading_deg if fields[8] else None)
        self._record_history()

    @property
    def fix_fresh(self) -> bool:
        if self.state.gps_source == "phone_push":
            return self.is_phone_push_active(stale_sec=30)
        if self.state.gps_source == "usb_serial":
            last = max(self._serial_fix_mono, self._gga_mono)
            return self.serial_connected and last > 0 and time.monotonic() - last < 10
        return self.state.simulated and self.mode != "real"

    @property
    def driving_clock_scale(self) -> float:
        return max(1.0, self._speed_multiplier * 0.5) if self.state.simulated else 1.0

    def step_simulation_once(self, tick_sec: float = 1.0) -> TelemetrySnapshot:
        """单步推进当前仿真剧本（支持 active_route 任意自定义路线及 G318 经典险段）。"""
        if not self.state.simulated:
            return self.state
        self.state.altitude_source = "simulation"
        if self.mock_parked:
            self.motion_fix = (time.monotonic(), 0.0, None)
            self.state.speed_kmh = 0
            return self.state
        scen = self._resolve_scenario()
        wps = scen["waypoints"]
        seg_count = max(1, len(wps) - 1)
        if tick_sec > 0:
            step = (tick_sec / 45.0) * (self._speed_multiplier / 5.0)
            self._sim_progress += step
            if self._sim_progress >= seg_count:
                self._sim_progress = 0.0

        idx = min(int(self._sim_progress), seg_count - 1)
        frac = self._sim_progress - idx
        w0, w1 = wps[idx], wps[min(idx + 1, len(wps) - 1)]

        self.state.lat = round(w0[0] + (w1[0] - w0[0]) * frac, 6)
        self.state.lng = round(w0[1] + (w1[1] - w0[1]) * frac, 6)
        self.state.altitude_m = round(w0[2] + (w1[2] - w0[2]) * frac, 1)
        self.state.speed_kmh = round(w0[3] + (w1[3] - w0[3]) * frac, 1)
        self.state.satellites = 18 if w1[4] != "L3" else 11

        base_bearing = compute_bearing_deg(w0[0], w0[1], w1[0], w1[1])
        if scen.get("hairpin"):
            # 模拟怒江 72 拐“之”字形连续 180° 发卡弯航向摆动
            self._hairpin_phase += 1
            swing = 75.0 if (self._hairpin_phase % 2 == 0) else -75.0
            self.state.heading_deg = round((base_bearing + swing) % 360.0, 1)
        else:
            self.state.heading_deg = base_bearing

        if self.state.forced_network_tier is None:
            self._scenario_net_hint = w1[4] if frac > 0.4 else w0[4]
        else:
            self._scenario_net_hint = self.state.forced_network_tier

        self.motion_fix = (time.monotonic(), self.state.speed_kmh, self.state.heading_deg)
        self._record_history()
        return self.state

    async def _sim_loop(self) -> None:
        while self._running:
            if self.state.gps_source == "phone_push":
                self.state.phone_push_age_sec = int(time.monotonic() - self._last_phone_push_mono)
            elif self.state.simulated:
                self.step_simulation_once()
            await asyncio.sleep(1)

    def get_network_hint(self) -> str | None:
        if self.state.forced_network_tier:
            return self.state.forced_network_tier
        return getattr(self, "_scenario_net_hint", None)

    def _record_history(self) -> None:
        now_label = time.strftime("%H:%M:%S")
        self.altitude_history.append(
            {
                "time": now_label,
                "altitude_m": self.state.altitude_m,
                "speed_kmh": self.state.speed_kmh,
            }
        )
        if len(self.altitude_history) > 90:
            self.altitude_history = self.altitude_history[-90:]
