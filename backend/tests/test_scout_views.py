import io
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw

from app.blackboard import WorldStateBlackboard
from app.brain.vision_scout import ManeuverAndVisionScout, SCENERY_PROMPT
from app.brain.visual_memory import VisualMemory
from app.memory import ensure_trip, TimelineService, MemoryRecallEngine
from app.roadbook.trip_manager import TripManager
from app.sensors.camera_rig import CameraRigService


@pytest.mark.asyncio
async def test_failed_camera_open_cannot_clear_new_replay(tmp_path, monkeypatch):
    rig = CameraRigService(tmp_path, {"front": "mock"})
    rig._running = True

    async def mount_during_open(*args):
        rig._video_status["front"] = {"active": True}
        rig.inject_external_frame("front", landscape())
        rig._running = False
        return None

    monkeypatch.setattr("app.sensors.camera_rig.asyncio.to_thread", mount_during_open)
    await rig._uvc_slot_loop("front", 0)
    assert "front" in rig.recent_scout_frames()
    await rig.unmount_video_source("front")
    assert "front" not in rig.live_uvc_slots


def landscape(gold=False):
    im = Image.new("RGB", (640, 360), "#306ac2" if not gold else "#ef9844")
    d = ImageDraw.Draw(im)
    d.polygon([(0, 280), (205, 60), (402, 230), (513, 70), (640, 270), (640, 360), (0, 360)], fill="#e0e8ef")
    d.rectangle((0, 280, 640, 360), fill="#17442f")
    return im


def observer(root):
    db = root / "trip.db"
    ensure_trip(db, "one")
    bb = WorldStateBlackboard(trip_id="one", current_section="山谷", silence_min=2)
    rig = CameraRigService(root, {"front": "mock", "left": "mock", "right": "mock"})
    router = Mock()
    router.resolve_scout_endpoint.return_value = Mock(
        model="qwen3.5:9b", base_url="http://localhost:11434/v1", is_local=True
    )
    s = ManeuverAndVisionScout(
        None, bb, rig, router, TimelineService(db, "one"), AsyncMock(), AsyncMock(return_value=True)
    )
    s.analyze_with_scout = AsyncMock(return_value=result("山顶被云层遮住"))
    return s


def result(detail, cat="snow_peak_vista"):
    return dict(should_speak=True, scene_category=cat, score=9, visual_detail=detail, topic_key="雪峰")


def choose(s, t, img, slot="left"):
    s.visual.offer({slot: img}, t, ("山谷", 1, 30.0, 100.0, 1200, 48))
    return s.visual.pick(t, 1, [slot])


@pytest.mark.asyncio
async def test_light_change_and_cross_day_recall(tmp_path):
    s = observer(tmp_path)
    a = await s._handle_view(choose(s, 100, landscape()), 100, True)
    assert a["starred"] and "左侧车窗" in s._on_proactive_speak.await_args.args[2]
    s.analyze_with_scout.return_value = result("金色雪峰出现在云层上方")
    b = await s._handle_view(choose(s, 250, landscape(True)), 250, True)
    assert "云层遮住" in b["previous"] and "稍早" in s._on_proactive_speak.await_args.args[2]
    assert s._on_proactive_speak.await_count == 2
    assert len(s.timeline_service.list_events()) == 2
    assert all(old.image is None for old, _, _ in s.visual.saved)
    assert choose(s, 300, landscape(True)) is None
    db = tmp_path / "trip.db"
    recall = MemoryRecallEngine(db, "one")
    assert "金色雪峰" in recall.build_deterministic_day_summary(1)["summary_text"]
    assert "金色雪峰" in recall.recall_for_turn("昨天左侧有什么风景", 2, 100, "镇上")["memory_prompt"]
    ensure_trip(db, "two")
    assert "金色雪峰" not in MemoryRecallEngine(db, "two").recall_for_turn("昨天风景", 2, 100, "镇上")["memory_prompt"]
    data, _ = TripManager(db, tmp_path).build_journal_zip_bundle("one")
    with ZipFile(io.BytesIO(data)) as z:
        assert all(
            "photos/" + Path(ev["photo_path"]).name in z.namelist() for ev in s.timeline_service.list_events()
        )
    s.reset_session_state()
    assert not s.visual.saved and not s.visual.pending


