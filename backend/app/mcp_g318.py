"""
TrailMate G318 旅游陪伴业务标准 MCP Server (基于官方 Model Context Protocol SDK v2 `MCPServer`)：
- 将川藏南线 (G318) 离线路书检索、沿途天气与周边加油站/医院 POI、跨天共同记忆写入、
  发车自检与 11 款数字人/声线/MOSS 险段切换彻底解耦为标准 MCP 工具；
- 既可作为独立 stdio / Streamable-HTTP MCP Server 直接挂载至 Open-LLM-VTuber (`conf.yaml`) 等任意开源 Agent 底座，
  亦可由车载主进程零序列化开销直接调用 (`<1ms`)。
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import settings
from .database import migrate_database
from .memory import MemoryRecallEngine, ensure_trip
from .roadbook import RoadbookRepository


def create_g318_mcp_server(orchestrator: Any | None = None) -> MCPServer:
    if orchestrator is None:
        migrate_database(settings.db_path)
        repo_default = RoadbookRepository(settings.db_path, amap_key=settings.amap_web_key)
        try:
            ext = json.loads((settings.trips_dir / "engine_settings.json").read_text(encoding="utf8"))["external_apis"]
            repo_default.amap_key = ext.get("amap_web_key", settings.amap_web_key)
            repo_default.weather = repo_default.weather.updated(ext)
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            pass
    mcp = MCPServer(
        "trailmate-g318-travel-companion",
        instructions="冬季西安自驾川藏南线(G318)至拉萨车载旅游陪伴专属 MCP 工具集（离线SQLite路书 + 多源天气/高德POI + 跨天旅途记忆 + 座舱数字人操控）。",
    )

    def _repo() -> RoadbookRepository:
        if orchestrator is not None:
            return orchestrator.roadbook
        return repo_default

    def _coords() -> tuple[float, float, int]:
        if orchestrator is not None:
            return (
                float(orchestrator.blackboard.lat),
                float(orchestrator.blackboard.lng),
                int(orchestrator.blackboard.trip_day),
            )
        return (34.2594, 108.9470, 1)

    @mcp.tool()
    async def search_ahead_places(
        category: str = "all",
        keyword: str = "",
        max_km: float = 60.0,
    ) -> dict[str, Any]:
        """查询当前车位周边或G318前方的加油站(gas_92)、医院(hospital)、供氧酒店(oxygen_hotel)、垭口(pass)、城镇(town)或任意高德周边POI。"""
        lat, lng, _day = _coords()
        repo = _repo()
        offline_items = repo.search_ahead_places(lat, lng, category=category, max_km=max_km)
        kw_map = {"gas_92": "加油站", "hospital": "医院", "oxygen_hotel": "酒店"}
        kw = (keyword or kw_map.get(category, "")).strip()
        amap_pois: list[dict[str, Any]] = []
        if kw and settings.amap_web_key:
            try:
                res = await repo.query_amap_weather_or_poi(
                    "poi", kw, lat, lng, radius_m=int(min(50.0, max_km) * 1000)
                )
                amap_pois = res.get("pois") or []
            except Exception:
                amap_pois = []
        return {"amap_nearby_pois": amap_pois, "g318_roadbook_ahead": offline_items[:5]}

    @mcp.tool()
    async def query_live_weather_and_location(target_city: str = "") -> dict[str, Any]:
        """查询当前车辆所在精确街道地址与当地实时天气，或查询沿途指定城市(如康定市、理塘县、林芝市、拉萨市)实时天气。"""
        lat, lng, _day = _coords()
        repo = _repo()
        city = (target_city or "").strip()
        action = "weather" if (city and city not in ("当前", "这里", "本地", "附近")) else "regeo"
        res = await repo.query_amap_weather_or_poi(
            action, city, lat, lng, online=orchestrator is None or orchestrator.blackboard.network_tier != "L3"
        )
        return {
            "current_street_address": res.get("formatted_address") or "",
            "live_weather": res.get("weather_live"),
            "source": res.get("source"),
        }

    @mcp.tool()
    async def remember_companion_fact(category: str, mem_key: str, content: str) -> dict[str, Any]:
        """将车主的个人偏好(user_preference)、高原身体基线(health_baseline)或旅途共同梗/爱车外号(inside_joke)写入长期记忆库。"""
        _lat, _lng, day = _coords()
        if orchestrator is not None:
            recall = orchestrator.recall
        else:
            ensure_trip(settings.db_path, settings.trip_id)
            recall = MemoryRecallEngine(settings.db_path, settings.trip_id)
        recall.upsert_companion_memory(category=category, mem_key=mem_key, content=content, origin_day=day)
        return {"ok": True, "remembered": content}

    @mcp.tool()
    async def switch_avatar_model(avatar_id: str, voice_preset: str = "") -> dict[str, Any]:
        """切换副驾屏幕上的数字人角色模型(共43款: hiyori/hoshino_ai/senko/mao_pro/haru/natori/zhongli/gongzi/mark/ren/rice/wanko/moss_core/enterprise/belfast/bismarck/taihou/laffey/ayanami/unicorn/sirius/yukikaze/prinz_eugen/atago/akagi/shinano/cheshire/formidable/new_jersey/shimakaze/friedrich/roon/jean_bart/richelieu/ulrich/vanguard/helena/suruga/perseus/kurisu/firefly/murasame/nahida)。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        args: dict[str, Any] = {"avatar_id": avatar_id}
        if voice_preset:
            args["voice_preset"] = voice_preset
        return await orchestrator.handle_cockpit_tool("switch_avatar_model", args)

    @mcp.tool()
    async def switch_voice_preset(voice_preset: str) -> dict[str, Any]:
        """切换副驾说话音色(xiaoyi/xiaoxiao/xiaoni/yunxi/yunjian/moss)。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool("switch_voice_preset", {"voice_preset": voice_preset})

    @mcp.tool()
    async def switch_companion_personality(personality: str, auto_moss_hazard: bool | None = None) -> dict[str, Any]:
        """切换聊天性格(lively_cute/gentle_healing/witty_roast/calm_veteran/moss_scifi)或险段自动MOSS接管开关。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        args: dict[str, Any] = {"personality": personality}
        if auto_moss_hazard is not None:
            args["auto_moss_hazard"] = auto_moss_hazard
        return await orchestrator.handle_cockpit_tool("switch_companion_personality", args)

    @mcp.tool()
    async def run_system_preflight_check() -> dict[str, Any]:
        """执行发车前 8 大软硬件模块就绪度自检并返回缺项摘要。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool("run_system_preflight_check", {})

    @mcp.tool()
    async def update_trip_itinerary(
        mode: str,
        destination_name: str,
        waypoints: list[dict[str, Any]],
        trip_title: str = "",
        origin_name: str = "",
        route_summary: str = "",
    ) -> dict[str, Any]:
        """动态规划全新自驾路线或在行车途中实时改道、追加后续途经节点。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool(
            "update_trip_itinerary",
            {
                "mode": mode,
                "destination_name": destination_name,
                "waypoints": waypoints,
                "trip_title": trip_title,
                "origin_name": origin_name,
                "route_summary": route_summary,
            },
        )

    @mcp.tool()
    async def create_custom_trigger(
        trigger_kind: str,
        remind_message: str,
        delay_minutes: float = 0.0,
        clock_hhmm: str = "",
        target_place: str = "",
        radius_km: float = 15.0,
        altitude_threshold_m: float = 0.0,
        altitude_direction: str = "above",
    ) -> dict[str, Any]:
        """创建延时、定时、靠近某地或跨越某海拔的条件主动提醒。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool(
            "create_custom_trigger",
            {
                "trigger_kind": trigger_kind,
                "remind_message": remind_message,
                "delay_minutes": delay_minutes,
                "clock_hhmm": clock_hhmm,
                "target_place": target_place,
                "radius_km": radius_km,
                "altitude_threshold_m": altitude_threshold_m,
                "altitude_direction": altitude_direction,
            },
        )

    @mcp.tool()
    async def recall_timeline_moment(query_or_time: str, trip_day: int | None = None) -> dict[str, Any]:
        """按时刻或关键词从每日事件时间轴精确回溯原始对话与存档照片。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool(
            "recall_timeline_moment",
            {"query_or_time": query_or_time, "trip_day": trip_day},
        )

    @mcp.tool()
    async def record_expense_or_energy(
        category: str,
        title: str,
        amount_cny: float = 0.0,
        note: str = "",
        remaining_range_km: float = 0.0,
    ) -> dict[str, Any]:
        """记录旅途开销账目（油电补能/路桥停车/餐饮美食/酒店住宿/门票娱乐/其他）及可选的车辆表显剩余续航公里数。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool(
            "record_expense_or_energy",
            {
                "category": category,
                "amount_cny": amount_cny,
                "title": title,
                "note": note,
                "remaining_range_km": remaining_range_km,
            },
        )

    @mcp.tool()
    async def query_expense_ledger() -> dict[str, Any]:
        """查询当前旅程累计总花费、分类开销占比及车辆实时剩余续航防抛锚评估。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool("query_expense_ledger", {})

    return mcp


if __name__ == "__main__":
    create_g318_mcp_server().run()
