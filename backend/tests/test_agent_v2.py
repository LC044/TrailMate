"""
TrailMate Agent 2.0 核心架构全量验收测试套件：
严格覆盖 docs/agent_architecture_v2.md 第九节全部桌面仿真与真模型验收标准：
1. 跨天记忆连续性 (L1 胶囊 + L2 每日编年史 + L3 专属共同梗提取与跨天唤醒微标)
2. t=0ms 开口瞬间锁帧 (OnsetLatch) + 多视角语义路由 + 原味碎碎念保护 + 35s 跨轮合并 + 大疆场记 Markdown 手账导出
3. L0 工作记忆 sentence_ack 已播报进度追踪与中途打断 (Barge-in) 精确截断对齐
4. 怒江 72 拐连续发卡弯高驾驶负荷估算 + P0 穿透 / P1 挂起待出弯释放 / P2 压制与未回应指数退避
5. 本机 Silero-VAD + SenseVoice 真实中文 WAV 离线转写 + FastAPI /ws/hud 端到端闭环
"""

from __future__ import annotations

import time
from pathlib import Path

import piexif
import pytest
from fastapi.testclient import TestClient

from app.audio import LocalASRVADService
from app.blackboard import WorldStateBlackboard
from app.brain import AttentionGatekeeper, SlowBrain
from app.config import ROOT_DIR, Settings
from app.main import app, orchestrator
from app.memory import (
    CapsuleService,
    MemoryRecallEngine,
    WorkingMemory,
    connect_memory_db,
    ensure_trip,
)
from app.roadbook import RoadbookRepository
from app.sensors import CameraRigService, resolve_requested_camera_slots


@pytest.mark.asyncio
async def test_onset_latch_multiview_and_verbatim_journal_merge(tmp_path: Path) -> None:
    """验收项 2：t=0ms 开口瞬间锁帧 + 语义选左窗机位 + 原味碎碎念 + 35秒内补充合并 + Markdown 手账导出。"""
    db_file = tmp_path / "test_mem.db"
    trip_id = "test_g318_trip"
    ensure_trip(db_file, trip_id)

    rig = CameraRigService(
        trips_dir=tmp_path / "trips",
        slot_mapping={"front": "mock", "left": "mock", "right": "mock"},
        run_mode="mock_g318",
        enable_hybrid_uvc=False,
    )

    # t=0s 主驾在海拔 4298m 折多山垭口刚开口说话，立即锁帧！
    rig.latch_on_speech_start(
        lat=30.0731,
        lng=101.8039,
        altitude_m=4298.0,
        heading_deg=270.0,
        milestone_name="折多山垭口",
        now_mono=100.0,
    )

    # t=4s 说完话时车已经下坡开到了 4150m，且口语指定“左边雪山”
    utterance = "小豆帮我记一下：拍一下左边雪山，日照金山太绝了，零下十度也值了！"
    slots = resolve_requested_camera_slots(utterance, rig.available_slots)
    assert slots == ["left"]

    views = await rig.capture_views(
        slots=slots,
        lat=30.0600,
        lng=101.7800,
        altitude_m=4150.0,
        milestone_name="折多山垭口",
        trip_day=2,
        prefer_onset_latch=True,
        now_mono=104.0,
    )
    assert len(views) == 1
    assert views[0]["camera_slot"] == "left"
    assert views[0]["used_onset_latch"] is True
    # 验证照片与 EXIF 精确锁定在开口瞬间 t=0s 的 4298m，而非说完话时的 4150m！
    assert views[0]["altitude_m"] == 4298.0
    exif = piexif.load(views[0]["saved_path"])
    alt_num, alt_den = exif["GPS"][piexif.GPSIFD.GPSAltitude]
    assert round(alt_num / alt_den) == 4298

    capsules = CapsuleService(db_file, trip_id, journals_dir=tmp_path / "journals")
    cap = capsules.create_capsule(
        trip_day=2,
        source_mode="explicit_journal",
        section_name="康定-新都桥",
        nearest_milestone="折多山垭口",
        lat=views[0]["lat"],
        lng=views[0]["lng"],
        altitude_m=views[0]["altitude_m"],
        speed_kmh=35.0,
        user_raw_text=utterance,
        ai_reflection="金光铺满雪线太震撼啦！",
        media_items=views,
    )
    # 严禁篡改车主原话
    assert "日照金山太绝了，零下十度也值了！" in cap["user_raw_text"]
    assert "日照金山" in cap["tags"]

    # 12 秒后跨轮补充一句碎碎念 -> 自动合并进同一胶囊
    merged = capsules.append_to_capsule(
        capsule_id=cap["id"],
        extra_user_text="哦对，再补一句路边还有两头白牦牛",
    )
    assert merged is not None
    assert "两头白牦牛" in merged["user_raw_text"]
    assert "藏地生灵" in merged["tags"]

    md_path = capsules.export_trip_journal_markdown()
    md_content = md_path.read_text(encoding="utf-8")
    assert "Day 2" in md_content
    assert "4298m" in md_content
    assert "两头白牦牛" in md_content


