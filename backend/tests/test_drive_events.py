from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.blackboard import WorldStateBlackboard
from app.brain.drive_events import DriveEvents, archive, day_summary
from app.brain.drive_preview import motion
from app.brain.gatekeeper import AttentionGatekeeper
from app.config import settings
from app.memory import ensure_trip
from app.sensors.gps_service import GPSService
from PIL import Image


def test_missing_speed_does_not_fake_braking():
    gps = GPSService(mode="real")
    gps.ingest_phone_gps(31, 120, speed_kmh=85, now_mono=100)
    d = DriveEvents()
    d.sample("a", *gps.motion_fix)
    gps.ingest_phone_gps(31, 120, now_mono=101)
    assert gps.motion_fix[1] is None
    assert not d.sample("a", *gps.motion_fix)
    assert not d.sample("a", 102, 20, 0)


def test_motion_reset_repeated_snapshots_and_gaps():
    d = DriveEvents()
    for t in range(3):
        items = d.sample(1, t, 30 + t * 12, 354 + t * 2)
    assert [e.kind for e in items] == ["accel"]
    assert d.hud(2)["pitch"] > 0
    assert not d.sample(1, 2, 0, 0)
    assert d.sample(1, 3, 22, 2)[0].kind == "brake"
    assert d.hud(3)["pitch"] < 0 and d.hud(5) is None
    assert not d.sample(2, 4, 85, 90)
    assert not d.sample(2, 12, 12, 245)


def test_signed_turns_and_bends():
    d = DriveEvents()
    assert not d.sample(1, 1, 40, 350)
    assert not d.sample(1, 2, 40, 5)
    item = d.sample(1, 3, 40, 40)[0]
    assert item.kind == "right" and item.roll > 0
    d.sample(2, 4, 40, 30)
    assert d.sample(2, 5, 40, 340)[0].kind == "left"
    seen = [
        e.kind
        for i in range(30)
        for e in d.sample(3, 10 + i, 40, 45 * (i % 2) if i < 7 else 0)
    ]
    assert seen.count("bends") == seen.count("straight") == 1
    seen = [e.kind for i in range(6) for e in d.sample(4, 50 + i, 35, 35 * i)]
    assert "reverse" in seen


def test_sustained_change_not_inferred_from_different_sources():
    d = DriveEvents()

    def rows(trip, ts, v, **kw):
        return [e.kind for i in ts for e in d.sample(trip, i, v, 0, **kw)]

    assert rows(1, range(61), 100) == ["cruise"]
    assert rows(2, range(70), 120) == ["fast"]
    assert rows(3, range(40), 8) == ["traffic"]
    assert rows(3, range(40, 72), 40) == ["flow"]
    for i in range(120):
        assert not d.sample(
            4, i, 40, 0, 10 if i < 60 else 400, "terrain" if i < 60 else "sensor"
        )
    for scale, kind in [(1, "climb"), (-1, "descent")]:
        assert [
            e.kind
            for t in range(90)
            for e in d.sample(kind, t, 40, 0, 800 + t * scale, "sensor")
        ] == [kind]


def test_snapshot_specific_to_event_and_day(tmp_path):
    db = tmp_path / "test.db"
    ensure_trip(db, "a")
    d = DriveEvents()
    d.sample(1, 0, 85, 0)
    events = d.sample(1, 1, 25, 0)
    image = Image.new("RGB", (120, 80), "black")
    for day, frame in enumerate((None, image), 1):
        saved = archive(
            db, "a", day, events, {}, "2026-01-01 08:00:00", tmp_path, frame
        )
        assert len(saved) == 1 and saved[0]["event_type"] == "drive_brake"
        assert Path(saved[0]["photo_path"]).is_file() == bool(frame)
        assert day_summary(db, "a", day)["counts"] == {"drive_brake": 1}
    assert not day_summary(db, "b", 1)["counts"]


async def test_brake_care_only_after_recovery(tmp_path):
    db = tmp_path / "trip.db"
    ensure_trip(db, "a")
    bb = WorldStateBlackboard(trip_id="a", trip_day=1)
    gate = AttentionGatekeeper(
        settings,
        bb,
        SimpleNamespace(db_path=db, get_route_context=lambda *a, **k: {}),
        None,
        AsyncMock(return_value=None),
    )
    gate.mark_user_active(1000)
    motion(bb, 99, 90)
    motion(bb, 100, 35)
    gate.observe_drive("brake", 1100)
    assert await gate.evaluate_once(1100) is None
    for t in range(101, 170):
        motion(bb, t, 35)
    item = await gate.evaluate_once(1169)
    assert item.trigger_type == "drive_note"
    assert gate.drive_note is None
    gate.observe_drive("flow", 1200)
    assert gate.drive_note is None
    gate.observe_drive("brake", 2300)
    gate.voice_onset()
    assert gate.drive_note is None


def test_recent_stop_go_does_not_restart_after_flow():
    d = DriveEvents()
    events = [
        event.kind
        for t in range(100)
        for event in d.sample(1, t, 15 if t < 10 else 40, 0, stop_go=True)
    ]
    assert events == ["traffic", "flow"]


def test_continuous_arc_has_one_turn():
    d = DriveEvents()
    events = [
        event.kind for t in range(90) for event in d.sample(1, t, 45, (4 * t) % 360)
    ]
    assert events == ["right", "bends"]
