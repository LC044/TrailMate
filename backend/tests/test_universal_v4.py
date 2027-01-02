"""
TrailMate V4 通用自驾 AI 具身旅伴五大核心模块端到端自动化验收测试套件：
1. 多旅程建档隔离、正式发车初始化清空脏数据（保留声纹与API密钥）、自然日自动跨天结算编年史；
2. 口头动态行程规划 (`update_trip_itinerary`) 与自定义人设提示词 + 外部 Markdown 攻略检索 (`retrieve_guide_snippets`)；
3. 大硬盘黑匣子归档：自适应高密 GPS（1s 弯道加密 / 2.5s 巡航 / 3min 停车休眠）+ 后台静默 GPS-EXIF 延时拍照流；
4. 每日事件时间轴（3 分钟同话题聚合去噪 + 自动关联底片 + `recall_timeline_moment` 原话/照片精准回溯）+ 手账删改 + ZIP 图文轨迹包下载；
5. 任务 5 `scout` 后台视觉观察哨（跟慢车吐槽 ➔ `[BEFORE|AFTER]` 双帧超车完成核验夸赞 ➔ 急刹看图）+ 口头自定义条件触发器 (`event_triggers`)。
"""

from __future__ import annotations

import datetime as dt
import io
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.blackboard import WorldStateBlackboard
from app.brain import AttentionGatekeeper, LLMRouterManager, ManeuverAndVisionScout, build_system_prompt
from app.config import Settings
from app.main import app, orchestrator
from app.memory import CapsuleService, MemoryRecallEngine, TimelineService, WorkingMemory, ensure_trip
from app.roadbook import (
    BlackboxArchiver,
    ExpenseAndRangeService,
    RoadbookRepository,
    TimelapseReelAndImportService,
    TripManager,
    gcj02_to_wgs84,
    haversine_km,
    parse_photo_exif,
    wgs84_to_gcj02,
)
from app.sensors import CameraRigService


@pytest.mark.asyncio
async def test_pillar1_multi_trip_isolation_reset_and_calendar_rollover(tmp_path: Path) -> None:
    """模块 1 验收：多旅程独立隔离、正式发车清空脏数据不伤其他旅程与密钥、自然日跨天自动结算编年史。"""
    db_file = tmp_path / "v4_trips.db"
    trips_dir = tmp_path / "trips"
    tm = TripManager(db_file, trips_dir)

    # 创建旅程 A (青甘环线) 与旅程 B (海南环岛)
    prof_a = await tm.create_new_trip(
        trip_title="五一青甘大环线",
        origin_name="西宁",
        destination_name="敦煌",
        vehicle_name="坦克300",
        template_id="qinggan_loop",
    )
    tid_a = prof_a["trip_id"]
    wm_a = WorkingMemory(db_file, tid_a)
    wm_a.append_user_turn("青海湖这边的油菜花开了没", trip_day=1)

    prof_b = await tm.create_new_trip(
        trip_title="冬季海南环岛",
        origin_name="海口",
        destination_name="三亚",
        vehicle_name="Model Y",
        template_id="hainan_ring",
    )
    tid_b = prof_b["trip_id"]
    assert tm.get_active_trip_id() == tid_b
    assert len(tm.list_trips()) >= 2

    # 往旅程 B 塞入联调脏数据 (对话、胶囊、时间轴、轨迹、触发器)
    wm_b = WorkingMemory(db_file, tid_b)
    wm_b.append_user_turn("桌面测试乱说一句话", trip_day=2)
    cap_b = CapsuleService(db_file, tid_b, tmp_path / "journals")
    cap_b.create_capsule(2, "explicit_journal", "文昌段", "木兰湾", 19.61, 110.75, 20, 45.0, "测试脏手账")
    tl_b = TimelineService(db_file, tid_b)
    tl_b.record_event(2, "departure", "测试发车", "测试摘要", "海口", 20.04, 110.19, 15, 30.0)
    arch = BlackboxArchiver(db_file, trips_dir)
    arch.maybe_log_dense_gps(tid_b, {"lat": 20.04, "lng": 110.19, "altitude_m": 15, "speed_kmh": 40}, now_mono=10.0)
    tm.update_trip_profile(tid_b, {"current_day": 3})

    # 对旅程 B 执行「正式发车初始化 / 清空测试脏数据」
    reset_prof = tm.reset_trip_for_departure(tid_b, started_date="2026-12-15")
    assert reset_prof["current_day"] == 1
    assert cap_b.list_capsules() == []
    assert tl_b.list_events() == []
    assert arch.get_archive_stats(tid_b, 1)["total_gps_points"] == 0

    # 验证旅程 A 的数据 100% 完好无损！
    wm_a_reloaded = WorkingMemory(db_file, tid_a)
    assert any("青海湖" in m["content"] for m in wm_a_reloaded.get_context_messages())

    # 验证自然日自动跨天结算：假设出发日为 2026-12-15 (Day 1)，次日 2026-12-16 早上首次通电
    cap_b.create_capsule(1, "explicit_journal", "海口-文昌", "木兰湾灯塔", 19.61, 110.75, 25, 50.0, "第一天风车海岸太治愈了")
    from app.memory import connect_memory_db

    with connect_memory_db(db_file) as conn:
        conn.execute(
            "UPDATE trip_meta SET started_date = '2026-12-15', last_rollover_date = '2026-12-15', current_day = 1 WHERE trip_id = ?",
            (tid_b,),
        )
        conn.commit()

    expected_day = tm.check_calendar_rollover_needed(tid_b, today_override="2026-12-16")
    assert expected_day == 2
    recall_b = MemoryRecallEngine(db_file, tid_b)
    chron = recall_b.build_deterministic_day_summary(1)
    assert chron is not None
    assert "木兰湾灯塔" in chron["summary_text"]


