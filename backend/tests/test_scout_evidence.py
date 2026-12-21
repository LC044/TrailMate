from unittest.mock import AsyncMock, Mock
import pytest
from PIL import Image, ImageDraw
from app.blackboard import WorldStateBlackboard
from app.brain.vision_scout import (
    ManeuverAndVisionScout,
    normalize_scout_classification,
    compute_scene_novelty,
    compute_windshield_features,
)


def make_scout():
    return ManeuverAndVisionScout(None, WorldStateBlackboard(), Mock(), None, Mock(), None, AsyncMock())


@pytest.mark.parametrize(
    "category,detail,event",
    [
        ("slow_traffic_queue", "前方多辆车密集排队", "scout_traffic_queue"),
        ("livestock_or_obstacle", "前方落石占据车道", "scout_road_hazard_care"),
        ("dense_fog_cloud", "浓雾笼罩道路，视线受限", "scout_weather_fog_care"),
        ("icy_snow_road", "车道路面有积雪", "scout_road_weather_care"),
    ],
)
def test_road_findings_override_background(category, detail, event):
    result = normalize_scout_classification(
        dict(
            should_speak=True,
            score=9,
            scene_category=category,
            trigger_kind="scenic_highlight",
            visual_detail=detail + "，远处有经幡",
        )
    )
    assert result[0] and result[2:4] == ("road_weather_care", category)
    kind, priority, prompt = make_scout()._build_natural_visual_prompt(
        trigger_kind=result[2], category=category, visual_detail=detail, nearest_name="模拟"
    )
    assert (kind, priority) == (event, "P1")
    assert not any(t in prompt for t in ("暗冰", "双闪", "牲畜", "鸣笛"))


@pytest.mark.parametrize(
    "category,flag,detail",
    [
        ("ordinary_road", True, "普通路面，无经幡、牦牛或浓雾"),
        ("snow_peak_vista", "false", "远处连绵雪峰"),
        ("tunnel_interior", True, "远处有五彩经幡"),
        ("unknown", True, "山峦"),
        ("unclear", True, "车道模糊"),
        ("snow_peak_vista", True, ""),
    ],
)
def test_abstain(category, flag, detail):
    assert not normalize_scout_classification(
        dict(should_speak=flag, score=9, scene_category=category, visual_detail=detail)
    )[0]


@pytest.mark.parametrize(
    "subject,category,detail,expected",
    [
        ("街道", "snow_peak_vista", "商铺后面是雪山", False),
        ("车内", "open_landscape", "车窗后面是湖泊", False),
        ("道路|风景|车内", "open_landscape", "山路右侧是开阔水域", False),
        ("道路|天气", "dense_fog_cloud", "浓雾弥漫，能见度低", True),
        ("风景", "snow_peak_vista", "山路两侧是山丘，远处可见雪山", False),
        ("风景", "snow_peak_vista", "远处可见雪山，连绵的雪峰占据视野", True),
        ("道路", "prayer_flags_pass", "左侧路边有彩色经幡塔", True),
        ("道路", "prayer_flags_pass", "左侧未见白塔", False),
        ("道路", "livestock_or_obstacle", "羊群占据车道", True),
        ("天气", "dense_fog_cloud", "远处山体隐没在云雾中，路面清晰", False),
        ("天气", "dense_fog_cloud", "远处山体隐没，车道看不清", True),
        ("天气", "dense_fog_cloud", "山坡积雪，浓雾导致视线受限", True),
    ],
)
def test_qwen_drive_evidence(subject, category, detail, expected):
    result = normalize_scout_classification(
        dict(
            _scout_model="qwen3.5:9b",
            subject=subject,
            scene_category=category,
            score=9,
            visual_detail=detail,
            should_speak=True,
        )
    )
    assert result[0] is expected


def test_other_models_keep_their_own_scenic_judgement():
    assert normalize_scout_classification(
        dict(
            _scout_model="other",
            subject="道路",
            scene_category="snow_peak_vista",
            score=9,
            visual_detail="路边有壮观的连绵雪峰",
            should_speak=True,
        )
    )[0]


def test_lane_change_detected_with_static_sky():
    frame = Image.new("RGB", (960, 540), "#898989")
    initial = compute_windshield_features(frame)
    ImageDraw.Draw(frame).rectangle((400, 421, 553, 474), fill="red")
    change = compute_scene_novelty(initial, compute_windshield_features(frame))
    assert change["novelty"] < 0.115 and change["road_change"]
    assert not compute_scene_novelty(initial, initial)["road_change"]


@pytest.mark.asyncio
@pytest.mark.parametrize("res", [{"_error": "timeout"}, {"overtake_clear": "false"}, {}])
async def test_failed_comparison_never_announces_success(res):
    s = make_scout()
    img = Image.new("RGB", (640, 360))
    s.camera_rig.grab_raw_frame = AsyncMock(return_value=(img, True))
    s.analyze_with_scout = AsyncMock(return_value=res)
    event = await s._handle_overtake_completed(img, "test", 32, 55, 100)
    assert event["event"] == "overtake_not_confirmed"
    s._on_proactive_speak.assert_not_awaited()


@pytest.mark.asyncio
async def test_blocked_and_cancelled_requests_allow_next_frame():
    s = make_scout()
    img = Image.new("RGB", (640, 360))
    s.camera_rig.grab_raw_frame = AsyncMock(return_value=(img, True))
    s.analyze_with_scout = AsyncMock(side_effect=[{"_preempted": True}, {"_error": "timeout"}])
    for t in (100, 106):
        assert (await s._poll_micro_visual_transitions("road", 42, t))["event"] == "camera_uniform_frame"
    assert not s._in_tunnel_confirmed
    ImageDraw.Draw(img).rectangle((0, 0, 640, 180), fill="white")
    for t, reason in [(120, "periodic_yielded_to_dialogue"), (150, "periodic_unavailable")]:
        assert (await s._handle_periodic_scenic_scout("road", 42, t))["event"] == reason
    s._on_proactive_speak.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_camera_unplug_keeps_topic_cooldown():
    s = make_scout()
    s.camera_rig.run_mode = "real"
    s.camera_rig.live_uvc_slots = ["left"]
    s._last_scenic_scout_mono = 80
    s._in_tunnel_confirmed = True
    result = await s.on_telemetry_tick({"speed_kmh": 45}, now_mono=100)
    assert result["event"] == "camera_offline"
    assert not s._in_tunnel_confirmed and s._last_scenic_scout_mono == 80
    s.camera_rig.grab_raw_frame.assert_not_called()
    s._on_proactive_speak.assert_not_awaited()
