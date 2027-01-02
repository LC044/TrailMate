"""
2027年1月「西安 ➔ 成都 ➔ G318川藏南线 ➔ 拉萨」单人冬驾专项自动化验收测试集：
1. 经度真太阳时离线天文精度：西安(108.95°E) vs 色季拉山(94.65°E) vs 拉萨(91.12°E) 1月中旬日落时差 >75 分钟校准；
2. 「禁摸黑翻 4000m 垭口」推演：傍晚 16:45 在芒康/拉乌山自动预警东达山(5130m)入夜暗冰风险，并推荐就近停宿 2640m 富氧如美镇；
3. 白天高海拔过夜优化：午后在理塘(4014m)附近天光充裕时提示趁天亮推进至巴塘(2580m)富氧过夜；
4. AttentionGatekeeper 主动护航：傍晚 P1 禁夜翻预警（急弯高负荷挂起、出弯释放）、色季拉山 17:20 不误报假夕阳而 18:40 精准报南迦巴瓦日照金山、G318 沿线 `town` 县城饭点触发；
5. 怒江大桥军事禁拍区 & 竹巴龙入藏检查站黑匣子自动静默停拍护盾 + `query_daylight_and_lodging_plan` 语音工具。
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.blackboard import WorldStateBlackboard
from app.brain import AttentionGatekeeper
from app.brain.fast_brain import should_mount_cockpit_tools
from app.config import Settings, settings
from app.main import app, orchestrator
from app.memory import MemoryRecallEngine, TimelineService, ensure_trip
from app.roadbook import (
    BlackboxArchiver,
    RoadbookRepository,
    compute_local_solar_window,
)
from app.sensors import CameraRigService

JAN_18 = dt.date(2027, 1, 18)


def test_january_g318_longitude_solar_precision() -> None:
    """验收 1：1月18日从西安到色季拉山再到拉萨，当地真实日落时刻随经度向西推迟逾 1 小时 15 分钟。"""
    xian = compute_local_solar_window(34.2594, 108.9470, date_obj=JAN_18, now_hhmm="17:25")
    sejila = compute_local_solar_window(29.6105, 94.6535, date_obj=JAN_18, now_hhmm="17:25")
    lhasa = compute_local_solar_window(29.6555, 91.1172, date_obj=JAN_18, now_hhmm="18:55")

    # 西安 1月中旬日落约 17:58，17:25 已进入日落前黄金光线
    assert "17:50" <= xian["sunset_hhmm"] <= "18:06"
    assert xian["phase"] == "golden_hour"

    # 色季拉山(南迦巴瓦) 1月中旬日落约 19:05，17:25 仍是明亮白天（彻底修复旧版 17:15 假夕阳 Bug！）
    assert "18:56" <= sejila["sunset_hhmm"] <= "19:14"
    assert sejila["phase"] == "daytime"

    # 拉萨 1月中旬日落约 19:19，日出约 08:50，18:55 正处黄金时刻
    assert "19:10" <= lhasa["sunset_hhmm"] <= "19:28"
    assert "08:40" <= lhasa["sunrise_hhmm"] <= "09:00"
    assert lhasa["phase"] == "golden_hour"
    assert (lhasa["sunset_min"] - xian["sunset_min"]) >= 72


def test_mangkang_dongdashan_night_pass_guard_and_rumei_retreat() -> None:
    """验收 2 & 3：芒康-如美-觉巴山-东达山(5130m) 上午充裕 vs 傍晚禁夜翻推荐住如美镇(2640m)，以及理塘推进巴塘富氧建议。"""
    repo = RoadbookRepository(settings.db_path)

    # 场景 A：上午 10:20 从芒康 (29.6865, 98.5960) 出发 -> 天光充裕，可从容连翻拉乌/觉巴/东达山抵左贡
    morning_ctx = repo.get_route_context(29.6865, 98.5960, 3875, now_hhmm="10:20", date_obj=JAN_18)
    dl_morning = morning_ctx["daylight_window"]
    assert dl_morning["status"] == "safe_ample"
    assert dl_morning["should_voice_warn"] is False

    # 场景 B：下午 16:45 才开到拉乌山/芒康段 (29.6540, 98.4580)，前方还有觉巴山悬崖 + 东达山(5130m)
    # 系统必须果断触发 `danger_night_pass` 禁夜翻预警，并指明在垭口前的低海拔『如美镇(2640m)』就近落脚！
    dusk_ctx = repo.get_route_context(29.6540, 98.4580, 4376, now_hhmm="16:45", date_obj=JAN_18)
    dl_dusk = dusk_ctx["daylight_window"]
    assert dl_dusk["status"] == "danger_night_pass"
    assert dl_dusk["should_voice_warn"] is True
    assert dl_dusk["retreat_town_before_pass"] is not None
    assert "如美镇" in dl_dusk["retreat_town_before_pass"]["name"]
    assert dl_dusk["retreat_town_before_pass"]["altitude_m"] == 2640
    assert "如美镇" in dl_dusk["hud_badge"]

    # 场景 C：下午 13:20 接近理塘 (29.985, 100.584, 卡子拉山往理塘方向) -> 提示天光来得及翻海子山去低海拔巴塘(2580m)富氧过夜
    litang_ctx = repo.get_route_context(29.9852, 100.5841, 4718, now_hhmm="13:20", date_obj=JAN_18)
    dl_litang = litang_ctx["daylight_window"]
    assert dl_litang["status"] == "safe_ample"
    assert dl_litang["oxygen_friendly_town"] is not None
    assert "巴塘" in dl_litang["oxygen_friendly_town"]["name"]


@pytest.mark.asyncio
async def test_gatekeeper_night_pass_p1_true_golden_hour_and_town_meal(tmp_path: Path) -> None:
    """验收 4：Gatekeeper 傍晚 P1 禁夜翻语音护航（急弯高负荷自动挂起、出弯释放）、真实黄金时刻与 G318 `town` 饭点提醒。"""
    repo = RoadbookRepository(settings.db_path)

    temp_db = tmp_path / "gk_solo.db"
    ensure_trip(temp_db, "202701_xian_lhasa_g318")
    cfg = Settings(db_path=settings.db_path, trips_dir=tmp_path / "trips")
    recall = MemoryRecallEngine(temp_db, "202701_xian_lhasa_g318")
    tl = TimelineService(temp_db, "202701_xian_lhasa_g318")

    dispatched: list[tuple[str, str, str]] = []

    async def _on_disp(ttype: str, prio: str, prompt: str, auto_photo: bool) -> None:
        dispatched.append((ttype, prio, prompt))

    # 1) 模拟下午 17:30 从康定出城准备去翻折多山 (4298m)，且正在急弯高负荷驾驶 -> P1 先挂起不惊扰劈弯，回直后立即播报！
    r_ctx = repo.get_route_context(30.0508, 101.9625, 2560, now_hhmm="17:30", date_obj=JAN_18)
    bb = WorldStateBlackboard(
        trip_id="202701_xian_lhasa_g318",
        trip_day=3,
        lat=30.0508,
        lng=101.9625,
        altitude_m=2560,
        speed_kmh=42.0,
    )
    bb.update_from_sensors(
        telemetry={"lat": 30.0508, "lng": 101.9625, "altitude_m": 2560, "speed_kmh": 42.0, "heading_deg": 270.0, "trip_day": 3},
        route_ctx=r_ctx,
        climb_30m=120.0,
        network_tier="L1",
        rtt_ms=60,
        quiet_remaining_min=0,
        last_user_active_mono=0.0,
        now_mono=100.0,
    )
    bb.local_time_str = "17:30"
    bb.daylight_window = r_ctx["daylight_window"]
    bb.cognitive_load = "high"

    gk = AttentionGatekeeper(cfg=cfg, blackboard=bb, roadbook=repo, recall_engine=recall, on_dispatch=_on_disp, timeline_service=tl)
    gk.last_user_active_mono = 0.0
    # 预先标记已发车与已跨海拔，聚焦测试禁夜翻 P1 仲裁
    gk._departed_days.add(("202701_xian_lhasa_g318", 3))
    gk._triggered_milestones.update({9, 10, 11})

    held = await gk.evaluate_once(now_mono=120.0)
    assert held is None
    assert gk._pending_p1 is not None
    assert gk._pending_p1.trigger_type == "winter_night_pass_p1_guard"

    # 驶出急弯负荷回落 low -> 立即释放 P1 禁夜翻折多山提醒！
    bb.cognitive_load = "low"
    released = await gk.evaluate_once(now_mono=155.0)
    assert released is not None
    assert released.trigger_type == "winter_night_pass_p1_guard"
    assert "折多山" in released.prompt

    # 2) 验证中午 12:15 接近 G318 `town` 节点（如巴塘县 2580m）能正常触发午饭休整提醒
    batang_ahead_ctx = repo.get_route_context(30.06, 99.22, 2950, now_hhmm="12:15", date_obj=JAN_18)
    bb.lat, bb.lng, bb.altitude_m = 30.06, 99.22, 2950
    bb.ahead_milestones = batang_ahead_ctx["ahead"]
    bb.nearest_milestone = batang_ahead_ctx["nearest"]
    bb.daylight_window = batang_ahead_ctx["daylight_window"]
    bb.local_time_str = "12:15"
    gk._triggered_milestones.add(int(bb.nearest_milestone["id"]))

    meal_cand = await gk.evaluate_once(now_mono=220.0)
    assert meal_cand is not None
    assert meal_cand.trigger_type == "mealtime_town_prompt"
    assert "巴塘" in meal_cand.prompt


@pytest.mark.asyncio
async def test_nujiang_bridge_and_checkpoint_timelapse_auto_shield_and_tool(tmp_path: Path, monkeypatch) -> None:
    """验收 5：怒江大桥军事禁拍区 & 竹巴龙入藏检查站自动挂起黑匣子延时抓拍 + 语音查询天光工具精准返回。"""
    repo = RoadbookRepository(settings.db_path)

    # 1) 怒江大桥 (30.0886, 97.1082) 与 竹巴龙检查站 (29.7668, 99.0076) 均须识别为 no_photo_zone=True
    nujiang_ctx = repo.get_route_context(30.0886, 97.1082, 2730, date_obj=JAN_18)
    zhubalong_ctx = repo.get_route_context(29.7668, 99.0076, 2480, date_obj=JAN_18)
    zheduo_ctx = repo.get_route_context(30.0731, 101.8039, 4298, date_obj=JAN_18)

    assert nujiang_ctx["no_photo_zone"] is True
    assert zhubalong_ctx["no_photo_zone"] is True
    assert zheduo_ctx["no_photo_zone"] is False

    # 2) BlackboxArchiver 在 no_photo_zone=True 时 100% 静默停拍，驶离后自动恢复
    db_file = tmp_path / "shield.db"
    ensure_trip(db_file, "t_shield")
    arch = BlackboxArchiver(db_file, tmp_path / "archive")
    rig = CameraRigService(trips_dir=tmp_path / "cam", slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)

    blocked = await arch.maybe_capture_timelapse(
        "t_shield",
        6,
        rig,
        {"lat": 30.0886, "lng": 97.1082, "altitude_m": 2730, "speed_kmh": 30.0},
        "怒江大桥",
        interval_sec=10,
        no_photo_zone=True,
        now_mono=10.0,
    )
    assert blocked is None
    assert arch.skipped_restricted_frames == 1

    resumed = await arch.maybe_capture_timelapse(
        "t_shield",
        6,
        rig,
        {"lat": 30.0532, "lng": 96.9185, "altitude_m": 3280, "speed_kmh": 45.0},
        "八宿县",
        interval_sec=10,
        no_photo_zone=False,
        now_mono=30.0,
    )
    assert resumed is not None

    # 3) 口语询问天黑/赶路来不来得及必须挂载工具，且 query_daylight_and_lodging_plan 返回完整推演
    assert should_mount_cockpit_tools("小豆，今天几点天黑？现在赶去巴塘来得及吗？") is True
    assert should_mount_cockpit_tools("前面翻东达山会不会摸黑走夜路？") is True

    monkeypatch.setattr(orchestrator.blackboard, "gps_source", "waiting")
    monkeypatch.setattr(orchestrator.blackboard, "gps_fix_fresh", False)
    unavailable = await orchestrator.handle_cockpit_tool("query_daylight_and_lodging_plan", {})
    assert unavailable["ok"] is False
    monkeypatch.setattr(orchestrator.blackboard, "gps_source", "mock_g318")
    monkeypatch.setattr(orchestrator.blackboard, "gps_fix_fresh", True)
    monkeypatch.setattr(orchestrator.blackboard, "lat", 30.0532)
    monkeypatch.setattr(orchestrator.blackboard, "lng", 96.9185)
    tool_res = await orchestrator.handle_cockpit_tool("query_daylight_and_lodging_plan", {"reference_hhmm": "17:15"})
    assert tool_res["ok"] is True
    assert "solar" in tool_res
    assert "sunset_hhmm" in tool_res["solar"]
    assert "advice" in tool_res

    with TestClient(app) as client:
        demo_r = client.post("/api/proactive/demo", json={"kind": "night_pass"})
        assert demo_r.status_code == 200
        assert demo_r.json()["ok"] is True