@pytest.mark.asyncio
async def test_cross_day_chronicle_and_inside_joke_recall(tmp_path: Path) -> None:
    """验收项 1：Day 2 慢脑提取专属共同梗“黑牦牛”与高反记录 -> 跨天结算编年史 -> Day 4 精准跨天召回与微标点亮。"""
    db_file = tmp_path / "cross_day.db"
    trip_id = "trip_cross_day"
    ensure_trip(db_file, trip_id)

    cfg = Settings()
    bb = WorldStateBlackboard(trip_id=trip_id, trip_day=2, current_section="康定-新都桥", altitude_m=4298.0)
    bb.nearest_milestone = {"id": 1, "name": "折多山垭口", "direct_dist_km": 1.2, "altitude_m": 4298}
    wm = WorkingMemory(db_file, trip_id)
    caps = CapsuleService(db_file, trip_id, tmp_path / "journals")
    recall = MemoryRecallEngine(db_file, trip_id)
    repo = RoadbookRepository(settings.db_path if (settings := cfg) else db_file)

    async def _dummy_model() -> str:
        return "qwen3.5:9b"

    slow = SlowBrain(cfg, bb, repo, wm, caps, recall, _dummy_model)

    # Day 2 闲聊：车主给爱车起外号“黑牦牛”，并随口提到过四千米太阳穴有点胀
    wm.append_user_turn("以后咱管这台捷途旅行者叫黑牦牛，爬四千米大坡真猛！", trip_day=2)
    wm.append_user_turn("刚翻垭口的时候太阳穴有点胀，缓了缓好多了", trip_day=2)

    stats = await slow.consolidate_recent_dialogue(use_llm_enhancement=False)
    assert stats["memories_added"] >= 1
    assert stats["capsules_added"] >= 1

    # Day 2 收车跨天结算 -> 生成 L2 编年史
    chron = await slow.compile_day_chronicle(target_day=2, allow_llm_polish=False)
    assert chron is not None
    assert "Day2" in chron["summary_text"]

    # 推进到 Day 4 理塘草原巡航，车主询问前两天的共同记忆
    bundle = recall.recall_for_turn(
        user_text="小豆，你还记得前天咱们给车起了啥外号、在折多山咋样吗？",
        current_day=4,
        current_alt_m=4120.0,
        current_section="理塘-巴塘",
    )
    mem_prompt = bundle["memory_prompt"]
    assert "L2 跨天共同旅程编年史" in mem_prompt
    assert "黑牦牛" in mem_prompt
    assert bundle["recall_badge"] is not None
    assert "Day 2" in bundle["recall_badge"]["label"]


def test_l0_spoken_progress_alignment_on_barge_in(tmp_path: Path) -> None:
    """验收项 3：播完第 1 句、第 2 句刚出声时被打断 -> L0 记忆严格截断至第 1 句并标记打断态。"""
    db_file = tmp_path / "align.db"
    trip_id = "trip_align"
    ensure_trip(db_file, trip_id)
    wm = WorkingMemory(db_file, trip_id)

    wm.append_user_turn("跟我讲讲前面怒江七十二拐", trip_day=5)
    t_uid = wm.begin_assistant_turn(trip_day=5)
    wm.add_planned_sentence(t_uid, "前面12公里就是业拉山垭口啦！")
    wm.add_planned_sentence(t_uid, "翻过去紧接着就是落差近两千米的怒江七十二拐连续长下坡。")
    wm.add_planned_sentence(t_uid, "记得提前切手动M挡用发动机制动控速哦！")

    # 平板 WebAudio 仅实际播完了第 0 句，第 1、2 句还在队列里时主驾开口打断！
    wm.ack_sentence(t_uid, 0, "前面12公里就是业拉山垭口啦！")
    trunc = wm.interrupt_active_turn()

    assert trunc is not None
    assert trunc["was_interrupted"] is True
    assert "业拉山垭口" in trunc["spoken_text"]
    assert "手动M挡" not in trunc["spoken_text"]
    assert "打断" in trunc["spoken_text"]

    ctx = wm.get_context_messages()
    assert ctx[-1]["role"] == "assistant"
    assert "手动M挡" not in ctx[-1]["content"]