@pytest.mark.asyncio
async def test_pillar1_and_2_dynamic_itinerary_and_custom_persona_guide_rag(tmp_path: Path) -> None:
    """模块 1.4 & 模块 2 验收：口头动态改路线刷新目的地里程 + 去硬编码人设与外部 Markdown 攻略精准检索。"""
    db_file = tmp_path / "v4_route_rag.db"
    trips_dir = tmp_path / "trips"
    tm = TripManager(db_file, trips_dir)
    tid = "trip_custom_west"
    ensure_trip(db_file, tid)

    # 模拟车主途中口头说：“接下来不去理塘了，改去新都桥、塔公草原、丹巴，终点改到四姑娘山！”
    prof = await tm.apply_dynamic_itinerary(
        trip_id=tid,
        mode="replace_route",
        trip_title="川西雪山藏寨小环线",
        origin_name="新都桥",
        destination_name="四姑娘山",
        vehicle_name="理想L8",
        waypoints=[
            {"name": "新都桥", "category": "city", "section_name": "新都桥摄影长廊", "driving_tips": "注意路边停车安全"},
            {"name": "塔公草原", "category": "viewpoint", "section_name": "新都桥-塔公段", "cultural_story": "雅拉雪山与木雅金塔同框"},
            {"name": "丹巴", "category": "city", "section_name": "牦牛谷大峡谷段"},
            {"name": "四姑娘山", "category": "viewpoint", "section_name": "巴朗山-双桥沟段"},
        ],
    )
    assert prof["destination_name"] == "四姑娘山"
    assert prof["vehicle_name"] == "理想L8"
    assert prof["custom_milestone_count"] == 4

    repo = RoadbookRepository(db_file, active_trip_id=tid)
    repo.sync_trip_mode(tid, prof["route_mode"], prof["destination_name"])
    # 车辆当前位于新都桥 (30.0365, 101.4847)
    r_ctx = repo.get_route_context(30.0365, 101.4847, 3460)
    assert r_ctx["destination_name"] == "四姑娘山"
    assert r_ctx["dist_to_lhasa_km"] > 50.0
    ahead_names = [m["name"] for m in r_ctx["ahead"]]
    assert "塔公草原" in ahead_names

    # 导入自定义人设提示词 + 多章节 Markdown 外部避坑攻略
    guide_md = (
        "# 川西环线私藏避坑攻略\n\n"
        "## 新都桥与塔公段美食机位\n"
        "塔公草原不要进收费围栏，直接导航『姑弄村』溪流边免费拍雅拉雪山倒影！午饭推荐新都桥牦牛菌汤锅。\n\n"
        "## 丹巴甲居藏寨住宿建议\n"
        "住三号观景台附近藏家民宿，早上八点晨雾散开拍梨花藏寨最佳。\n\n"
        "## 四姑娘山双桥沟游玩贴士\n"
        "观光车直接坐到终点红杉林再一路往下玩，布达拉峰公路大片必拍。"
    )
    updated = tm.update_trip_profile(
        tid,
        {
            "custom_persona_prompt": "请称呼车主为『周哥』，说话像十年户外老领队一样干脆利落。",
            "custom_guide_doc": guide_md,
        },
    )

    snippet = tm.retrieve_guide_snippets(
        tid,
        user_query="塔公草原去哪拍雅拉雪山不踩坑？吃啥好？",
        current_section="新都桥-塔公段",
        max_chars=220,
    )
    assert "姑弄村" in snippet
    assert "牦牛菌汤锅" in snippet

    bb = WorldStateBlackboard(trip_id=tid, trip_day=1, destination_name="四姑娘山", dist_to_lhasa_km=r_ctx["dist_to_lhasa_km"])
    sys_prompt = build_system_prompt(
        blackboard=bb,
        memory_block="",
        trip_profile=updated,
        guide_snippets=snippet,
    )
    assert "理想L8" in sys_prompt
    assert "川西雪山藏寨小环线" in sys_prompt
    assert "周哥" in sys_prompt
    assert "姑弄村" in sys_prompt
    assert "距四姑娘山:" in sys_prompt


