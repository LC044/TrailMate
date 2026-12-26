import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.drive_preview import motion, preview
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.playback import Playback
from app.config import settings
from app.memory import ensure_trip


@pytest.fixture
def cabin(tmp_path):
    path = tmp_path / "drive.db"
    ensure_trip(path, "preview")
    bb = WorldStateBlackboard(trip_id="preview", trip_day=1)
    repo = SimpleNamespace(db_path=path, get_route_context=lambda *a, **k: {})
    g = AttentionGatekeeper(settings, bb, repo, None, AsyncMock(return_value=None))
    g.companion = TripCompanion(path, "preview")
    g.mark_user_active(1000)
    return g, bb


def test_preview():
    steps = preview(settings)
    assert [r["stage"] for r in steps if r["allowed"]] == ["稳定巡航"]
    assert len(steps) == 7


async def test_brake_drops_pending_and_waits(cabin):
    g, bb = cabin
    for t in range(80):
        motion(bb, t, 55)
    assert g.queue_scene("scout_periodic_discovery", "湖泊", 1079)
    motion(bb, 80, 25)
    assert await g.evaluate_once(1080) is None
    assert not g.initiative.visual
    assert g.can_emit_proactive("P0", 1080)
    for t in range(81, 142):
        motion(bb, t, 35)
        assert not g.can_emit_proactive("P2", 1000 + t)
    assert g.can_emit_proactive("P1", 1141)
    motion(bb, 142, 35)
    assert g.can_emit_proactive("P2", 1142)


def test_pre_playback_check(cabin):
    from app import main

    g, bb = cabin
    motion(bb, 0, 40)
    host = SimpleNamespace(
        blackboard=bb,
        gatekeeper=g,
        _playback=Playback("cruise_aside", "P2", time.monotonic() + 100),
    )
    host._playback.kind = "travel_wish"
    check = type(main.orchestrator)._playback_allowed
    assert not check(host)
    bb.live_views = ("front",)
    assert check(host)
    bb.driving.hold(time.monotonic(), 60, "急减速")
    assert not check(host)
    host._playback.priority = "P0"
    assert check(host)


def test_verified_camera_only(cabin):
    g, bb = cabin
    motion(bb, 0, 45)
    assert g.companion.offer(bb, 1200) is None
    bb.live_views = ("front",)
    assert g.companion.offer(bb, 1200).trigger_type == "travel_wish"
    bb.no_photo_zone = True
    assert g.companion.offer(bb, 1200) is None


def test_music_and_short_reply(cabin):
    g, _bb = cabin
    g.mark_user_active(1050, "我想听会儿歌")
    assert not g.can_emit_proactive("P2", 1300)
    assert g.can_emit_proactive("P1", 1300)
    g.mark_user_active(1300, "继续聊")
    assert g.can_emit_proactive("P2", 1340)
    g.initiative.response = ("上一句", 1400)
    g.mark_user_active(1402, "嗯。")
    assert not g.can_emit_proactive("P2", 1699)
    assert g.can_emit_proactive("P2", 1703)


async def test_cruise_needs_new_evidence(cabin):
    g, bb = cabin
    for t in range(0, 3601, 2):
        motion(bb, t, 95, continuous_driving_min=t / 60)
        if t % 30 == 0:
            await g.evaluate_once(1000 + t)
    lines = [
        c.args[2] for c in g.on_dispatch.await_args_list if c.args[0] == "cruise_aside"
    ]
    assert len(lines) == 2 and "一个小时" in lines[-1]


async def test_departure_without_picture(cabin):
    g, bb = cabin
    motion(bb, 50, 45)
    item = await g.evaluate_once(1050)
    assert item.trigger_type == "morning_departure_brief"
    assert not item.auto_photo and "雪山" not in item.prompt and "【" not in item.prompt


def test_long_slow_traffic_no_gaps(cabin):
    g, bb = cabin
    for t in range(0, 3601, 2):
        motion(bb, t, 15 if t % 80 < 40 else 30)
        if t >= 160:
            assert not g.can_emit_proactive("P2", 1000 + t)
    for t in range(3602, 3821, 2):
        motion(bb, t, 45)
    assert g.can_emit_proactive("P2", 4820)
