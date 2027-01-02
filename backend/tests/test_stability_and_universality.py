"""
TrailMate V4.2「实车稳定性与全国通用性」八大专项自动化验收测试套件：
1. SQLite WAL + busy_timeout 并发防锁与跨旅程/真假GPS海拔爬升零串扰；
2. 多源容错网络探测（单域名故障不误降级 + 连续两次全灭才切 L3 防高速基站毛刺）；
3. 黑匣子实车耐造度：深夜全黑废片过滤、多机位延时轮巡、低空间 FIFO 循环清理（100% 保护手账/时间轴引用底片）；
4. 高原/山区连续爬坡重力势能续航折损修正；
5. 全国 34 省区 220+ 离线地标编码、东北 G331 / 皖南川藏线跨区域模板与「沿途走廊离线补给囤粮包」；
6. 起终点同城大环线防跳点顺序仲裁 + 偏离规划走廊 Off-Route 垂距检测；
7. 任意自定义路线 `active_route` 桌面倍速仿真试跑（彻底解耦 G318 仿真绑定）；
8. 口语同义词簇 + BM25 攻略记忆混合检索、口语祈使句工具挂载兜底、主驾+副驾家人多角色声纹白名单。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.audio import LocalASRVADService
from app.brain.fast_brain import FastBrain, should_mount_cockpit_tools
from app.config import Settings
from app.main import app
from app.memory import MemoryRecallEngine, TimelineService, connect_memory_db, ensure_trip
from app.roadbook import (
    BlackboxArchiver,
    ExpenseAndRangeService,
    RoadbookRepository,
    TripManager,
)
from app.sensors import CameraRigService, GPSService


def test_sqlite_wal_busy_timeout_and_altitude_climb_isolation(tmp_path: Path) -> None:
    """验收 1：验证统一开启 WAL 与 busy_timeout，且 30 分钟海拔爬升严格隔离不同旅程与仿真/真 GPS。"""
    db_file = tmp_path / "wal_check.db"
    ensure_trip(db_file, "trip_real")

    with connect_memory_db(db_file) as conn:
        mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        busy_ms = int(conn.execute("PRAGMA busy_timeout;").fetchone()[0])
        assert mode == "wal"
        assert busy_ms >= 8000

        # 旅程 A (模拟盘在海拔 500m) vs 旅程 B (实车在海拔 3600m 平路巡航)
        conn.execute(
            "INSERT INTO telemetry_logs (trip_id, lat, lng, altitude_m, speed_kmh, is_simulated) VALUES ('trip_other', 30.0, 104.0, 500, 60, 1)"
        )
        conn.execute(
            "INSERT INTO telemetry_logs (trip_id, lat, lng, altitude_m, speed_kmh, is_simulated) VALUES ('trip_real', 29.65, 91.11, 3580, 50, 0)"
        )
        conn.execute(
            "INSERT INTO telemetry_logs (trip_id, lat, lng, altitude_m, speed_kmh, is_simulated) VALUES ('trip_real', 29.65, 91.12, 1200, 50, 1)"
        )
        conn.commit()

    repo = RoadbookRepository(db_file, active_trip_id="trip_real")
    # 实车 (is_simulated=False) 当前海拔 3610m，近30m最低真海拔为 3580m -> 真实净爬升仅 30m（绝不误拿仿真 1200m 或其他旅程 500m 算出 2410m 假高反！）
    climb_real = repo.get_altitude_climb_30m(3610.0, trip_id="trip_real", is_simulated=False)
    assert climb_real == 30.0


@pytest.mark.asyncio
async def test_multi_source_network_probe_anti_flap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验收 2：单域名抖动不误降级，全网偶发丢包先缓冲 L2，连续 2 次全灭才锁定 L3。"""
    db_file = tmp_path / "probe.db"
    ensure_trip(db_file)
    cfg = Settings(db_path=db_file, trips_dir=tmp_path / "trips")
    repo = RoadbookRepository(db_file)
    recall = MemoryRecallEngine(db_file, "t1")
    fb = FastBrain(cfg=cfg, roadbook=repo, recall_engine=recall)

    class _FakeResp:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    mode = {"state": "primary_down_backup_ok"}

    class _FakeClient:
        async def head(self, url: str, **kwargs: Any) -> _FakeResp:
            if mode["state"] == "primary_down_backup_ok":
                if "amap.com" in url:
                    raise TimeoutError("single domain jitter")
                return _FakeResp(200)
            raise TimeoutError("all unreachable")

        async def get(self, url: str, **kwargs: Any) -> _FakeResp:
            return await self.head(url, **kwargs)

    monkeypatch.setattr(fb, "_get_http_client", lambda base_url, timeout_sec: _FakeClient())

    # 1) 高德抖动但备用源可达 -> 依然稳居 L1！
    tier1, _ = await fb.probe_network_once()
    assert tier1 == "L1"

    # 2) 所有探测源第 1 次全超时 -> 先缓冲至 L2，不瞬间切断云端
    mode["state"] = "all_down"
    tier2, _ = await fb.probe_network_once()
    assert tier2 == "L2"

    # 3) 连续第 2 次全超时 -> 确认进入无人区，果断切换 L3 离线大脑
    tier3, _ = await fb.probe_network_once()
    assert tier3 == "L3"