@pytest.mark.asyncio
async def test_pillar3_adaptive_high_density_gps_and_timelapse_archiver(tmp_path: Path) -> None:
    """模块 3 验收：弯道 1s 加密 / 巡航 2.5s 高密 / 停车 180s 自动休眠 + 自定义大硬盘目录静默延时拍照流。"""
    db_file = tmp_path / "v4_blackbox.db"
    ssd_dir = tmp_path / "external_ssd_archive"
    tid = "trip_blackbox"
    ensure_trip(db_file, tid)

    arch = BlackboxArchiver(db_file, tmp_path / "default_trips")

    # 1. t=10.0s 起步首点 -> 必记
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0000, "lng": 101.9000, "altitude_m": 2600, "speed_kmh": 45.0, "heading_deg": 90.0, "source": "phone_push"},
        dense_interval_sec=2.5,
        now_mono=10.0,
    ) is True

    # 2. t=11.1s (仅隔 1.1s < 2.5s)，但未转弯 (航向 92°) -> 不记
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0001, "lng": 101.9001, "altitude_m": 2602, "speed_kmh": 45.0, "heading_deg": 92.0, "source": "phone_push"},
        dense_interval_sec=2.5,
        now_mono=11.1,
    ) is False

    # 3. t=11.3s (隔 1.3s < 2.5s)，发卡弯航向偏转 25° (>= 10°) -> 立即触发 1s 弯道加密！
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0002, "lng": 101.9003, "altitude_m": 2605, "speed_kmh": 38.0, "heading_deg": 116.0, "source": "phone_push"},
        dense_interval_sec=2.5,
        now_mono=11.3,
    ) is True

    # 4. t=14.0s (隔 2.7s >= 2.5s) 直道巡航 -> 正常高密落库
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0005, "lng": 101.9008, "altitude_m": 2610, "speed_kmh": 50.0, "heading_deg": 117.0, "source": "phone_push"},
        dense_interval_sec=2.5,
        now_mono=14.0,
    ) is True

    # 5. 停车休眠测试：t=20.0s 开始停车 (speed=0)，前 180s 内每 20s 记心跳，超过 180s (t=230s) 自动休眠不写库！
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0005, "lng": 101.9008, "altitude_m": 2610, "speed_kmh": 0.0, "heading_deg": 117.0, "source": "phone_push"},
        now_mono=35.0,
    ) is True
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0005, "lng": 101.9008, "altitude_m": 2610, "speed_kmh": 0.0, "heading_deg": 117.0, "source": "phone_push"},
        now_mono=240.0,
    ) is False
    # 重新踩油门起步 -> 立即唤醒恢复记录！
    assert arch.maybe_log_dense_gps(
        tid,
        {"lat": 30.0008, "lng": 101.9012, "altitude_m": 2615, "speed_kmh": 32.0, "heading_deg": 120.0, "source": "phone_push"},
        now_mono=245.0,
    ) is True

    # 6. 后台静默延时拍照归档至自定义大硬盘目录 `ssd_dir`
    rig = CameraRigService(trips_dir=tmp_path / "cam", slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)
    tl_shot = await arch.maybe_capture_timelapse(
        trip_id=tid,
        trip_day=1,
        camera_rig=rig,
        telemetry={"lat": 30.0731, "lng": 101.8039, "altitude_m": 4298, "speed_kmh": 42.0, "heading_deg": 270.0},
        nearest_place="折多山垭口",
        archive_dir_override=str(ssd_dir),
        interval_sec=20,
        now_mono=100.0,
    )
    assert tl_shot is not None
    assert Path(tl_shot["file_path"]).is_file()
    assert str(ssd_dir) in tl_shot["file_path"]

    # 5 秒后未满 20s 间隔 -> 静默跳过
    skipped = await arch.maybe_capture_timelapse(
        trip_id=tid,
        trip_day=1,
        camera_rig=rig,
        telemetry={"lat": 30.0731, "lng": 101.8039, "altitude_m": 4298, "speed_kmh": 42.0},
        nearest_place="折多山垭口",
        archive_dir_override=str(ssd_dir),
        interval_sec=20,
        now_mono=105.0,
    )
    assert skipped is None

    stats = arch.get_archive_stats(tid, 1, archive_dir_override=str(ssd_dir))
    assert stats["disk_free_gb"] > 0
    assert stats["total_gps_points"] == 5
    assert stats["today_timelapse_count"] == 1