@pytest.mark.asyncio
async def test_hairpin_high_cognitive_load_gatekeeper_and_backoff(tmp_path: Path) -> None:
    """验收项 4：怒江 72 拐连续发卡弯触发 high 驾驶负荷 -> 压制 P2、挂起 P1 待出弯释放、放行 P0，并校验 P2 指数退避。"""
    db_file = tmp_path / "gate.db"
    trip_id = "trip_gate"
    ensure_trip(db_file, trip_id)

    cfg = Settings()
    repo = RoadbookRepository(cfg.db_path)
    recall = MemoryRecallEngine(db_file, trip_id)
    bb = WorldStateBlackboard(trip_id=trip_id, trip_day=6)

    # 模拟怒江 72 拐连续 4 个急转弯（航向角累计偏转 > 300°）
    headings = [40.0, 190.0, 35.0, 200.0]
    for i, h in enumerate(headings):
        lvl, yaw_sum, _ = bb._load_estimator.push_sample(speed_kmh=32.0, heading_deg=h, now_mono=100.0 + i * 8.0)
    bb.cognitive_load = lvl
    bb.yaw_change_2min_deg = yaw_sum
    bb.speed_kmh = 32.0
    bb.altitude_m = 4050.0
    assert bb.cognitive_load == "high"
    assert bb.yaw_change_2min_deg >= 250.0

    dispatched: list[tuple[str, str]] = []

    async def _on_dispatch(t_type: str, prio: str, prompt: str, auto_photo: bool) -> None:
        dispatched.append((t_type, prio))

    gk = AttentionGatekeeper(cfg, bb, repo, recall, _on_dispatch)
    gk.last_user_active_mono = 0.0

    # 1. 在高负荷急弯中跨越 4000m 关口 (P1) 且沉默已超 20 分钟 (P2)：P2 必须被抑制，P1 必须被挂起！
    res_high = await gk.evaluate_once(now_mono=1500.0)
    assert res_high is None
    assert len(dispatched) == 0
    assert gk._pending_p1 is not None

    # 2. 前方突遇极高危暗冰垭口围栏 (P0)：即便处于急弯高负荷也必须穿透播报！
    bb.nearest_milestone = {
        "id": 9991,
        "name": "业拉山暗冰急弯",
        "category": "pass",
        "direct_dist_km": 1.4,
        "altitude_m": 4658,
        "winter_ice_risk": "extreme",
        "driving_tips": "长下坡切低挡防暗冰",
        "geofence_radius_km": 3.0,
    }
    res_p0 = await gk.evaluate_once(now_mono=1540.0)
    assert res_p0 is not None and res_p0.priority == "P0"
    assert dispatched[-1][1] == "P0"

    # 3. 驶出急弯回到平直低负荷路面 -> 刚才挂起的 P1 高海拔关怀自动释放！
    bb.cognitive_load = "low"
    res_p1 = await gk.evaluate_once(now_mono=1580.0)
    assert res_p1 is not None and res_p1.priority == "P1"

    # 4. 验证 P2 主动破冰未获回应后的指数退避 (15m -> 30m)
    assert gk.current_p2_cooldown_minutes == 15.0
    res_p2 = await gk.evaluate_once(now_mono=2600.0)
    assert res_p2 is not None and res_p2.priority == "P2"
    # 60 秒过去车主未接茬 -> 触发退避翻倍至 30 分钟
    await gk.evaluate_once(now_mono=2670.0)
    assert gk.unanswered_p2_streak == 1
    assert gk.current_p2_cooldown_minutes == 30.0
    # 车主一开口，退避立即清零
    gk.mark_user_active(now_mono=2680.0)
    assert gk.current_p2_cooldown_minutes == 15.0


@pytest.mark.asyncio
async def test_local_silero_vad_and_sensevoice_real_wav() -> None:
    """验收项 5a：使用本机真实下载的 Silero-VAD 与 SenseVoice 模型离线识别真实中文 WAV 语音样本。"""
    cfg = Settings()
    if not (Path(cfg.sherpa_asr_model_dir) / "tokens.txt").is_file() or not Path(cfg.silero_vad_model_path).is_file():
        pytest.skip("local sherpa-onnx ASR/VAD weights not downloaded in this environment")
    asr = LocalASRVADService(
        model_dir=cfg.sherpa_asr_model_dir,
        silero_vad_path=cfg.silero_vad_model_path,
        run_mode="mock_g318",
    )
    ok = asr.init_models()
    assert ok is True
    assert asr.silero_vad_ready is True
    assert asr.sherpa_ready is True

    zh_wav = ROOT_DIR / "data" / "models" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue" / "test_wavs" / "zh.wav"
    if zh_wav.exists():
        text, _emo = await asr.transcribe_wav_bytes(zh_wav.read_bytes())
        assert len(text) >= 2


