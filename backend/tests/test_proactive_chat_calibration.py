"""
主动聊天 (Proactive Chat) 实车标定与防复读仲裁回归测试：
1. 前挡有效视野裁切（剔除底部静态车头引擎盖）与隧道进出 2s 微状态揭幕检测；
2. 晴空突入垭口高山浓雾（高天光 + 饱和度骤降）P1 护航快速唤醒与同雾区防复读；
3. 同类连绵雪山 12 分钟防复读 vs 垭口五彩经幡独立类别自动晋升；
4. AttentionGatekeeper 与 ManeuverAndVisionScout 全局冷却时钟、未回应指数退避与车主开口重置协同；
5. CameraRigService 动态挂载真实 `.mp4` 行车视频源及 `/api/sim/video_source` 接口。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.blackboard import WorldStateBlackboard
from app.brain.gatekeeper import AttentionGatekeeper, PriorityTier
from app.brain.llm_router import LLMRouterManager
from app.brain.vision_scout import (
    ManeuverAndVisionScout,
    VisualTopicMemory,
    compute_windshield_features,
    normalize_scout_classification,
)
from app.config import Settings
from app.main import app
from app.memory import MemoryRecallEngine, TimelineService, ensure_trip
from app.roadbook import RoadbookRepository
from app.sensors.camera_rig import CameraRigService


def _make_dashcam_tunnel_frame() -> Image.Image:
    """构造带底部明亮白色 SUV 引擎盖（模拟车灯反光）、但上方为幽暗拱顶隧道的实车前挡帧。"""
    img = Image.new("RGB", (960, 540), (34, 34, 38))
    draw = ImageDraw.Draw(img)
    # 幽暗隧道拱壁与微弱顶灯
    draw.arc([(180, 50), (780, 420)], start=180, end=360, fill=(65, 62, 56), width=5)
    draw.rectangle([(0, 260), (960, 415)], fill=(48, 48, 52))
    # 底部 24% 亮白色自家引擎盖（过去全图均值 > 65 会漏检隧道，裁除后 sky_luma < 50）
    draw.rectangle([(0, 412), (960, 540)], fill=(228, 232, 236))
    return img


def _make_dashcam_sunny_snow_pass_frame(with_flags: bool = False) -> Image.Image:
    """构造隧道出口豁然开朗的高原明亮蓝天连绵雪峰帧（可选带垭口五彩经幡）。"""
    img = Image.new("RGB", (960, 540), (105, 168, 238))
    draw = ImageDraw.Draw(img)
    # 湛蓝天空 + 高对比度雪峰与深色岩石层次
    draw.polygon([(0, 310), (160, 130), (340, 270), (540, 115), (740, 265), (920, 145), (960, 310)], fill=(244, 248, 255))
    draw.polygon([(160, 130), (255, 270), (95, 270)], fill=(78, 86, 102))
    draw.polygon([(540, 115), (650, 265), (470, 265)], fill=(72, 82, 98))
    if with_flags:
        draw.line([(60, 190), (880, 250)], fill=(239, 68, 68), width=7)
        draw.line([(60, 206), (880, 266)], fill=(250, 204, 21), width=7)
        draw.line([(60, 222), (880, 282)], fill=(34, 197, 94), width=7)
    # 公路与底部白色车头
    draw.rectangle([(0, 310), (960, 415)], fill=(68, 72, 78))
    draw.rectangle([(0, 415), (960, 540)], fill=(225, 228, 232))
    return img


def _make_dashcam_dense_fog_frame() -> Image.Image:
    """构造高山垭口突发浓雾漫路帧（高天光 >= 180、低色彩饱和度 <= 15）。"""
    img = Image.new("RGB", (960, 540), (192, 196, 200))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (960, 250)], fill=(196, 200, 204))
    draw.polygon([(520, 230), (960, 165), (960, 412), (460, 412)], fill=(138, 132, 124))
    draw.rectangle([(0, 320), (560, 412)], fill=(148, 152, 156))
    draw.rectangle([(0, 412), (960, 540)], fill=(224, 226, 228))
    return img


def test_hood_crop_tunnel_features_and_category_dedup() -> None:
    tunnel_img = _make_dashcam_tunnel_frame()
    feat_tunnel = compute_windshield_features(tunnel_img)
    # 全图亮度因白色引擎盖偏高，但前挡上沿拱顶亮度与对比度准确落在隧道区间
    assert feat_tunnel.full_luma > 65.0
    assert feat_tunnel.sky_luma < 72.0
    assert feat_tunnel.horizon_std < 26.0

    # 验证分类归一化：雪峰画面中只要识别出五彩经幡，自动提升至独立类别 prayer_flags_pass
    ok_flag, sc_flag, kind_flag, cat_flag, _, _ = normalize_scout_classification(
        {
            "should_speak": True,
            "score": 9,
            "trigger_kind": "scenic_highlight",
            "scene_category": "snow_peak_vista",
            "topic_key": "雪山经幡",
            "visual_detail": "前方连绵雪峰与路边五彩经幡同框，视野豁然开朗",
        }
    )
    assert ok_flag is True
    assert sc_flag == 9
    assert kind_flag == "scenic_highlight"
    assert cat_flag == "prayer_flags_pass"

    # 验证浓雾即使被模型误标为 score=7 ordinary_road，也会被安全校准为 road_weather_care P1 浓雾提醒
    ok_fog, _, kind_fog, cat_fog, _, _ = normalize_scout_classification(
        {
            "should_speak": False,
            "score": 7,
            "trigger_kind": "none",
            "scene_category": "ordinary_road",
            "topic_key": "大雾路段",
            "visual_detail": "前方山体被浓雾笼罩，能见度极低",
        }
    )
    assert ok_fog is True
    assert kind_fog == "road_weather_care"
    assert cat_fog == "dense_fog_cloud"

    # 验证视觉话题记忆：同一雪峰 3 分钟内不重复唠叨，但跨类别遇到五彩经幡与高山浓雾均可正常触发
    mem = VisualTopicMemory()
    assert mem.check_duplicate("snow_peak_vista", "雪峰露头", "远处连绵雪山主峰清晰可见", now_mono=100.0) is None
    mem.record_spoken("snow_peak_vista", "雪峰露头", "远处连绵雪山主峰清晰可见", now_mono=100.0)

    dup = mem.check_duplicate("snow_peak_vista", "连绵雪山", "前方垭口雪山主峰在蓝天下清晰可见", now_mono=260.0)
    assert dup is not None and "category_cooldown" in dup

    assert mem.check_duplicate("prayer_flags_pass", "垭口经幡", "五彩经幡与雪山同框", now_mono=280.0) is None
    assert mem.check_duplicate("dense_fog_cloud", "垭口浓雾", "前方冲入浓雾能见度骤降", now_mono=320.0) is None


@pytest.mark.asyncio
async def test_tunnel_exit_reveal_fog_wakeup_and_unified_backoff(tmp_path: Path) -> None:
    db_file = tmp_path / "proactive_calib.db"
    trips_dir = tmp_path / "trips"
    tid = "trip_calib"
    ensure_trip(db_file, tid)

    cfg = Settings()
    router = LLMRouterManager(cfg, store_path=tmp_path / "routing.json")
    bb = WorldStateBlackboard(trip_id=tid, trip_day=2, current_section="折多山隧道至垭口", altitude_m=4180.0)
    rig = CameraRigService(trips_dir=trips_dir, slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)
    repo = RoadbookRepository(db_file, active_trip_id=tid)
    recall = MemoryRecallEngine(db_file, tid)
    tl = TimelineService(db_file, tid)

    dispatched: list[tuple[str, str, str]] = []

    async def _on_dispatch(t_type: str, prio: PriorityTier, prompt: str, _photo: bool) -> None:
        gk.record_external_proactive(prio, now_mono=current_clock["mono"])
        dispatched.append((t_type, prio, prompt))

    current_clock = {"mono": 100.0}
    gk = AttentionGatekeeper(cfg, bb, repo, recall, _on_dispatch, timeline_service=tl)
    gk.last_user_active_mono = 10.0

    async def _resolve_local() -> str:
        return "qwen3.5:9b"

    scout = ManeuverAndVisionScout(
        cfg=cfg,
        blackboard=bb,
        camera_rig=rig,
        llm_router=router,
        timeline_service=tl,
        resolve_local_model=_resolve_local,
        on_proactive_speak=_on_dispatch,
        gatekeeper=gk,
    )

    mock_vlm_queue: list[dict[str, Any]] = [
        {
            "should_speak": True,
            "score": 9,
            "trigger_kind": "scenic_highlight",
            "scene_category": "snow_peak_vista",
            "topic_key": "出洞雪峰经幡",
            "visual_detail": "刚出隧道眼前连绵雪峰与路边五彩经幡迎面展开",
        },
        {
            "should_speak": True,
            "score": 9,
            "trigger_kind": "road_weather_care",
            "scene_category": "dense_fog_cloud",
            "topic_key": "高山团雾",
            "visual_detail": "公路突然冲进浓雾云海，能见度明显下降",
        },
    ]

    async def _fake_analyze(_data_url: str, _instruction: str) -> dict[str, Any]:
        return mock_vlm_queue.pop(0) if mock_vlm_queue else {"should_speak": False, "score": 3}

    scout.analyze_with_scout = _fake_analyze  # type: ignore[method-assign]

    # 1. 隧道内连续行驶 8 秒：全程静默不触发 VLM，但锁定 _in_tunnel_confirmed
    rig.inject_external_frame("front", _make_dashcam_tunnel_frame(), mark_live=True)
    for step in range(0, 9, 2):
        current_clock["mono"] = 100.0 + step
        bb.silence_min = 1.5
        ev = await scout.on_telemetry_tick(
            telemetry={"speed_kmh": 45.0, "heading_deg": 270.0},
            now_mono=current_clock["mono"],
        )
        assert ev is None
    assert scout._in_tunnel_confirmed is True
    assert len(dispatched) == 0

    # 2. 第 110 秒驶出隧道洞口，迎面蓝天雪峰与经幡 -> 2s 微状态机立刻捕捉天光暴涨并唤醒 VLM 主动感叹！
    rig.inject_external_frame("front", _make_dashcam_sunny_snow_pass_frame(with_flags=True), mark_live=True)
    current_clock["mono"] = 112.0
    ev_exit = await scout.on_telemetry_tick(
        telemetry={"speed_kmh": 48.0, "heading_deg": 271.0},
        now_mono=current_clock["mono"],
    )
    assert ev_exit is not None
    assert ev_exit["event"] == "periodic_scenic_discovery"
    assert ev_exit["post_tunnel_exit"] is True
    assert ev_exit["category"] == "prayer_flags_pass"
    assert len(dispatched) == 1
    assert dispatched[0][0] == "scout_tunnel_exit"
    # Gatekeeper 全局主动时钟已同步，避免紧接着再发沉默破冰
    assert gk.last_proactive_mono == 112.0
    assert gk.awaiting_user_reply_since == 0.0  # 出隧道感叹不要求回应

    # 3. 车主 50 秒未回话，陈述不计拒答，但前方突入高山浓雾 (P1) 依然被微状态机及时唤醒护航！
    rig.inject_external_frame("front", _make_dashcam_dense_fog_frame(), mark_live=True)
    for t_fog in (160.0, 163.0):
        current_clock["mono"] = t_fog
        ev_fog = await scout.on_telemetry_tick(
            telemetry={"speed_kmh": 38.0, "heading_deg": 272.0},
            now_mono=t_fog,
        )
    assert gk.unanswered_p2_streak == 0
    assert ev_fog is not None
    assert ev_fog["priority"] == "P1"
    assert ev_fog["category"] == "dense_fog_cloud"
    assert dispatched[-1][0] == "scout_weather_fog_care"
    assert "视野受限" in dispatched[-1][2]
    assert "浓雾" in dispatched[-1][2] and "双闪" not in dispatched[-1][2]

    # 4. 车主开口回应一句话 -> 未回应指数退避立即清零
    gk.mark_user_active(now_mono=170.0)
    assert gk.unanswered_p2_streak == 0


def test_sim_video_source_mount_and_unmount_api(tmp_path: Path) -> None:
    video_file = tmp_path / "mini_dashcam.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(video_file), fourcc, 10.0, (320, 180))
    for i in range(20):
        frame = np.full((180, 320, 3), (40 + i * 3, 90, 150), dtype=np.uint8)
        writer.write(frame)
    writer.release()
    assert video_file.is_file()

    with TestClient(app) as client:
        r_mount = client.post(
            "/api/sim/video_source",
            json={
                "slot": "front",
                "video_path": str(video_file),
                "speed_multiplier": 2.0,
                "start_sec": 0.2,
                "loop": True,
            },
        )
        assert r_mount.status_code == 200
        body = r_mount.json()
        assert body["ok"] is True
        assert body["slot"] == "front"
        assert body["active"] is True

        r_stat = client.get("/api/sim/video_source")
        assert r_stat.status_code == 200
        assert "front" in r_stat.json()["video_replay"]
        assert "front" in r_stat.json()["live_cameras"]

        r_unmount = client.post("/api/sim/video_source", json={"slot": "front", "video_path": ""})
        assert r_unmount.status_code == 200
        assert r_unmount.json()["active"] is False