@pytest.mark.asyncio
async def test_pillar4_timeline_merge_recall_capsule_edit_and_zip_download(tmp_path: Path) -> None:
    """模块 4 验收：时间轴短碎词去噪、3 分钟同话题合并、自动绑定延时底片、`recall_timeline_moment` 原话回溯、胶囊删改与 ZIP+GPX 导出。"""
    db_file = tmp_path / "v4_timeline.db"
    trips_dir = tmp_path / "trips"
    tid = "trip_tl"
    ensure_trip(db_file, tid)

    wm = WorkingMemory(db_file, tid)
    tl = TimelineService(db_file, tid)
    arch = BlackboxArchiver(db_file, trips_dir)
    rig = CameraRigService(trips_dir=trips_dir, slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)

    # 先存一张后台延时底片，验证后续纯语音聊天锚点能自动绑定当刻车窗照片！
    shot = await arch.maybe_capture_timelapse(
        tid,
        1,
        rig,
        {"lat": 30.0731, "lng": 101.8039, "altitude_m": 4298, "speed_kmh": 36.0},
        "折多山观景台",
        interval_sec=10,
        now_mono=50.0,
    )
    assert shot is not None

    # 1. 无意义短碎词/控制词必须被过滤，不污染时间轴
    assert tl.record_dialogue_moment(1, "嗯嗯", "好嘞", "折多山", 30.07, 101.80, 4298, 36.0, now_mono=60.0) is None
    assert tl.record_dialogue_moment(1, "换个声音", "已切换", "折多山", 30.07, 101.80, 4298, 36.0, now_mono=65.0) is None

    # 2. 180 秒内两轮关于“折多山牦牛肉干”的实质对话应自动合并为 1 个时间轴事件，且串联全部 turn_uids 与延时照片！
    u1 = wm.append_user_turn("前面下折多山到新都桥哪家牦牛肉干正宗不踩坑？", trip_day=1)
    a1 = wm.begin_assistant_turn(trip_day=1)
    wm.add_planned_sentence(a1, "进新都桥镇口右手边老藏家风干牦牛肉最地道！")
    wm.finalize_active_turn()
    ev1 = tl.record_dialogue_moment(
        1,
        "前面下折多山到新都桥哪家牦牛肉干正宗不踩坑？",
        "进新都桥镇口右手边老藏家风干牦牛肉最地道！",
        "折多山垭口",
        30.0731,
        101.8039,
        4298,
        35.0,
        user_turn_uid=u1,
        assistant_turn_uid=a1,
        now_mono=100.0,
    )
    assert ev1 is not None
    assert ev1["photo_path"] == shot["file_path"]

    u2 = wm.append_user_turn("他们家能不能抽真空寄回西安老家？", trip_day=1)
    a2 = wm.begin_assistant_turn(trip_day=1)
    wm.add_planned_sentence(a2, "可以现切现抽真空，顺丰三天就到西安啦！")
    wm.finalize_active_turn()
    ev2 = tl.record_dialogue_moment(
        1,
        "他们家能不能抽真空寄回西安老家？",
        "可以现切现抽真空，顺丰三天就到西安啦！",
        "折多山垭口",
        30.0731,
        101.8039,
        4298,
        35.0,
        user_turn_uid=u2,
        assistant_turn_uid=a2,
        now_mono=195.0,  # 距上轮 95s <= 180s -> 合并！
    )
    assert ev2 is not None
    assert ev2["id"] == ev1["id"]
    assert len(tl.list_events(trip_day=1)) == 1

    # 3. 验证 AI 回溯工具 `recall_moment_detail` 能精确捞回刚才两轮逐字原话 + 存档照片预览！
    recalled = tl.recall_moment_detail("牦牛肉干", trip_day=1)
    assert recalled["ok"] is True
    assert recalled["matched_count"] == 1
    mom = recalled["moments"][0]
    assert mom["has_archived_photo"] is True
    assert mom["photo_data_url"].startswith("data:image/jpeg;base64,")
    all_verbatim = " ".join(t["text"] for t in mom["verbatim_dialogue"])
    assert "抽真空寄回西安" in all_verbatim
    assert "老藏家风干牦牛肉" in all_verbatim

    # 4. 验证 FastAPI 在线胶囊编辑/删除与 `.zip` 完整图文手账轨迹包下载
    with TestClient(app) as client:
        created_cap = orchestrator.capsules.create_capsule(
            trip_day=orchestrator.blackboard.trip_day,
            source_mode="explicit_journal",
            section_name="折多山段",
            nearest_milestone="折多山观景台",
            lat=30.0731,
            lng=101.8039,
            altitude_m=4298,
            speed_kmh=0.0,
            user_raw_text="原句有点错别字",
        )
        cid = created_cap["id"]
        patch_r = client.patch(
            f"/api/capsules/{cid}",
            json={"user_raw_text": "修正后的折多山日照金山随手记", "nearest_milestone": "折多山4298垭口", "tags": "雪山,日照金山"},
        )
        assert patch_r.status_code == 200
        assert patch_r.json()["capsule"]["user_raw_text"] == "修正后的折多山日照金山随手记"

        orchestrator.archiver.maybe_log_dense_gps(
            orchestrator.active_trip_id,
            {"lat": 30.0731, "lng": 101.8039, "altitude_m": 4298, "speed_kmh": 48.0},
            now_mono=500.0,
        )
        zip_r = client.get("/api/journal/download_zip")
        assert zip_r.status_code == 200
        assert zip_r.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(zip_r.content), "r") as zf:
            names = set(zf.namelist())
            assert "旅途手账.md" in names
            assert "朋友圈文案速览.txt" in names
            assert "每日事件时间轴.md" in names
            assert "gps_track.gpx" in names
            md_txt = zf.read("旅途手账.md").decode("utf-8")
            assert "修正后的折多山日照金山随手记" in md_txt
            gpx_xml = zf.read("gps_track.gpx").decode("utf-8")
            root = ET.fromstring(gpx_xml)
            assert root.tag.endswith("gpx")

        del_r = client.delete(f"/api/capsules/{cid}")
        assert del_r.status_code == 200
        assert del_r.json()["ok"] is True