def test_agent_v2_rest_and_ws_protocol() -> None:
    """验收项 5b：FastAPI Agent 2.0 新增跨天记忆、开口锁帧与 sentence_ack WebSocket 协议端到端验证。"""
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        hud = h.json()["hud"]
        assert "blackboard" in hud
        assert hud["blackboard"]["trip_day"] >= 1

        onset = client.post("/api/speech/onset")
        assert onset.status_code == 200
        assert onset.json()["latched"] is True

        snap = client.post("/api/camera/snap", json={"slots": ["left", "right"]})
        assert snap.status_code == 200
        assert snap.json()["camera_slot"] == "left"
        assert snap.json()["used_onset_latch"] is True
        assert len(snap.json()["views"]) == 2

        mem = client.get("/api/agent/memory")
        assert mem.status_code == 200
        assert mem.json()["ok"] is True

        with client.websocket_connect("/ws/hud") as ws:
            first = ws.receive_json()
            assert first["type"] == "telemetry_tick"
            second = ws.receive_json()
            assert second["type"] == "memory_sync"
            ws.send_json({"type": "ping"})
            # 消费直到收到 pong
            for _ in range(4):
                msg = ws.receive_json()
                if msg.get("type") == "pong":
                    break
            else:
                pytest.fail("Did not receive pong over /ws/hud")


@pytest.mark.asyncio
async def test_live_local_qwen35_multimodal_fast_brain(tmp_path: Path) -> None:
    """验收项 6：真机联调本机 Ollama Qwen3.5:9b 统一多模态快脑（跨天记忆 + 车窗实拍图同步输入，流式口语输出）。"""
    from app.brain import FastBrain

    db_file = tmp_path / "live_llm.db"
    trip_id = "trip_live_llm"
    ensure_trip(db_file, trip_id)

    cfg = Settings()
    repo = RoadbookRepository(cfg.db_path)
    recall = MemoryRecallEngine(db_file, trip_id)
    recall.upsert_daily_chronicle(
        trip_day=1,
        summary_text="Day1(成都➔康定，最高2560m)：顺利进藏起点，车主给捷途旅行者起外号叫『黑牦牛』。",
    )
    recall.upsert_companion_memory(
        category="inside_joke",
        mem_key="joke_vehicle_nickname",
        content="车主给这台捷途旅行者起外号叫『黑牦牛』",
        origin_day=1,
    )

    bb = WorldStateBlackboard(trip_id=trip_id, trip_day=2, current_section="康定-新都桥", altitude_m=4298.0)
    rig = CameraRigService(
        trips_dir=tmp_path / "trips",
        slot_mapping={"left": "mock"},
        run_mode="mock_g318",
        enable_hybrid_uvc=False,
    )
    snaps = await rig.capture_views(["left"], 30.0731, 101.8039, 4298.0, "折多山垭口", trip_day=2)

    brain = FastBrain(cfg, repo, recall)
    brain.network_tier = "L3"
    await brain.ensure_local_ollama()

    mem_bundle = recall.recall_for_turn("看看左边雪山风景，咱们的车今天表现咋样？", 2, 4298.0, "康定-新都桥")
    emotions: list[str] = []

    async def _on_emo(emo: str, _prov: str) -> None:
        emotions.append(emo)

    sentences: list[str] = []
    providers: list[str] = []
    async for s, prov in brain.stream_reply(
        user_text="看看左边窗外雪山风景，顺便夸夸咱们的爱车！",
        blackboard=bb,
        working_context=[],
        memory_bundle=mem_bundle,
        media_snapshots=snaps,
        on_emotion=_on_emo,
    ):
        sentences.append(s)
        providers.append(prov)

    full_reply = "".join(sentences)
    assert len(full_reply) >= 8
    assert len(emotions) >= 1
    if brain.ollama_ready:
        assert any("local_ollama" in p for p in providers)