@pytest.mark.asyncio
async def test_deferred_best_view_keeps_capture_location_and_no_speech(tmp_path):
    s = observer(tmp_path)
    s.blackboard.lat = 30.0
    s._on_silent_save = AsyncMock()
    s._is_busy_fn = lambda: True
    for slot in ("front", "left", "right"):
        s.camera_rig.inject_external_frame(
            slot, landscape() if slot == "right" else Image.new("RGB", (640, 360))
        )
    # Keep front live for the micro scan.
    s.camera_rig.inject_external_frame("front", landscape(True))
    telemetry = dict(speed_kmh=56, heading_deg=0)
    await s.on_telemetry_tick(telemetry, now_mono=100)
    s.analyze_with_scout.assert_not_awaited()
    assert len(s.visual.pending) == 2
    s._is_busy_fn = lambda: False
    s.blackboard.silence_min = 0
    s.blackboard.lat = 31.0
    s.blackboard.current_section = "另一段"
    s.camera_rig.inject_external_frame("right", Image.new("RGB", (640, 360)))
    s.visual.pending.pop("front")
    ev = await s.on_telemetry_tick(telemetry, now_mono=102)
    s._on_silent_save.assert_awaited_once()
    assert ev["event"] == "visual_saved" and ev["camera_slot"] == "right"
    assert s.analyze_with_scout.await_args.args[1] == SCENERY_PROMPT
    assert s.timeline_service.list_events()[0]["lat"] == 30.0
    s._on_proactive_speak.assert_not_awaited()


@pytest.mark.asyncio
async def test_side_view_cannot_warn_and_no_photo_zone_drops_pending(tmp_path):
    s = observer(tmp_path)
    s.analyze_with_scout.return_value = result("路上有动物", "livestock_or_obstacle")
    ev = await s._handle_view(choose(s, 100, landscape()), 100, True)
    assert ev["event"] == "view_skipped" and not s.timeline_service.list_events()
    choose(s, 140, landscape(True))
    s.blackboard.no_photo_zone = True
    await s.on_telemetry_tick(dict(speed_kmh=60), now_mono=141)
    assert not s.visual.pending
    s._on_proactive_speak.assert_not_awaited()


def test_bound_and_expiry():
    memory = VisualMemory()
    for t in range(5):
        memory.offer({k: landscape() for k in ("front", "left", "right", "inside")}, t, ("模拟", 1, 1, 2, 3, 4))
    assert len(memory.pending) == 3
    assert not memory.pick(60, 1, ["front", "left", "right"])


@pytest.mark.asyncio
async def test_no_external_request_for_deferred_frame(tmp_path):
    s = observer(tmp_path)
    s.llm_router.resolve_scout_endpoint.return_value = Mock(is_local=False, model="cloud")
    s._resolve_local_model = AsyncMock(return_value="qwen3.5:9b")
    assert (
        await ManeuverAndVisionScout.analyze_with_scout(s, "data:image/jpeg;base64,AA==", SCENERY_PROMPT)
    )["_error"] == "local_scenery_only"


@pytest.mark.asyncio
async def test_reset_while_analyzing_cannot_leak_into_another_trip(tmp_path):
    s = observer(tmp_path)

    async def change_trip(*_args):
        s.reset_session_state()
        s.blackboard.trip_id = "two"
        return result("雪峰")

    s.analyze_with_scout.side_effect = change_trip
    await s._handle_view(choose(s, 100, landscape()), 100, True)
    assert not s.timeline_service.list_events()
    s._on_proactive_speak.assert_not_awaited()


def test_camera_ignores_stale_and_non_live_sources(tmp_path):
    s = observer(tmp_path)
    rig = s.camera_rig
    rig.inject_external_frame("front", landscape())
    rig.inject_external_frame("right", landscape(), mark_live=False)
    rig.inject_external_frame("left", landscape())
    rig._published_at["left"] -= 10
    assert list(rig.recent_scout_frames()) == ["front"]