@pytest.mark.asyncio
async def test_blackbox_dark_frame_filter_multi_slot_and_disk_quota_guard(tmp_path: Path) -> None:
    """验收 3：全黑废片自动跳过、多视角轮巡抓拍、磁盘低空间循环清理且 100% 保护时间轴已关联照片。"""
    db_file = tmp_path / "bb_quota.db"
    arch_dir = tmp_path / "archive"
    tid = "trip_quota"
    ensure_trip(db_file, tid)

    arch = BlackboxArchiver(db_file, arch_dir)
    tl = TimelineService(db_file, tid)
    rig = CameraRigService(
        trips_dir=tmp_path / "cam",
        slot_mapping={"front": "mock", "left": "mock", "right": "mock"},
        enable_hybrid_uvc=False,
    )

    # 1) 注入一张深夜纯黑镜头画面 -> 必须自动跳过不落盘
    rig._latest_frames["front"] = Image.new("RGB", (640, 360), (2, 3, 2))
    skipped_dark = await arch.maybe_capture_timelapse(
        tid,
        1,
        rig,
        {"lat": 30.0, "lng": 101.8, "altitude_m": 3200, "speed_kmh": 60},
        "夜间隧道",
        interval_sec=10,
        skip_dark_frames=True,
        now_mono=10.0,
    )
    assert skipped_dark is None
    assert arch.skipped_dark_frames == 1

    # 恢复正常明亮画面并测试 cycle_all 多机位轮巡抓拍 3 张 (front -> left -> right)
    rig._latest_frames.clear()
    s1 = await arch.maybe_capture_timelapse(
        tid, 1, rig, {"lat": 30.1, "lng": 101.8, "altitude_m": 3300, "speed_kmh": 55},
        "折多山A", interval_sec=10, camera_mode="cycle_all", now_mono=25.0,
    )
    s2 = await arch.maybe_capture_timelapse(
        tid, 1, rig, {"lat": 30.2, "lng": 101.7, "altitude_m": 3400, "speed_kmh": 55},
        "折多山B", interval_sec=10, camera_mode="cycle_all", now_mono=40.0,
    )
    assert s1 is not None and s2 is not None
    assert s1["camera_slot"] != s2["camera_slot"]

    # 将 s1 绑定到每日事件时间轴，然后模拟磁盘可用空间仅剩 0.8GB (< 2.0GB 阈值) 拍第 3 张
    tl.record_event(1, "milestone_pass", "经过折多山A", "绑定底片保护测试", "折多山A", 30.1, 101.8, 3300, 55.0, photo_path=s1["file_path"])
    s3 = await arch.maybe_capture_timelapse(
        tid, 1, rig, {"lat": 30.3, "lng": 101.6, "altitude_m": 3500, "speed_kmh": 55},
        "折多山C", interval_sec=10, camera_mode="cycle_all", min_free_gb=2.0, simulated_free_gb=0.8, now_mono=55.0,
    )
    assert s3 is not None
    # s2 未被引用应被 FIFO 循环清理，而 s1 被时间轴引用必须完好保留！
    assert Path(s1["file_path"]).is_file() is True
    assert Path(s2["file_path"]).is_file() is False
    assert arch.evicted_quota_frames >= 1


def test_elevation_climb_range_penalty(tmp_path: Path) -> None:
    """验收 4：连续爬升 1000m 叠加 +22km 高原重力势能续航折损。"""
    db_file = tmp_path / "climb_range.db"
    tid = "trip_climb"
    ensure_trip(db_file, tid)
    arch = BlackboxArchiver(db_file, tmp_path / "trips")
    ledger = ExpenseAndRangeService(db_file)

    arch.maybe_log_dense_gps(tid, {"lat": 30.00, "lng": 101.96, "altitude_m": 2500, "speed_kmh": 50, "source": "phone_push"}, now_mono=10.0)
    ledger.update_remaining_range(tid, remaining_range_km=300.0)

    # 行驶约 11.1km，同时海拔净爬升 +1000m (2500m -> 3500m)
    arch.maybe_log_dense_gps(tid, {"lat": 30.10, "lng": 101.96, "altitude_m": 3500, "speed_kmh": 45, "source": "phone_push"}, now_mono=60.0)
    rs = ledger.get_ledger_and_range_summary(tid)["range_status"]
    assert rs["climb_since_anchor_m"] == 1000.0
    assert rs["elevation_penalty_km"] == 22.0
    # 实测平路 ~11.1km + 爬坡折损 22.0km = 约消耗 33.1km -> 剩余 ~266.9km
    assert 264.0 <= rs["live_remaining_range_km"] <= 269.0