def test_phone_gps_push_and_startup_preflight_diagnostics() -> None:
    """验收项 7：手机离线北斗/GPS 局域网直推 (GPSLogger/JSON 协议 + 深峡谷路书海拔兜底) 与 8 大模块发车自检闭环。"""
    with TestClient(app) as client:
        # 先重置回桌面仿真态
        client.post("/api/sim/control", json={"scenario": "zheduoshan", "speed_multiplier": 8.0})

        diag0 = client.get("/api/diagnostics")
        assert diag0.status_code == 200
        pf0 = diag0.json()["preflight"]
        assert pf0["total_count"] == 8
        assert len(pf0["items"]) == 8
        gps_item0 = next(x for x in pf0["items"] if x["id"] == "gps_source")
        assert gps_item0["status"] == "degraded"
        assert "/api/gps/push?lat=%LAT" in pf0["phone_gps_guide"]["gpslogger_url"]
        assert len(pf0["spoken_brief"]) >= 12

        # 1. 模拟手机 GPSLogger GET 直推东达山垭口 (spd=10 m/s -> 36.0 km/h)
        r1 = client.get(
            "/api/gps/push?lat=29.7156&lng=98.0312&alt=5130&spd=10.0&hdg=285&sat=22&device=nova12_ultra"
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["ok"] is True
        assert d1["gps_source"] == "phone_push"
        assert d1["altitude_m"] == 5130.0
        assert d1["speed_kmh"] == 36.0

        # 此时发车自检中的「真实定位与海拔」模块应立即变绿 (ready)
        pf1 = client.get("/api/diagnostics").json()["preflight"]
        gps_item1 = next(x for x in pf1["items"] if x["id"] == "gps_source")
        assert gps_item1["status"] == "ready"
        assert "nova12_ultra" in gps_item1["badge"]
        assert pf1["ready_count"] == pf0["ready_count"] + 1

        # 2. 模拟深峡谷手机海拔丢失 (alt=0) 且未报航向 -> 自动用离线路书东达山海拔兜底并推算位移航向角
        r2 = client.post(
            "/api/gps/push",
            json={"lat": 29.7158, "lng": 98.0295, "alt": 0, "device": "nova12_ultra"},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["used_roadbook_altitude_fallback"] is True
        assert d2["altitude_m"] >= 4500.0

        # 3. 弱网断点续传：IndexedDB 队列补传的带原始时间戳历史点位按 recorded_at 回填黑匣子，
        #    不扰动实时 HUD 位置，且重复补传自动去重
        old_ts_ms = int((time.time() - 3600) * 1000)
        replay_body = {
            "lat": 29.7012,
            "lng": 98.0215,
            "alt": 5100,
            "spd": 8.0,
            "hdg": 270,
            "ts": old_ts_ms,
            "device": "nova12_ultra",
        }
        r3 = client.post("/api/gps/push", json=replay_body)
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["ok"] is True
        assert d3["gps_source"] == "phone_push_replay"
        assert d3["backfilled"] is True
        assert d3["deduped"] is False
        assert len(d3["recorded_at"]) == 19  # 'YYYY-MM-DD HH:MM:SS' 本地时间
        # 回放点不改变当前实时坐标（停留在 d2 的位置）
        assert abs(orchestrator.gps.state.lat - 29.7158) < 1e-4
        # 重复补传同一点自动去重
        r3b = client.post("/api/gps/push", json=replay_body)
        assert r3b.status_code == 200
        assert r3b.json()["deduped"] is True
        # 清理测试回填的假历史点，避免污染本地开发库足迹
        with connect_memory_db(Settings().db_path) as conn:
            conn.execute(
                "DELETE FROM telemetry_logs WHERE lat = ? AND lng = ?",
                (29.7012, 98.0215),
            )
            conn.commit()

        # 测完恢复仿真巡航
        client.post("/api/sim/control", json={"scenario": "zheduoshan", "speed_multiplier": 8.0})


def test_camera_device_list_and_select_api() -> None:
    """设置面板摄像头选择：设备枚举、机位热切换（mock/物理索引）、非法源拒绝与原配置恢复。"""
    with TestClient(app) as client:
        r = client.get("/api/camera/devices")
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True
        assert "slots" in d and "devices" in d
        assert "front" in d["slots"]
        orig_front = d["slots"]["front"]["source"]

        r2 = client.post("/api/camera/select", json={"slot": "front", "source": "mock"})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["ok"] is True
        assert d2["slot"] == "front"
        assert d2["slots"]["front"]["mode"] == "mock"

        # 设置面板摄像头预览帧：mock 机位应返回合法 JPEG，且不污染手账/广播
        rp = client.get("/api/camera/preview?slot=front")
        assert rp.status_code == 200
        assert rp.headers.get("content-type", "").startswith("image/jpeg")
        assert rp.content[:2] == b"\xff\xd8"

        r3 = client.post("/api/camera/select", json={"slot": "front", "source": "/no/such/video.mp4"})
        assert r3.status_code == 200
        assert r3.json().get("ok") is False
        assert r3.json().get("error") == "invalid_source"

        # 恢复原配置，避免污染本地 camera_slots.json
        r4 = client.post("/api/camera/select", json={"slot": "front", "source": orig_front})
        assert r4.status_code == 200
        assert r4.json()["ok"] is True
        assert r4.json()["slots"]["front"]["source"] == orig_front


@pytest.mark.asyncio
async def test_ai_cockpit_tool_calling_avatar_voice_personality(tmp_path: Path) -> None:
    """验收项 8：AI 自主调用座舱工具 (切换人物模型、切换音色、切换性格、发车自检) + 本机 Qwen3.5 真实流式工具调用闭环。"""
    from app.brain import FastBrain
    from app.main import orchestrator

    # 1. 验证 Orchestrator 5 类座舱工具处理与状态联动
    r_av = await orchestrator.handle_cockpit_tool("switch_avatar_model", {"avatar_id": "zhongli"})
    assert r_av["ok"] is True
    assert orchestrator.active_avatar_id == "zhongli"
    assert orchestrator.tts.voice_preset == "yunjian"

    r_p = await orchestrator.handle_cockpit_tool(
        "switch_companion_personality",
        {"personality": "witty_roast", "auto_moss_hazard": True},
    )
    assert r_p["ok"] is True
    assert orchestrator.companion_personality == "witty_roast"
    assert orchestrator.auto_moss_hazard is True

    r_v = await orchestrator.handle_cockpit_tool("switch_voice_preset", {"voice_preset": "xiaoni"})
    assert r_v["ok"] is True
    assert orchestrator.tts.voice_preset == "xiaoni"

    r_chk = await orchestrator.handle_cockpit_tool("run_system_preflight_check", {})
    assert r_chk["total_count"] == 8

    # 恢复默认初始态
    await orchestrator.handle_cockpit_tool("switch_avatar_model", {"avatar_id": "hiyori"})
    await orchestrator.handle_cockpit_tool(
        "switch_companion_personality",
        {"personality": "lively_cute", "auto_moss_hazard": False},
    )

    # 2. 若本机 Ollama Qwen3.5 在线，实测自然语言触发原生流式 Function Calling
    db_file = tmp_path / "tool_llm.db"
    trip_id = "trip_tool_llm"
    ensure_trip(db_file, trip_id)
    cfg = Settings()
    repo = RoadbookRepository(cfg.db_path)
    recall = MemoryRecallEngine(db_file, trip_id)
    called_tools: list[tuple[str, dict]] = []

    async def _mock_tool_handler(t_name: str, t_args: dict):
        called_tools.append((t_name, t_args))
        return {"ok": True, "tool": t_name, **t_args}

    brain = FastBrain(cfg, repo, recall, on_cockpit_tool=_mock_tool_handler)
    await brain.ensure_local_ollama()
    if brain.ollama_ready:
        bb = WorldStateBlackboard(trip_id=trip_id, trip_day=2, current_section="康定-新都桥", altitude_m=3600.0)
        mem_bundle = recall.recall_for_turn("把人物换成星野爱", 2, 3600.0, "康定-新都桥")
        sents = [
            s
            async for s, _p in brain.stream_reply(
                user_text="帮我把屏幕上的人物模型换成星野爱，声音切换成MOSS科幻音！",
                blackboard=bb,
                working_context=[],
                memory_bundle=mem_bundle,
            )
        ]
        assert any(t[0] == "switch_avatar_model" and t[1].get("avatar_id") == "hoshino_ai" for t in called_tools)
        assert len("".join(sents)) >= 4


@pytest.mark.asyncio
async def test_car_cabin_gtcrn_tenvad_3dspeaker_shield_and_mcp(tmp_path: Path) -> None:
    """验收项 9：车规开源 GTCRN 降噪 + TEN-VAD + 3D-Speaker 声纹锁防导航女声串音 + 标准 MCPServer 工具注册验证。"""
    from app.mcp_g318 import create_g318_mcp_server
    from app.tts.tts_router import TTSRouter

    mcp_srv = create_g318_mcp_server()
    tools = await mcp_srv.list_tools()
    assert len(tools) >= 7

    cfg = Settings()
    if (
        not (Path(cfg.sherpa_asr_model_dir) / "tokens.txt").is_file()
        or not (Path(cfg.sherpa_tts_model_dir) / "model.onnx").is_file()
        or not Path(cfg.speaker_embedding_model_path).is_file()
    ):
        pytest.skip("local sherpa-onnx cabin audio weights not downloaded in this environment")
    asr = LocalASRVADService(
        model_dir=cfg.sherpa_asr_model_dir,
        silero_vad_path=cfg.silero_vad_model_path,
        ten_vad_path=cfg.ten_vad_model_path,
        gtcrn_path=cfg.gtcrn_denoiser_model_path,
        speaker_model_path=cfg.speaker_embedding_model_path,
        voiceprint_store_path=tmp_path / "vp.json",
    )
    assert asr.init_models() is True
    assert asr.gtcrn_ready is True
    assert asr.ten_vad_ready is True
    assert asr.speaker_verify_ready is True

    driver_wav = (Path(cfg.sherpa_asr_model_dir) / "test_wavs" / "zh.wav").read_bytes()
    # 未录入声纹时默认放行所有人声
    r0 = await asr.transcribe_wav_bytes_detailed(driver_wav)
    assert r0["ok"] is True

    # 录入主驾声纹后，本人放行、模拟导航女声精准拦截
    enr = await asr.enroll_voiceprint_wav_bytes(driver_wav)
    assert enr["ok"] is True and enr["voiceprint"]["enabled"] is True

    r_self = await asr.transcribe_wav_bytes_detailed(driver_wav)
    assert r_self["ok"] is True and r_self["voiceprint_similarity"] >= 0.8

    tts = TTSRouter(sherpa_tts_dir=cfg.sherpa_tts_model_dir, voice_preset="xiaoxiao")
    nav_wav, _ = await tts._synthesize_local_offline("前方三百米急弯限速四十，请小心驾驶。")
    r_nav = await asr.transcribe_wav_bytes_detailed(nav_wav)
    assert r_nav["ok"] is False and r_nav["rejected_reason"] == "voiceprint_mismatch"

    mcp_srv = create_g318_mcp_server()
    tools = await mcp_srv.list_tools()
    assert len(tools) >= 7


@pytest.mark.asyncio
async def test_tts_self_echo_shield_without_driver_voiceprint(tmp_path: Path) -> None:
    """验收项 10：未录入主驾声纹时，AI 自身 TTS 外放回声（含模拟房间混响衰减）被 100% 识别为 tts_self_echo 拦截，而真实人声正常放行。"""
    import io
    import wave

    import numpy as np
    from app.tts.tts_router import TTSRouter

    cfg = Settings()
    if (
        not (Path(cfg.sherpa_asr_model_dir) / "tokens.txt").is_file()
        or not (Path(cfg.sherpa_tts_model_dir) / "model.onnx").is_file()
        or not Path(cfg.speaker_embedding_model_path).is_file()
    ):
        pytest.skip("local sherpa-onnx ASR/TTS/Speaker weights not downloaded in this environment")
    asr = LocalASRVADService(
        model_dir=cfg.sherpa_asr_model_dir,
        silero_vad_path=cfg.silero_vad_model_path,
        ten_vad_path=cfg.ten_vad_model_path,
        gtcrn_path=cfg.gtcrn_denoiser_model_path,
        speaker_model_path=cfg.speaker_embedding_model_path,
        voiceprint_store_path=tmp_path / "no_vp.json",
    )
    assert asr.init_models() is True
    assert asr.voiceprint_enabled is False

    tts = TTSRouter(sherpa_tts_dir=cfg.sherpa_tts_model_dir, voice_preset="xiaoyi")
    ai_line = "哈喽我是小豆，今天陪你开捷途旅行者勇闯川藏南线三一八！"
    tts_wav, _ = await tts._synthesize_local_offline(ai_line, preset="xiaoyi")
    assert len(tts_wav) > 24000

    # 登记 AI 正在外放的文本与 TTS 参考音频
    asr.register_tts_spoken_text(ai_line)
    assert asr.register_tts_reference_wav("xiaoyi", tts_wav) is True

    # 模拟平板扬声器外放 -> 房间 18ms 反射混响 + 轻微底噪 -> 被麦克风重新拾取
    with wave.open(io.BytesIO(tts_wav), "rb") as wf:
        sr = wf.getframerate()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    delay = int(sr * 0.018)
    reverb = pcm * 0.72
    if len(pcm) > delay:
        reverb[delay:] += pcm[:-delay] * 0.22
    rng = np.random.default_rng(42)
    reverb += rng.normal(0.0, 0.002, size=reverb.shape).astype(np.float32)
    echo_wav = asr.encode_f32_to_wav_bytes(reverb, sample_rate=sr)

    r_echo = await asr.transcribe_wav_bytes_detailed(echo_wav)
    assert r_echo["ok"] is False
    assert r_echo["rejected_reason"] == "tts_self_echo"

    # 同一时间窗内，真实人类语音（zh.wav）依然 100% 顺畅放行！
    human_wav = (Path(cfg.sherpa_asr_model_dir) / "test_wavs" / "zh.wav").read_bytes()
    r_human = await asr.transcribe_wav_bytes_detailed(human_wav)
    assert r_human["ok"] is True and len(r_human["text"]) >= 2


@pytest.mark.asyncio
async def test_generic_task_based_llm_router_and_settings_api(tmp_path: Path) -> None:
    """验收项 11：通用多任务大模型路由（单全模态复用 / 分任务混搭省钱 / 纯本地零费用 / 密钥脱敏保留 / 在线测速接口）。"""
    from app.brain.llm_router import LLMRouterManager

    cfg = Settings(_env_file=None)
    store_file = tmp_path / "llm_routing.json"
    router = LLMRouterManager(cfg, store_path=store_file)

    # 1. 方案 A：单全模态模型全包 (一把 Key 通吃 chat + vision，后台记忆走本地免费)
    router.update_from_payload(
        {
            "slots": {
                "chat": {
                    "mode": "cloud",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "api_key": "sk-test-bailian-12345678",
                    "model": "qwen-vl-max",
                    "supports_vision": True,
                },
                "vision": {"mode": "inherit_chat"},
                "background": {"mode": "local_only"},
            }
        }
    )
    ep_chat = router.resolve_cloud_endpoint("chat", "L1")
    ep_vis = router.resolve_cloud_endpoint("vision", "L1")
    ep_bg = router.resolve_cloud_endpoint("background", "L1")
    assert ep_chat is not None and ep_chat.model == "qwen-vl-max"
    assert ep_vis is not None and ep_vis.model == "qwen-vl-max" and ep_vis.api_key == "sk-test-bailian-12345678"
    assert ep_bg is None  # 后台任务默认走本地免费，0 云端消耗

    # L2 弱网自动暂停视觉上云防卡死，chat 仍可走百字节文本并关闭多跳工具
    assert router.resolve_cloud_endpoint("vision", "L2") is None
    ep_chat_l2 = router.resolve_cloud_endpoint("chat", "L2")
    assert ep_chat_l2 is not None and ep_chat_l2.enable_tools is False

    # 2. 验证脱敏回显与留空保留原密钥 (前端保存其它字段时不会冲掉已存 API Key)
    pub = router.to_public_dict(["qwen3.5:9b"])
    assert pub["slots"]["chat"]["has_api_key"] is True
    assert "****" in pub["slots"]["chat"]["api_key_masked"]
    assert "1234" not in pub["slots"]["chat"]["api_key_masked"]

    # 模拟前端未重填密码框 (api_key="") 仅切换为分任务省钱混搭：低价纯文本聊天 + 同平台高精视觉自动共用主 Key + 独立免费后台 Flash
    router2 = LLMRouterManager(cfg, store_path=store_file)
    router2.update_from_payload(
        {
            "slots": {
                "chat": {"model": "qwen-turbo", "api_key": "", "supports_vision": False},
                "vision": {
                    "mode": "custom",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "model": "qwen-vl-plus",
                    "api_key": "",  # 同域名自动共享 chat 的百炼 Key
                },
                "background": {
                    "mode": "custom",
                    "base_url": "https://open.bigmodel.cn/api/paas/v4",
                    "model": "glm-4-flash",
                    "api_key": "glm-free-key-99887766",
                },
            }
        }
    )
    c2 = router2.resolve_cloud_endpoint("chat", "L1")
    v2 = router2.resolve_cloud_endpoint("vision", "L1")
    b2 = router2.resolve_cloud_endpoint("background", "L1")
    assert c2 is not None and c2.model == "qwen-turbo" and c2.api_key == "sk-test-bailian-12345678"
    assert v2 is not None and v2.model == "qwen-vl-plus" and v2.api_key == "sk-test-bailian-12345678"
    assert b2 is not None and b2.model == "glm-4-flash" and b2.api_key == "glm-free-key-99887766"

    # 3. 验证 REST 接口 GET /api/llm/config 与离线槽位测速 POST /api/llm/test
    with TestClient(app) as client:
        r_get = client.get("/api/llm/config")
        assert r_get.status_code == 200
        body = r_get.json()
        assert body["ok"] is True and len(body["templates"]) >= 5 and "chat" in body["slots"]
        r_test = client.post("/api/llm/test", json={"slot": "offline"})
        assert r_test.status_code == 200






