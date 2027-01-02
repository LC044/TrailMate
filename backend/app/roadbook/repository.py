"""
G5 + G318 离线路书空间检索引擎（Haversine 毫秒级球面距离匹配 + 海拔爬升统计 + 高德在线增强）。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from ..memory.trip_state import connect_memory_db
from .weather import WeatherRouter
from .china_geo_catalog import NATIONWIDE_CHINA_GEO_DICT, UNIVERSAL_SAFETY_KB, point_to_polyline_min_dist_km
from .daylight_planner import compute_local_solar_window, evaluate_daylight_and_pass_window


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两点间 WGS-84 球面距离（公里）。"""
    r = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class NearbyMilestone:
    id: int
    route_order: int
    name: str
    category: str
    section_name: str
    lat: float
    lng: float
    altitude_m: int
    dist_to_lhasa_km: float
    winter_ice_risk: str
    driving_tips: str
    cultural_story: str
    photo_spot_hint: str
    geofence_radius_km: float
    visited_at: str | None
    direct_dist_km: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RoadbookRepository:
    def __init__(
        self,
        db_path: Path,
        amap_key: str = "",
        active_trip_id: str = "202701_xian_lhasa_g318",
    ) -> None:
        self.db_path = db_path
        self.amap_key = amap_key
        self.weather = WeatherRouter(self)
        self.active_trip_id: str = active_trip_id
        self.route_mode: str = "preset_g318"
        self.destination_name: str = "拉萨"
        self._amap_lock = asyncio.Lock()
        self._last_amap_mono: float = 0.0
        self._adcode_cache: dict[str, tuple[str, str]] = {}

    def sync_trip_mode(self, trip_id: str, route_mode: str, destination_name: str) -> None:
        self.active_trip_id = trip_id
        self.route_mode = route_mode or "preset_g318"
        if self.route_mode == "cruise":
            self.destination_name = "自由巡航"
        else:
            self.destination_name = destination_name or "终点"

    def nearby_altitude(self, lat, lng):
        """Independent fallback for a missing GPS altitude. Never inject a route waypoint."""
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT lat,lng,altitude_m FROM milestones
                UNION ALL SELECT lat,lng,altitude_m FROM custom_milestones WHERE trip_id=?
            """, (self.active_trip_id,))
            point = min(((haversine_km(lat, lng, *row[:2]), row[2]) for row in rows if row[2] > 0),
                        default=None)
        return float(point[1]) if point and point[0] <= 3 else None

    def restricted(self, conn, lat, lng):
        # Check all nearby marked areas, even if the nearest waypoint is unrelated.
        rows = conn.execute("""
            SELECT name,driving_tips,lat,lng,geofence_radius_km FROM milestones
            UNION ALL SELECT name,driving_tips,lat,lng,geofence_radius_km FROM custom_milestones
            WHERE trip_id=?
        """, (self.active_trip_id,))
        return any(
            re.search("禁拍|严禁拍照|军事|公安检查站|入藏检查站|安检车道", f"{n['name']} {n['driving_tips']}")
            and haversine_km(lat, lng, n["lat"], n["lng"]) <= max(3.2, n["geofence_radius_km"] or 0)
            for n in rows
        )

    def cruise_context(
        self, lat: float, lng: float, current_alt_m: float = 0.0, now_hhmm=None, date_obj=None
    ) -> dict[str, Any]:
        """自由巡航模式（无固定目的地）：不套用任何规划路线/里程碑走廊，仅返回实时定位与就近补给。"""
        solar = compute_local_solar_window(lat, lng, date_obj=date_obj, now_hhmm=now_hhmm)
        with self._connect() as conn:
            restricted = self.restricted(conn, lat, lng)
            try:
                service_rows = [dict(r) for r in conn.execute("SELECT * FROM services")]
                service_rows.extend(dict(r) for r in conn.execute(
                    "SELECT * FROM trip_corridor_pois WHERE trip_id=?", (self.active_trip_id,)))
            except Exception:
                service_rows = []
        merged_services: list[dict[str, Any]] = []
        for s_item in service_rows:
            sd = round(haversine_km(lat, lng, float(s_item["lat"]), float(s_item["lng"])), 1)
            if sd <= 60.0:
                merged_services.append({**s_item, "direct_dist_km": sd})
        merged_services.sort(key=lambda x: x["direct_dist_km"])
        nearest_gas = next((s for s in merged_services if s["service_type"] == "gas_92"), None)
        nearest_charger = next((s for s in merged_services if s["service_type"] == "ev_charger"), None)
        nearest_hospital = next((s for s in merged_services if s["service_type"] == "hospital"), None)
        nearest_hotel = next((s for s in merged_services if s["service_type"] == "oxygen_hotel"), None)
        return {
            "cruise_mode": True,
            "current_section": "自由巡航",
            "destination_name": "自由巡航",
            "estimated_altitude_m": round(current_alt_m) if current_alt_m > 0 else 0.0,
            "dist_to_lhasa_km": 0.0,
            "nearest": None,
            "ahead": [],
            "nearest_gas": nearest_gas,
            "nearest_charger": nearest_charger,
            "nearest_hospital": nearest_hospital,
            "nearest_oxygen_hotel": nearest_hotel,
            "corridor_offset_km": 0.0,
            "route_progress_pct": 0.0,
            "off_route": False,
            "off_route_hint": "",
            "no_photo_zone": restricted,
            "daylight_window": {"solar": solar, "status": solar["phase"], "should_voice_warn": False,
                                "advice": f"当地日落约{solar['sunset_hhmm']}，未规划路线，无法推算到达时间。"},
        }

    def _connect(self) -> sqlite3.Connection:
        return connect_memory_db(self.db_path)

    def get_route_context(
        self,
        lat: float,
        lng: float,
        current_alt_m: float = 0.0,
        now_hhmm: str | None = None,
        date_obj: Any = None,
    ) -> dict[str, Any]:
        """
        根据当前实时 GPS 经纬度，快速定位当前所处 G318 区间、最近节点、前方即将到达的 3 个里程碑与最近加油站/医院。
        全程纯本地 SQLite 计算，耗时 < 2ms，100% 离线可用。
        """
        if self.route_mode == "cruise":
            return self.cruise_context(lat, lng, current_alt_m, now_hhmm, date_obj)
        with self._connect() as conn:
            is_no_photo_zone = self.restricted(conn, lat, lng)
            rows = []
            if self.route_mode == "custom":
                try:
                    rows = conn.execute(
                        "SELECT * FROM custom_milestones WHERE trip_id = ? ORDER BY route_order ASC",
                        (self.active_trip_id,),
                    ).fetchall()
                except Exception:
                    rows = []
            if not rows and self.route_mode != "custom":
                try:
                    rows = conn.execute("SELECT * FROM milestones ORDER BY route_order ASC").fetchall()
                except Exception:
                    rows = []
            try:
                service_rows = [dict(r) for r in conn.execute("SELECT * FROM services").fetchall()]
            except Exception:
                service_rows = []
            try:
                corridor_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM trip_corridor_pois WHERE trip_id = ?",
                        (self.active_trip_id,),
                    ).fetchall()
                ]
            except Exception:
                corridor_rows = []
            try:
                geom_row = conn.execute(
                    "SELECT polyline_json FROM route_geometries WHERE trip_id = ?",
                    (self.active_trip_id,),
                ).fetchone()
            except Exception:
                geom_row = None

        if not rows:
            return {
                "current_section": "未知路段",
                "no_photo_zone": is_no_photo_zone,
                "daylight_window": {"solar": compute_local_solar_window(lat, lng, date_obj, now_hhmm)},
                "nearest": None,
                "ahead": [],
                "services_ahead": [],
                "off_route": False,
                "corridor_offset_km": 0.0,
                "route_progress_pct": 0.0,
            }

        milestones: list[NearbyMilestone] = []
        for r in rows:
            d = haversine_km(lat, lng, r["lat"], r["lng"])
            milestones.append(
                NearbyMilestone(
                    id=r["id"],
                    route_order=r["route_order"],
                    name=r["name"],
                    category=r["category"],
                    section_name=r["section_name"],
                    lat=r["lat"],
                    lng=r["lng"],
                    altitude_m=r["altitude_m"],
                    dist_to_lhasa_km=r["dist_to_lhasa_km"] or 0.0,
                    winter_ice_risk=r["winter_ice_risk"] or "low",
                    driving_tips=r["driving_tips"] or "",
                    cultural_story=r["cultural_story"] or "",
                    photo_spot_hint=r["photo_spot_hint"] or "",
                    geofence_radius_km=r["geofence_radius_km"] or 3.0,
                    visited_at=r["visited_at"],
                    direct_dist_km=round(d, 2),
                )
            )

        # 环线 / 往返路线防跳点顺序仲裁：避免起终点同城的大环线刚发车就误跳到终点最后节点
        min_d = min(m.direct_dist_km for m in milestones)
        max_visited_order = max((m.route_order for m in milestones if m.visited_at), default=0)
        total_ms = len(milestones)
        close_candidates = [m for m in milestones if m.direct_dist_km <= min_d + 4.5]
        if len(close_candidates) > 1 and total_ms >= 3:
            if max_visited_order >= max(2, total_ms // 2):
                forward_cands = [m for m in close_candidates if m.route_order >= max_visited_order]
                nearest = min(forward_cands or close_candidates, key=lambda m: (m.direct_dist_km, m.route_order))
            else:
                anchor_ord = max(1, max_visited_order)
                nearest = min(
                    close_candidates,
                    key=lambda m: (
                        abs(m.route_order - anchor_ord) > max(2, total_ms // 2),
                        m.direct_dist_km,
                        m.route_order,
                    ),
                )
        else:
            nearest = min(milestones, key=lambda m: m.direct_dist_km)

        # 前方节点：按路线推进序号 >= 最近节点（若已极近 <1.5km 则取后续节点）
        start_order = nearest.route_order if nearest.direct_dist_km > 1.5 else nearest.route_order + 1
        ahead_all = [m for m in milestones if m.route_order >= start_order]
        ahead = ahead_all[:4]

        # 合并当前旅程专属走廊离线补给包 (`trip_corridor_pois`) 与内置补给站（非 G318 自定义路线过滤 240km 外的异地站点）
        merged_services: list[dict[str, Any]] = []
        seen_svc: set[tuple[str, str]] = set()
        for c_item in corridor_rows:
            key = (str(c_item.get("service_type") or ""), str(c_item.get("name") or ""))
            if key in seen_svc:
                continue
            seen_svc.add(key)
            sd = round(haversine_km(lat, lng, float(c_item["lat"]), float(c_item["lng"])), 1)
            merged_services.append({**c_item, "direct_dist_km": sd})

        for s_item in service_rows:
            sd = round(haversine_km(lat, lng, float(s_item["lat"]), float(s_item["lng"])), 1)
            if self.route_mode == "custom" and sd > 240.0 and corridor_rows:
                continue
            key = (str(s_item.get("service_type") or ""), str(s_item.get("name") or ""))
            if key in seen_svc:
                continue
            seen_svc.add(key)
            merged_services.append({**s_item, "direct_dist_km": sd})

        merged_services.sort(key=lambda x: x["direct_dist_km"])

        nearest_gas = next((s for s in merged_services if s["service_type"] == "gas_92"), None)
        nearest_charger = next((s for s in merged_services if s["service_type"] == "ev_charger"), None)
        nearest_hospital = next((s for s in merged_services if s["service_type"] == "hospital"), None)
        nearest_hotel = next((s for s in merged_services if s["service_type"] == "oxygen_hotel"), None)

        # 规划走廊偏航垂距与全线进度百分比计算
        poly_pts: list[list[float]] = []
        if geom_row and geom_row["polyline_json"]:
            try:
                loaded_poly = json.loads(geom_row["polyline_json"])
                if isinstance(loaded_poly, list) and len(loaded_poly) >= 2:
                    poly_pts = loaded_poly
            except Exception:
                poly_pts = []
        if len(poly_pts) < 2:
            poly_pts = [[m.lat, m.lng] for m in milestones]

        corridor_offset_km, route_progress = point_to_polyline_min_dist_km(lat, lng, poly_pts)
        off_route_limit_km = 18.0 if len(poly_pts) >= 15 else 38.0
        is_off_route = bool(len(poly_pts) >= 2 and corridor_offset_km > off_route_limit_km)
        off_route_hint = (
            f"当前偏离规划走廊约 {corridor_offset_km:.0f}km，可口头说『按现在位置重新规划去{self.destination_name}』"
            if is_off_route
            else ""
        )

        effective_alt = round(current_alt_m) if current_alt_m or is_off_route else nearest.altitude_m
        if is_off_route:
            ahead = []
            ahead_all = []
            nearest_gas = nearest_charger = nearest_hospital = nearest_hotel = None

        # 当地真实天文日落与「禁摸黑翻 4000m 垭口 / 天黑前到镇」时间窗推演
        daylight_window = evaluate_daylight_and_pass_window(
            lat=lat,
            lng=lng,
            current_alt_m=effective_alt,
            nearest_node=None if is_off_route else nearest.to_dict(),
            ahead_nodes=[m.to_dict() for m in ahead_all[:14]],
            date_obj=date_obj,
            now_hhmm=now_hhmm,
        )

        return {
            "cruise_mode": False,
            "current_section": "规划路线外，具体道路未知" if is_off_route else nearest.section_name,
            "destination_name": self.destination_name,
            "estimated_altitude_m": effective_alt,
            "dist_to_lhasa_km": None if is_off_route else round(nearest.dist_to_lhasa_km, 0),
            "nearest": None if is_off_route else nearest.to_dict(),
            "ahead": [m.to_dict() for m in ahead],
            "nearest_gas": nearest_gas,
            "nearest_charger": nearest_charger,
            "nearest_hospital": nearest_hospital,
            "nearest_oxygen_hotel": nearest_hotel,
            "corridor_offset_km": corridor_offset_km,
            "route_progress_pct": round(route_progress * 100.0, 1),
            "off_route": is_off_route,
            "off_route_hint": off_route_hint,
            "no_photo_zone": is_no_photo_zone,
            "daylight_window": daylight_window,
        }

    def mark_milestone_visited(self, milestone_id: int) -> None:
        table = "custom_milestones" if self.route_mode == "custom" else "milestones"
        with self._connect() as conn:
            try:
                conn.execute(
                    f"UPDATE {table} SET visited_at = datetime('now', 'localtime') WHERE id = ? AND visited_at IS NULL",
                    (milestone_id,),
                )
                conn.commit()
            except Exception:
                pass

    def search_ahead_places(
        self, lat: float, lng: float, category: str = "all", max_km: float = 150.0, *, nearby_only: bool = False
    ) -> list[dict[str, Any]]:
        """供大模型 Function Calling 调用的前方地标/补给检索。"""
        ctx = self.cruise_context(lat, lng) if nearby_only else self.get_route_context(lat, lng)
        if ctx.get("off_route"):
            return []
        nearest_order = ctx["nearest"]["route_order"] if ctx["nearest"] else 0
        results: list[dict[str, Any]] = []

        with self._connect() as conn:
            if not nearby_only and self.route_mode != "cruise" and category in ("all", "pass", "town", "city", "viewpoint", "tunnel", "bridge"):
                rows = []
                if self.route_mode == "custom":
                    try:
                        rows = conn.execute(
                            "SELECT * FROM custom_milestones WHERE trip_id = ? AND route_order >= ? ORDER BY route_order ASC",
                            (self.active_trip_id, nearest_order),
                        ).fetchall()
                    except Exception:
                        rows = []
                if self.route_mode == "preset_g318":
                    rows = conn.execute(
                        "SELECT * FROM milestones WHERE route_order >= ? ORDER BY route_order ASC",
                        (nearest_order,),
                    ).fetchall()
                for r in rows:
                    if category != "all" and r["category"] != category:
                        continue
                    d = round(haversine_km(lat, lng, r["lat"], r["lng"]), 1)
                    if d <= max_km:
                        results.append(
                            {
                                "type": r["category"],
                                "name": r["name"],
                                "dist_km": d,
                                "altitude_m": r["altitude_m"],
                                "winter_ice_risk": r["winter_ice_risk"],
                                "tips": r["driving_tips"],
                            }
                        )

            if category in ("all", "gas_92", "ev_charger", "hospital", "oxygen_hotel", "auto_repair", "checkpoint"):
                seen_names: set[tuple[str, str]] = set()
                try:
                    crows = conn.execute(
                        "SELECT * FROM trip_corridor_pois WHERE trip_id = ?",
                        (self.active_trip_id,),
                    ).fetchall()
                except Exception:
                    crows = []
                for s in crows:
                    if category != "all" and s["service_type"] != category:
                        continue
                    d = round(haversine_km(lat, lng, s["lat"], s["lng"]), 1)
                    if d <= max_km:
                        sig = (str(s["service_type"]), str(s["name"]))
                        seen_names.add(sig)
                        results.append(
                            {
                                "type": s["service_type"],
                                "name": s["name"],
                                "dist_km": d,
                                "altitude_m": s["altitude_m"],
                                "fuel_grades": s["fuel_grades"],
                                "tips": s["winter_note"],
                                "phone": s["emergency_phone"],
                            }
                        )

                try:
                    srows = conn.execute("SELECT * FROM services").fetchall()
                except Exception:
                    srows = []
                for s in srows:
                    if category != "all" and s["service_type"] != category:
                        continue
                    sig = (str(s["service_type"]), str(s["name"]))
                    if sig in seen_names:
                        continue
                    d = round(haversine_km(lat, lng, s["lat"], s["lng"]), 1)
                    if d <= max_km:
                        results.append(
                            {
                                "type": s["service_type"],
                                "name": s["name"],
                                "dist_km": d,
                                "altitude_m": s["altitude_m"],
                                "fuel_grades": s["fuel_grades"],
                                "tips": s["winter_note"],
                                "phone": s["emergency_phone"],
                            }
                        )

        results.sort(key=lambda x: x["dist_km"])
        return results[:8]

    def search_safety_kb(self, query: str) -> list[dict[str, str]]:
        """检索全场景自驾安全知识库（融合高原冰雪高反 + 戈壁横风 + 新能源低温补能 + 长下坡防热衰减 + 雨季落石涉水）。"""
        with self._connect() as conn:
            try:
                db_rows = [
                    {"topic": r["topic"], "keywords": r["keywords"], "content": r["content"]}
                    for r in conn.execute("SELECT topic, keywords, content FROM winter_safety_kb").fetchall()
                ]
            except Exception:
                db_rows = []

        all_entries = [*db_rows, *UNIVERSAL_SAFETY_KB]
        scored: list[tuple[int, dict[str, str]]] = []
        q = query.lower()
        for r in all_entries:
            kws = [k.strip().lower() for k in r["keywords"].split(",") if k.strip()]
            hits = sum(2 for k in kws if k in q) + (3 if any(w in r["topic"].lower() for w in q.split() if len(w) >= 2) else 0)
            scored.append((hits, {"topic": r["topic"], "content": r["content"]}))

        scored.sort(key=lambda x: x[0], reverse=True)
        matched = [item for score, item in scored if score > 0]
        return matched[:3] if matched else [item for _, item in scored[:2]]

    def log_telemetry(
        self,
        lat: float,
        lng: float,
        altitude_m: float,
        speed_kmh: float,
        heading_deg: float,
        satellites: int,
        network_tier: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_logs (lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier),
            )
            conn.commit()

    def get_altitude_climb_30m(
        self,
        current_alt_m: float,
        trip_id: str | None = None,
        is_simulated: bool | None = None,
    ) -> float:
        """计算当前旅程过去 30 分钟内的海拔净爬升量（米），严格隔离不同旅程与真/仿真信号防串扰误报高反。"""
        tid = trip_id or self.active_trip_id
        with self._connect() as conn:
            try:
                if is_simulated is not None:
                    row = conn.execute(
                        """
                        SELECT MIN(altitude_m) AS min_alt
                        FROM telemetry_logs
                        WHERE trip_id = ?
                          AND is_simulated = ?
                          AND recorded_at >= datetime('now', 'localtime', '-30 minutes')
                          AND altitude_m > 0
                        """,
                        (tid, 1 if is_simulated else 0),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT MIN(altitude_m) AS min_alt
                        FROM telemetry_logs
                        WHERE trip_id = ?
                          AND recorded_at >= datetime('now', 'localtime', '-30 minutes')
                          AND altitude_m > 0
                        """,
                        (tid,),
                    ).fetchone()
            except Exception:
                row = conn.execute(
                    """
                    SELECT MIN(altitude_m) AS min_alt
                    FROM telemetry_logs
                    WHERE recorded_at >= datetime('now', 'localtime', '-30 minutes')
                      AND altitude_m > 0
                    """
                ).fetchone()
        if not row or row["min_alt"] is None:
            return 0.0
        return round(max(0.0, current_alt_m - float(row["min_alt"])), 1)

    def save_trip_memory(
        self,
        memory_type: str,
        lat: float,
        lng: float,
        altitude_m: float,
        nearest_milestone: str,
        image_path: str = "",
        ai_caption: str = "",
        user_utterance: str = "",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO trip_memories (
                    memory_type, lat, lng, altitude_m, nearest_milestone,
                    image_path, ai_caption, user_utterance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_type,
                    lat,
                    lng,
                    altitude_m,
                    nearest_milestone,
                    image_path,
                    ai_caption,
                    user_utterance,
                ),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_recent_memories(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_memories ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    async def _amap_get(self, client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """带个人开发者 3-QPS 自动限流保护与 10021 重试的高德 REST 请求器。"""
        async with self._amap_lock:
            elapsed = time.monotonic() - self._last_amap_mono
            if elapsed < 0.42:
                await asyncio.sleep(0.42 - elapsed)
            resp = await client.get(url, params=params)
            self._last_amap_mono = time.monotonic()
            data = resp.json()
            if str(data.get("infocode")) == "10021":
                await asyncio.sleep(0.55)
                resp = await client.get(url, params=params)
                self._last_amap_mono = time.monotonic()
                data = resp.json()
            return data

    async def _resolve_adcode_and_address(
        self, client: httpx.AsyncClient, lat: float, lng: float
    ) -> tuple[str, str]:
        grid_key = f"{lat:.2f},{lng:.2f}"
        if grid_key in self._adcode_cache:
            return self._adcode_cache[grid_key]
        data = await self._amap_get(
            client,
            "https://restapi.amap.com/v3/geocode/regeo",
            {"key": self.amap_key, "location": f"{lng:.6f},{lat:.6f}", "extensions": "base"},
        )
        regeo = data.get("regeocode") or {}
        comp = regeo.get("addressComponent") or {}
        adcode = str(comp.get("adcode") or "")
        addr = str(regeo.get("formatted_address") or "")
        if adcode:
            self._adcode_cache[grid_key] = (adcode, addr)
        return adcode, addr

    @property
    def has_amap(self):
        return bool(self.amap_key and not self.amap_key.startswith("your-"))

    async def _weather_location(self, city, online):
        name = city[:-1] if city.endswith(("市", "县", "区")) else city
        coords = NATIONWIDE_CHINA_GEO_DICT.get(city) or NATIONWIDE_CHINA_GEO_DICT.get(name)
        if coords:
            return coords[:2]
        if not online:
            return None
        async with httpx.AsyncClient(timeout=2.0) as client:
            if self.has_amap:
                try:
                    data = await self._amap_get(client, "https://restapi.amap.com/v3/geocode/geo",
                                                {"key": self.amap_key, "address": city})
                    lng, lat = data["geocodes"][0]["location"].split(",")
                    return float(lat), float(lng)
                except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                    pass
            if "open_meteo" not in self.weather.disabled:
                try:
                    r = await client.get("https://geocoding-api.open-meteo.com/v1/search",
                                         params={"name": name, "language": "zh", "count": 1})
                    place = r.json()["results"][0]
                    return float(place["latitude"]), float(place["longitude"])
                except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
                    pass
        return None

    async def driving_minutes(self, origin, nodes) -> int | None:
        """A read-only road estimate through the actual intermediate milestones."""
        from .trip_manager import wgs84_to_gcj02

        if not self.has_amap or not nodes:
            return None

        def point(lat, lng):
            y, x = wgs84_to_gcj02(float(lat), float(lng))
            return f"{x:.6f},{y:.6f}"

        chain = [point(n["lat"], n["lng"]) for n in nodes]
        params = {"key": self.amap_key, "origin": point(*origin), "destination": chain[-1],
                  "strategy": 0, "extensions": "base"}
        if len(chain) > 1:
            params["waypoints"] = ";".join(chain[:-1])
        async with httpx.AsyncClient(trust_env=False, timeout=3.5) as client:
            data = await self._amap_get(client, "https://restapi.amap.com/v3/direction/driving", params)
        paths = (data.get("route") or {}).get("paths") or []
        if str(data.get("status")) != "1" or not paths:
            return None
        seconds = int(paths[0].get("duration") or 0)
        return math.ceil(seconds / 60) if 0 < seconds <= 86400 else None

    async def lodging_near(self, node, *, online: bool):
        """Return map listings, never represent a POI as confirmed room inventory."""
        from .trip_manager import wgs84_to_gcj02

        lat, lng = float(node["lat"]), float(node["lng"])
        if online and self.has_amap:
            try:
                result = await self.query_amap_weather_or_poi(
                    "poi", "酒店", *wgs84_to_gcj02(lat, lng), radius_m=5000
                )
                names = [p["name"] for p in result.get("pois", [])
                         if "住宿" in str(p.get("type")) and p.get("name") and p["distance_km"] <= 5]
                if names:
                    return "高德地点", names[:3]
            except (httpx.HTTPError, TypeError, KeyError, AttributeError, ValueError):
                pass
        rows = await asyncio.to_thread(self.search_ahead_places, lat, lng, "oxygen_hotel", 5)
        return "离线路书", [row["name"] for row in rows[:3]]

    async def query_amap_weather_or_poi(
        self,
        action: str,
        keyword: str,
        lat: float,
        lng: float,
        radius_m: int = 30000,
        *, online: bool = True,
    ) -> dict[str, Any]:
        """地图搜索仍使用高德，天气独立按优先级切换。"""
        if action in ("weather", "regeo"):
            city = keyword.strip() if action == "weather" else ""
            addr = adcode = ""
            if city and city not in ("当前", "这里", "本地", "附近"):
                coords = await self._weather_location(city, online)
                if not coords:
                    return {"source": "location_unresolved", "weather_live": None}
                lat, lng = coords
            elif self.has_amap and online:
                try:
                    async with httpx.AsyncClient(timeout=2.0) as client:
                        adcode, addr = await self._resolve_adcode_and_address(client, lat, lng)
                except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                    pass
            live = await self.weather.current(lat, lng, city, online=online, adcode=adcode)
            return {
                "source": live["provider"] if live else "offline_weather_unavailable",
                "formatted_address": addr, "weather_live": live,
                "data": {"lives": [live] if live else [], "formatted_address": addr},
            }
        if not self.amap_key or self.amap_key.startswith("your-"):
            return {
                "source": "offline_roadbook_fallback",
                "note": "未配置 AMAP_WEB_KEY，已返回本地 G318 离线路书检索结果",
                "items": self.search_ahead_places(lat, lng, category="all", max_km=120.0),
            }

        async with httpx.AsyncClient(timeout=4.5) as client:
            p_data = await self._amap_get(
                client,
                "https://restapi.amap.com/v3/place/around",
                {
                    "key": self.amap_key,
                    "location": f"{lng:.6f},{lat:.6f}",
                    "keywords": keyword or "加油站",
                    "radius": max(1000, min(50000, int(radius_m))),
                    "offset": 5,
                },
            )
            pois = [
                {
                    "name": p.get("name", ""),
                    "address": p.get("address", ""),
                    "distance_km": round(float(p.get("distance", 0) or 0) / 1000.0, 2),
                    "type": p.get("type", ""),
                }
                for p in (p_data.get("pois") or [])[:5]
            ]
            return {"source": "amap_online", "pois": pois, "data": p_data}