@pytest.mark.asyncio
async def test_nationwide_templates_corridor_prefetch_loop_antijump_and_offroute(tmp_path: Path) -> None:
    """验收 5 & 6：东北 G331 / 皖南川藏线离线补给囤粮、大环线起终点防跳点、偏航检测。"""
    db_file = tmp_path / "nationwide.db"
    trips_dir = tmp_path / "trips"
    tm = TripManager(db_file, trips_dir)

    # 1) 创建东北 G331 旅程，无高德 Key 纯离线状态也自动生成沿途城镇加油/快充/医院补给点！
    prof_ne = await tm.create_new_trip(
        trip_title="秋季兴安岭G331",
        origin_name="长白山",
        destination_name="满洲里",
        template_id="dongbei_g331",
    )
    tid_ne = prof_ne["trip_id"]
    pf_res = await tm.prefetch_trip_corridor(tid_ne)
    assert pf_res["ok"] is True
    assert pf_res["total_pois"] >= 9

    repo = RoadbookRepository(db_file, active_trip_id=tid_ne)
    repo.sync_trip_mode(tid_ne, prof_ne["route_mode"], prof_ne["destination_name"])
    # 车辆位于黑河 (50.245, 127.528) -> 断网下依然能查到黑河附近加油站与快充站（绝不返回 3000km 外的四川站点）
    ctx_ne = repo.get_route_context(50.2452, 127.5284, 135)
    assert ctx_ne["nearest_gas"] is not None
    assert ctx_ne["nearest_gas"]["direct_dist_km"] < 30.0
    assert ctx_ne["nearest_charger"] is not None
    assert ctx_ne["off_route"] is False

    # 偏离 G331 走廊 200km 外（如跳到沈阳以南）-> 自动识别偏航 off_route=True！
    ctx_off = repo.get_route_context(41.50, 121.00, 80)
    assert ctx_off["off_route"] is True
    assert ctx_off["corridor_offset_km"] > 50.0

    # 2) 起终点同城大环线（西宁 -> 青海湖 -> 敦煌 -> 张掖 -> 西宁）防跳点测试
    tid_loop = "trip_xining_loop"
    ensure_trip(db_file, tid_loop)
    prof_loop = await tm.apply_dynamic_itinerary(
        trip_id=tid_loop,
        mode="replace_route",
        trip_title="青甘闭环大环线",
        origin_name="西宁",
        destination_name="西宁",
        waypoints=[
            {"name": "西宁出发", "category": "city", "section_name": "西宁起点段"},
            {"name": "青海湖", "category": "viewpoint", "section_name": "青海湖段"},
            {"name": "大柴旦", "category": "city", "section_name": "柴达木段"},
            {"name": "敦煌", "category": "city", "section_name": "敦煌段"},
            {"name": "张掖", "category": "city", "section_name": "河西走廊段"},
            {"name": "西宁收官", "category": "city", "section_name": "西宁返程终点"},
        ],
    )
    repo.sync_trip_mode(tid_loop, "custom", prof_loop["destination_name"])

    # 刚在西宁 (36.6171, 101.7782) 发车（尚未打卡中段） -> 必须锁定第 1 站「西宁出发」，剩余里程 > 1500km！
    ctx_start = repo.get_route_context(36.6171, 101.7782, 2261)
    assert ctx_start["nearest"]["route_order"] == 1
    assert ctx_start["dist_to_lhasa_km"] > 1500

    # 模拟已打卡至第 5 站「张掖」，最后返回西宁 -> 此时应平滑锁定第 6 站「西宁收官」，剩余里程归 0！
    for ms in prof_loop["custom_milestones"]:
        if int(ms["route_order"]) <= 5:
            repo.mark_milestone_visited(int(ms["id"]))
    ctx_finish = repo.get_route_context(36.6171, 101.7782, 2261)
    assert ctx_finish["nearest"]["route_order"] == 6
    assert ctx_finish["dist_to_lhasa_km"] == 0