@pytest.mark.asyncio
async def test_pillar5_task5_vision_scout_maneuvers_and_custom_triggers(tmp_path: Path) -> None:
    """模块 5 验收：任务 5 `scout` 本机视觉观察哨（跟慢车吐槽 ➔ 前后双帧超车完成夸赞）与自定义条件提醒触发。"""
    db_file = tmp_path / "v4_scout.db"
    trips_dir = tmp_path / "trips"
    tid = "trip_scout"
    ensure_trip(db_file, tid)

    cfg = Settings()
    router = LLMRouterManager(cfg, store_path=tmp_path / "llm_routing.json")
    pub = router.to_public_dict(["qwen3.5:9b", "qwen3.5:4b"])
    assert "scout" in pub["slots"]
    assert pub["slots"]["scout"]["mode"] == "local_only"
    sc_ep = router.resolve_scout_endpoint(network_tier="L1", resolved_local_model="qwen3.5:9b")
    assert sc_ep.is_local is True
    assert "qwen3" in sc_ep.model

    bb = WorldStateBlackboard(trip_id=tid, trip_day=1, current_section="雅安-泸定直道", altitude_m=1680.0)
    rig = CameraRigService(trips_dir=trips_dir, slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)
    tl = TimelineService(db_file, tid)

    proactive_spoken: list[tuple[str, str, str]] = []

    async def _on_speak(t_type: str, prio: str, prompt: str, _photo: bool) -> None:
        proactive_spoken.append((t_type, prio, prompt))

    async def _resolve_local() -> str:
        return "qwen3.5:9b"

    scout = ManeuverAndVisionScout(
        cfg=cfg,
        blackboard=bb,
        camera_rig=rig,
        llm_router=router,
        timeline_service=tl,
        resolve_local_model=_resolve_local,
        on_proactive_speak=_on_speak,
    )

    # 1. 触发「跟慢车压速」视觉观察哨检测（真实调用本机 Ollama qwen3.5:9b 识别前方蓝色重型大货车！）
    r_slow = await scout.trigger_simulated_maneuver("slow_car")
    assert r_slow["event"] == "slow_lead_vehicle"
    assert scout._following_slow_frame is not None
    assert any(x[0] == "scout_slow_lead_vehicle" for x in proactive_spoken)
    # 校验安全红线：提示词中必须包含严禁盲超的安全约束
    slow_prompt = next(x[2] for x in proactive_spoken if x[0] == "scout_slow_lead_vehicle")
    assert "严禁" in slow_prompt and "对向无车" in slow_prompt

    # 2. 紧接着触发「提速超车完成」双帧 `[BEFORE | AFTER]` 拼接核验夸赞，并自动写入每日事件时间轴！
    r_pass = await scout.trigger_simulated_maneuver("overtake")
    assert r_pass["event"] == "overtake_completed"
    assert Path(r_pass["photo_path"]).is_file()
    assert any(x[0] == "scout_overtake_completed" for x in proactive_spoken)
    events = tl.list_events(trip_day=1)
    assert any("超车" in e["title"] for e in events)

    # 3. 验证车主自定义条件触发器 (`near_place` + `altitude_cross`) 到点精准触发并记入时间轴
    repo = RoadbookRepository(db_file, active_trip_id=tid)
    recall = MemoryRecallEngine(db_file, tid)
    gk = AttentionGatekeeper(cfg, bb, repo, recall, _on_speak, timeline_service=tl)
    tr = gk.create_custom_trigger(
        trip_id=tid,
        trigger_kind="near_place",
        target_place="汉中",
        radius_km=20.0,
        remind_message="快到汉中了，准备下高速吃热面皮！",
    )
    assert tr["status"] == "active"

    # 车辆驶入汉中 8km 范围内 (33.0676, 107.0238)
    bb.lat = 33.0900
    bb.lng = 107.0300
    cand = await gk.evaluate_once(now_mono=900.0)
    assert cand is not None
    assert cand.trigger_type == "custom_user_trigger"
    assert "热面皮" in cand.prompt
    assert gk.list_custom_triggers(tid, include_fired=False) == []


@pytest.mark.asyncio
async def test_pillar6_dashboard_analytics_footprint_and_timelapse_star() -> None:
    """模块 6 验收：全景数据与足迹看板接口 (`/api/dashboard/overview`)、事件原话下钻、延时底片读取与一键收藏进手账。"""
    tid = orchestrator.active_trip_id
    day = orchestrator.blackboard.trip_day

    base_mono = time.monotonic() + 120.0
    # 写入一段爬坡轨迹与一张延时底片用于看板聚合校验
    orchestrator.archiver.maybe_log_dense_gps(
        tid,
        {"lat": 30.0508, "lng": 101.9625, "altitude_m": 2560, "speed_kmh": 48.0, "heading_deg": 270.0},
        now_mono=base_mono,
    )
    orchestrator.archiver.maybe_log_dense_gps(
        tid,
        {"lat": 30.0620, "lng": 101.9100, "altitude_m": 2890, "speed_kmh": 54.0, "heading_deg": 285.0},
        now_mono=base_mono + 10.0,
    )
    tl_frame = await orchestrator.archiver.maybe_capture_timelapse(
        trip_id=tid,
        trip_day=day,
        camera_rig=orchestrator.camera_rig,
        telemetry={"lat": 30.0620, "lng": 101.9100, "altitude_m": 2890, "speed_kmh": 54.0, "heading_deg": 285.0},
        nearest_place="折多塘爬坡段",
        interval_sec=5,
        now_mono=base_mono + 30.0,
    )
    assert tl_frame is not None
    u_uid = orchestrator.working_memory.append_user_turn("这段爬坡动力还挺猛的！", trip_day=day)
    ev = orchestrator.timeline.record_event(
        trip_day=day,
        event_type="dialogue_moment",
        title="💬 聊到爬坡动力",
        summary="车主夸爬坡动力充沛",
        location_name="折多塘爬坡段",
        lat=30.0620,
        lng=101.9100,
        altitude_m=2890,
        speed_kmh=54.0,
        photo_path=tl_frame["file_path"],
        turn_uids=[u_uid],
    )

    with TestClient(app) as client:
        dash_r = client.get("/api/dashboard/overview")
        assert dash_r.status_code == 200
        dash = dash_r.json()
        assert dash["ok"] is True
        assert dash["kpis"]["raw_gps_points"] >= 2
        assert dash["kpis"]["max_altitude_m"] >= 2890
        if dash["trip_profile"]["route_mode"] == "cruise":
            assert dash["route_nodes"] == [] and not dash["route_geometry"]["polyline"]
        else:
            assert len(dash["route_nodes"]) >= 1
        assert len(dash["track_points"]) >= 2
        assert len(dash["timelapse_frames"]) >= 1

        # 校验事件下钻逐字原话接口与高清底片读取接口
        det_r = client.get(f"/api/timeline/{ev['id']}/detail")
        assert det_r.status_code == 200
        det = det_r.json()
        assert det["ok"] is True
        assert any("爬坡动力" in t["spoken_text"] for t in det["verbatim_turns"])

        img_r = client.get(f"/api/media/timelapse/{tl_frame['id']}")
        assert img_r.status_code == 200
        assert img_r.headers["content-type"] == "image/jpeg"
        assert len(img_r.content) > 1000

        # 校验延时底片一键收藏升级为正式手账胶囊
        star_r = client.post(f"/api/timelapse/{tl_frame['id']}/star")
        assert star_r.status_code == 200
        star_data = star_r.json()
        assert star_data["ok"] is True
        assert "延时精选" in star_data["capsule"]["tags"]
        orchestrator.capsules.delete_capsule(int(star_data["capsule"]["id"]))
        orchestrator.timeline.delete_event(int(ev["id"]))