def test_universal_active_route_simulator_and_api() -> None:
    """验收 7：切换皖南川藏线模板后启动 `active_route` 仿真，GPS 自动行驶在安徽皖南而非川藏折多山。"""
    gps = GPSService(run_mode="mock_g318")
    sync_info = gps.sync_active_route(
        trip_title="皖南川藏线自驾",
        route_nodes=[
            {"name": "宁国", "lat": 30.6338, "lng": 118.9832, "altitude_m": 95},
            {"name": "桃岭六道弯", "lat": 30.4895, "lng": 118.5230, "altitude_m": 820},
            {"name": "宏村", "lat": 30.0012, "lng": 117.9890, "altitude_m": 265},
        ],
        activate=True,
    )
    assert sync_info["ready"] is True
    assert "active_route" in gps.get_scenarios_catalog()
    snap = gps.step_simulation_once(tick_sec=5.0)
    # 经度应在安徽 117°~119.5°E 之间（而非四川 101°E）
    assert 117.5 <= snap.lng <= 119.5

    with TestClient(app) as client:
        pf = client.post("/api/trips/prefetch_corridor")
        assert pf.status_code == 200
        assert pf.json()["ok"] is True
        original = pf.json()["active_profile"]["trip_id"]
        # Install an explicit route. A new daily profile intentionally has no active_route.
        created = client.post("/api/trips/create", json={"trip_title":"仿真路线", "template_id":"preset_g318"})
        assert created.json()["active_profile"]["route_mode"] == "preset_g318"
        sim_r = client.post("/api/sim/control", json={"scenario": "active_route", "speed_multiplier": 10.0})
        assert sim_r.status_code == 200
        assert sim_r.json()["scenario"] == "active_route"
        assert client.post("/api/trips/switch", json={"trip_id":original}).json()["ok"]


def test_colloquial_synonym_rag_tool_fallback_and_multispeaker_voiceprint(tmp_path: Path) -> None:
    """验收 8：零字面重合的同义词攻略检索、口语工具挂载兜底、主驾+副驾家人双声纹放行且拦截陌生歌手。"""
    db_file = tmp_path / "rag_vp.db"
    tm = TripManager(db_file, tmp_path / "trips")
    tid = "trip_synonym"
    ensure_trip(db_file, tid)

    guide_doc = (
        "# 青甘环线手册\n\n"
        "## 大柴旦补给章节\n"
        "离开镇子前一定在石化把92号加满。\n\n"
        "## 敦煌沙洲夜市吃喝章节\n"
        "胡羊焖饼和驴肉黄面味道地道。\n\n"
        "## 黑马河民宿黑店预警\n"
        "湖边板房宾馆隔音极差且经常停水，建议去刚察县城酒店过夜。"
    )
    tm.update_trip_profile(tid, {"custom_guide_doc": guide_doc})

    # 用户提问“今晚落脚住哪家客栈不踩坑”与“黑马河民宿黑店预警 / 刚察县城酒店过夜”字面词不同，但同属【住宿+避坑】语义簇！
    hit = tm.retrieve_guide_snippets(tid, user_query="今晚落脚睡哪不踩雷？", max_chars=180)
    assert "刚察县城" in hit or "黑马河" in hit

    # 口语化隐式指令必须稳定挂载座舱工具 Schema
    assert should_mount_cockpit_tools("油箱快见底了，看看前面咋样") is True
    assert should_mount_cockpit_tools("帮我把刚才那笔午饭算一下") is True
    assert should_mount_cockpit_tools("今天晚霞真好看啊") is False

    # 多人同行声纹白名单：录入主驾 driver + 副驾旅伴 copilot 正交向量，拦截第 3 个陌生车机歌手向量
    vp_store = tmp_path / "cabin_vp.json"
    asr = LocalASRVADService(model_dir=str(tmp_path), voiceprint_store_path=vp_store)
    vec_driver = np.zeros(512, dtype=np.float32)
    vec_driver[0] = 1.0
    vec_copilot = np.zeros(512, dtype=np.float32)
    vec_copilot[1] = 1.0
    vec_radio_singer = np.zeros(512, dtype=np.float32)
    vec_radio_singer[2] = 1.0

    asr.register_speaker_embedding(vec_driver, role="driver", label="老周(主驾)")
    st = asr.register_speaker_embedding(vec_copilot, role="copilot", label="小敏(副驾)")
    assert st["speaker_count"] == 2
    assert st["enabled"] is True

    # 重新从磁盘加载持久化声纹文件，验证多角色档案无损恢复
    asr_reloaded = LocalASRVADService(model_dir=str(tmp_path), voiceprint_store_path=vp_store)
    ok_d, sim_d, role_d, lbl_d = asr_reloaded.identify_cabin_speaker(np.zeros(1600, dtype=np.float32), precomputed_emb=vec_driver)
    ok_c, sim_c, role_c, lbl_c = asr_reloaded.identify_cabin_speaker(np.zeros(1600, dtype=np.float32), precomputed_emb=vec_copilot)
    ok_s, sim_s, _, _ = asr_reloaded.identify_cabin_speaker(np.zeros(1600, dtype=np.float32), precomputed_emb=vec_radio_singer)

    assert ok_d is True and role_d == "driver" and "老周" in lbl_d and sim_d > 0.95
    assert ok_c is True and role_c == "copilot" and "小敏" in lbl_c and sim_c > 0.95
    assert ok_s is False and sim_s < 0.1