@pytest.mark.asyncio
async def test_tier1_gcj02_wgs84_and_route_geometry_cache(tmp_path: Path) -> None:
    """第一档验收 1：WGS-84 <-> GCJ-02 高精度转换（误差 < 5m）与驾车路线几何/ETA SQLite 本地缓存。"""
    lat0, lng0 = 30.0508, 101.9625  # 康定
    g_lat, g_lng = wgs84_to_gcj02(lat0, lng0)
    assert (g_lat, g_lng) != (lat0, lng0)
    w_lat, w_lng = gcj02_to_wgs84(g_lat, g_lng)
    err_m = haversine_km(lat0, lng0, w_lat, w_lng) * 1000.0
    assert err_m < 5.0

    db_file = tmp_path / "route_geom.db"
    tm = TripManager(db_file, tmp_path / "trips")
    prof = await tm.create_new_trip(
        trip_title="青甘大环线几何测试",
        origin_name="西宁",
        destination_name="敦煌",
        template_id="qinggan_loop",
    )
    tid = prof["trip_id"]
    geom = await tm.compute_and_cache_driving_route(tid)
    assert len(geom["polyline"]) >= 4
    assert geom["total_road_km"] > 500
    assert geom["total_duration_min"] > 300

    analytics = tm.build_dashboard_analytics(tid)
    assert analytics["route_geometry"]["total_road_km"] == geom["total_road_km"]
    assert len(analytics["route_geometry"]["polyline"]) == len(geom["polyline"])


@pytest.mark.asyncio
async def test_tier1_expense_ledger_dynamic_range_p1_alert_and_zip(tmp_path: Path) -> None:
    """第一档验收 2：随口记账本、动态剩余续航扣减、P1 低续航防抛锚预警与 ZIP 账单导出。"""
    db_file = tmp_path / "ledger.db"
    trips_dir = tmp_path / "trips"
    tm = TripManager(db_file, trips_dir)
    prof = await tm.create_new_trip(
        trip_title="独库账本续航测试",
        origin_name="独山子",
        destination_name="库车",
        template_id="duku_yili",
    )
    tid = prof["trip_id"]
    ledger = ExpenseAndRangeService(db_file)
    archiver = BlackboxArchiver(db_file, trips_dir)

    # 初始在 0km 处加油 320 元，表显续航 150km
    r1 = ledger.record_entry(
        trip_id=tid,
        trip_day=1,
        category="油费",
        amount_cny=320.0,
        title="独山子加满92号汽油",
        location_name="独山子",
        remaining_range_km=150.0,
        current_driven_km=0.0,
    )
    assert r1["entry"]["category"] == "fuel_energy"
    assert r1["range_status"]["live_remaining_range_km"] == 150.0
    assert r1["range_status"]["is_alert"] is False

    # 再记一笔午餐 128 元
    ledger.record_entry(
        trip_id=tid,
        trip_day=1,
        category="餐饮",
        amount_cny=128.0,
        title="那拉提手抓肉午餐",
        location_name="那拉提",
        current_driven_km=25.0,
    )

    # 模拟车辆行驶约 75km（从 44.33N 往南开到 43.65N），剩余续航应跌破 90km 警戒线并触发 P1 预警！
    archiver.maybe_log_dense_gps(
        tid,
        {"lat": 44.33, "lng": 84.89, "altitude_m": 1200, "speed_kmh": 60, "heading_deg": 180, "source": "phone_push"},
        now_mono=10.0,
    )
    archiver.maybe_log_dense_gps(
        tid,
        {"lat": 43.65, "lng": 84.89, "altitude_m": 2100, "speed_kmh": 60, "heading_deg": 180, "source": "phone_push"},
        now_mono=25.0,
    )
    summary = ledger.get_ledger_and_range_summary(tid, next_supply_km=68.0, next_supply_name="乔尔玛补给点")
    assert summary["total_cny"] == 448.0
    assert summary["range_status"]["live_remaining_range_km"] < 85.0
    assert summary["range_status"]["is_alert"] is True

    dispatched: list[tuple[str, str, str]] = []

    async def _on_disp(ttype: str, prio: str, prompt: str, auto_photo: bool) -> None:
        dispatched.append((ttype, prio, prompt))

    cfg = Settings(db_path=db_file, trips_dir=trips_dir)
    bb = WorldStateBlackboard(trip_id=tid, trip_day=1, destination_name="库车")
    bb.nearest_gas = {"name": "乔尔玛加油站", "direct_dist_km": 68.0}
    repo = RoadbookRepository(db_file, active_trip_id=tid)
    recall = MemoryRecallEngine(db_file, tid)
    tl = TimelineService(db_file, tid)
    gk = AttentionGatekeeper(
        cfg=cfg,
        blackboard=bb,
        roadbook=repo,
        recall_engine=recall,
        on_dispatch=_on_disp,
        timeline_service=tl,
        ledger_service=ledger,
    )
    gk.last_user_active_mono = 0.0
    cand = await gk.evaluate_once(now_mono=50.0)
    assert cand is not None
    assert cand.trigger_type == "fuel_range_p1_alert"
    assert cand.priority == "P1"

    # 验证导出 ZIP 包内包含 旅途花费账单.md 与 旅途花费账单.csv
    zip_bytes, _ = tm.build_journal_zip_bundle(tid)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert "旅途花费账单.md" in names
        assert "旅途花费账单.csv" in names
        md_txt = zf.read("旅途花费账单.md").decode("utf-8")
        assert "448" in md_txt
        assert "独山子加满92号汽油" in md_txt


@pytest.mark.asyncio
async def test_tier1_ffmpeg_hud_timelapse_mp4_and_external_photo_geotagging(tmp_path: Path) -> None:
    """第一档验收 3：FFmpeg HUD 水印延时 MP4 合成 + 无 GPS 相机大片自动匹配黑匣子轨迹反填坐标与时间轴对齐。"""
    from PIL import Image

    with TestClient(app) as client:
        # 1. 写入一条已知时间戳的黑匣子轨迹点，然后上传一张无 EXIF GPS 的微单测试照片
        from app.memory import connect_memory_db

        target_ts = time.strftime("%Y-%m-%d %H:%M:%S") if "time" in globals() else dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with connect_memory_db(orchestrator.roadbook.db_path) as conn:
            conn.execute(
                """
                INSERT INTO telemetry_logs (recorded_at, trip_id, lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier, is_simulated)
                VALUES (?, ?, 29.9958, 101.9565, 4298, 46.0, 268.0, 18, 'L1', 0)
                """,
                (target_ts, orchestrator.active_trip_id),
            )
            conn.commit()

        raw_img = Image.new("RGB", (960, 640), color=(36, 98, 145))
        img_buf = io.BytesIO()
        raw_img.save(img_buf, format="JPEG", quality=85)
        img_bytes = img_buf.getvalue()

        epoch_ms = int(dt.datetime.strptime(target_ts, "%Y-%m-%d %H:%M:%S").timestamp() * 1000)
        imp_r = client.post(
            "/api/media/import_external",
            files=[("files", ("DJI_Action5_SnowPeak.jpg", img_bytes, "image/jpeg"))],
            data={"client_mtimes": f"[{epoch_ms}]", "caption": "大疆运动相机折多山雪峰"},
        )
        assert imp_r.status_code == 200
        imp_data = imp_r.json()
        assert imp_data["ok"] is True
        assert imp_data["imported_count"] == 1
        item0 = imp_data["items"][0]
        assert item0["geo_source"] == "blackbox_track_match"
        assert item0["altitude_m"] == 4298
        assert abs(item0["lat"] - 29.9958) < 0.01

        # 验证归档后的照片文件也已自动嵌入标准 GPS EXIF
        ev_img_r = client.get(item0["photo_url"])
        assert ev_img_r.status_code == 200
        parsed_after = parse_photo_exif(Image.open(io.BytesIO(ev_img_r.content)))
        assert parsed_after["has_gps"] is True
        assert abs(parsed_after["lat"] - 29.9958) < 0.01

        # 2. 触发一键合成 HUD 遥测水印 MP4 延时大片并校验视频流可播放
        syn_r = client.post("/api/timelapse/synthesize", json={"fps": 10})
        assert syn_r.status_code == 200
        syn_data = syn_r.json()
        assert syn_data["ok"] is True
        vid = syn_data["video"]
        assert vid["duration_sec"] >= 2.0

        vid_r = client.get(vid["play_url"])
        assert vid_r.status_code == 200
        assert vid_r.headers["content-type"] == "video/mp4"
        assert len(vid_r.content) > 2048
        assert b"ftyp" in vid_r.content[:64]

        # 清理测试生成的胶囊、时间轴与测试视频
        client.delete(f"/api/media/video/{vid['id']}")
        orchestrator.capsules.delete_capsule(int(item0["capsule_id"]))
        orchestrator.timeline.delete_event(int(item0["timeline_event_id"]))

