"""Parking regressions. No wall-time sleeps, real SQLite and deterministic telemetry."""

from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.parking import ParkingStateManager, infer_place
from app.config import settings
from app.memory import TimelineService, ensure_trip
from app.roadbook.trip_manager import BlackboxArchiver
from app.sensors.gps_service import GPSService


@pytest.fixture
def drive(tmp_path):
    db = tmp_path / "stops.db"
    ensure_trip(db, "trip")
    bb = WorldStateBlackboard(
        trip_id="trip",
        trip_day=1,
        current_section="环岛路",
        speed_kmh=40,
        cognitive_load="low",
        local_time_str="12:00",
        altitude_m=120,
    )
    bb.daylight_window = {"solar": {"now_hhmm": "12:00"}}
    timeline = TimelineService(db, "trip")
    gate = AttentionGatekeeper(
        settings, bb, Mock(db_path=db), Mock(), AsyncMock(return_value=None), timeline_service=timeline
    )
    buddy = TripCompanion(db, "trip")
    gate.companion = buddy
    pm = ParkingStateManager(settings, buddy, timeline, gate)
    gate.mark_user_active(100)
    return bb, gate, pm


def step(bb, pm, start, end, speed=0, source="mock_g318", fresh=True):
    bb.speed_kmh = speed
    for t in range(start, end + 1):
        pm.tick(bb, source, fresh, now=1700000000 + t, mono=t)


@pytest.mark.parametrize("src", ["mock_g318", "phone_push", "usb_serial"])
def test_red_light_resume_and_gps_dropout(drive, src):
    bb, gate, pm = drive
    step(bb, pm, 100, 160, 45, src)
    assert pm.state.drive == 60
    step(bb, pm, 161, 205, 0, src)
    assert pm.phase == "brief" and pm.state.drive == 60
    assert not gate.can_emit_proactive("P2", 205)
    step(bb, pm, 206, 218, 30, src)
    assert pm.phase == "driving" and not pm.timeline.list_events(1)
    assert pm.state.drive == 73
    step(bb, pm, 219, 240, 30, src, False)
    assert pm.phase == "unknown" and pm.state.drive == 73
    assert pm.photo_interval(20, False) == 0


def test_jam_and_drift(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 140, 9)
    step(bb, pm, 141, 400)
    assert pm.state.visit.reason == "traffic"
    assert not pm.state.visit.logged
    step(bb, pm, 401, 402, 12)
    step(bb, pm, 403, 412)
    assert pm.state.visit and not pm.timeline.list_events(1)
    step(bb, pm, 413, 430, 30)
    assert not pm.state.visit and not pm.timeline.list_events(1)
    assert pm.state.drive > 0 and pm.stats(1)["rests"] == 0
    step(bb, pm, 431, 440)
    bb.lat += 0.01
    step(bb, pm, 441, 449)
    assert not pm.state.visit


async def test_extended_visit_no_break_without_confirmation(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 159, 55)
    step(bb, pm, 160, 180)
    pm.simulate_stop(bb, 3600)
    assert pm.phase == "long" and pm.state.drive == 59
    assert pm.photo_interval(20, False) == 0
    assert pm.stats(1)["visits"] == 1 and not pm.stats(1)["rests"]
    step(bb, pm, 181, 190, 32)
    assert pm.hud()["pose"] == "welcome"
    step(bb, pm, 191, 212, 32)
    assert len(pm.timeline.list_events(1)) == 2
    assert gate.last_topic_mono >= 180
    result = await gate.evaluate_once(212)
    assert result.trigger_type == "parking_welcome"
    assert not pm.candidate() and not gate.awaiting_user_reply_since
    assert not await gate.evaluate_once(250)


async def test_nap_timer_reboot_and_ack(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 140, 42)
    assert "停稳" in pm.listen("我睡二十分钟", bb)
    step(bb, pm, 141, 160)
    assert "20分钟" in pm.listen("我睡二十分钟", bb)
    assert pm.sleeping and pm.photo_interval(20, False) == 0
    assert not gate.can_emit_proactive("P1", 165)
    assert gate.can_emit_proactive("P0", 165)
    pm.simulate_stop(bb, 1190)
    restored = ParkingStateManager(settings, pm.notes, pm.timeline, gate, now=pm.now)
    step(bb, restored, 161, 172)
    assert restored.state.drive == 0 and restored.stats(1)["rests"] == 1
    assert restored.hud()["alarm_left"] == 0 and not restored.sleeping
    gate.on_dispatch.return_value = False
    assert (await gate.evaluate_once(172)).trigger_type == "parking_alarm"
    assert restored.candidate()
    gate.on_dispatch.return_value = None
    await gate.evaluate_once(180)
    assert not restored.candidate()
    assert "欢迎回来" in restored.listen("我回来了", bb)
    step(bb, restored, 181, 221, 40)
    assert not restored.candidate()


def test_location_and_photo_privacy(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 120)
    bb.no_photo_zone = True
    assert "暂停拍摄" in pm.listen("拍日落延时", bb)
    assert pm.photo_interval(20, True) == 0
    bb.no_photo_zone = False
    pm.listen("我去拍个照", bb)
    assert pm.photo_interval(20, False) == 20
    pm.photo(dict(id=1, score=5))
    assert pm.photo_interval(20, False) == 180
    pm.photo(dict(id=2, score=2))
    assert pm.hud()["spot"]["highlight"] == 1
    assert "环岛路" in pm.listen("车停在哪里", bb)
    pm.listen("开启驻车摄影", bb)
    assert pm.photo_interval(20, False) == 20
    pm.listen("关闭驻车摄影", bb)
    assert pm.photo_interval(20, False) == 0 and not pm.sleeping
    assert pm.listen("提醒我一会儿休息", bb) is None
    assert infer_place({"name": "海湾加油站", "direct_dist_km": 0.1}) == "fuel"
    assert infer_place({"name": "观景台", "direct_dist_km": 1}) == "other"


def test_overnight_unknown_gap_no_unearned_rest(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 160, 45)
    step(bb, pm, 161, 185)
    pm.listen("今天就住这了", bb)
    gate._departure_logged.add(("trip", 1))
    gate._departed_days.add(("trip", 1))
    pm.save(True)
    resume = ParkingStateManager(settings, pm.notes, pm.timeline, gate)
    bb.trip_day = 2
    resume.tick(bb, "mock_g318", now=pm.now + 86400, mono=90001)
    assert resume.phase == "overnight"
    assert resume.state.visit.uncertain and resume.state.drive == 60
    assert not resume.stats(2)["rests"]
    assert resume.photo_interval(20, False) == 0
    assert resume.hud()["spot"]["day"] == 1
    other = TripCompanion(pm.notes.db, "other")
    assert not other.get(0, "parking", "state")


async def test_parked_image_dedup(tmp_path, drive):
    bb, _, pm = drive
    arch = BlackboxArchiver(pm.notes.db, tmp_path)
    camera = Mock()
    camera.grab_raw_frame = AsyncMock(return_value=(Image.new("RGB", (320, 180), "orange"), False))

    async def capture(t):
        return await arch.maybe_capture_timelapse(
            "trip",
            1,
            camera,
            dict(lat=bb.lat, lng=bb.lng, speed_kmh=0),
            "沿途",
            parking_key="spot",
            min_free_gb=0,
            now_mono=t,
        )

    assert await capture(100)
    assert not await capture(121)
    camera.grab_raw_frame.return_value = (Image.new("RGB", (320, 180), "green"), False)
    assert await capture(142)


def test_mock_stop_does_not_advance_route():
    gps = GPSService(run_mode="mock_g318")
    gps.step_simulation_once()
    before = (gps.state.lat, gps.state.lng)
    gps.mock_parked = True
    assert not gps.step_simulation_once(100).speed_kmh
    assert before == (gps.state.lat, gps.state.lng)
    gps.mock_parked = False
    assert gps.step_simulation_once().speed_kmh > 0


def test_explicit_intent_and_do_not_hijack_other_requests(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 121)
    assert pm.listen("我去加油花了300元，记账", bb) is None
    assert pm.listen("不要开启驻车摄影", bb) is None
    assert not pm.state.visit.sunset
    assert "记账" in pm.listen("我去加油", bb)
    assert pm.state.visit.reason == "fuel"
    assert "油费" in pm.listen("我回来了", bb)
    assert "20分钟" in pm.listen("我睡二十分钟后提醒我", bb)
    assert pm.sleeping
    assert "关了" in pm.listen("取消休息", bb)
    assert not pm.sleeping and not pm.state.visit.alarm


def test_quiet_reboot_and_resumed_hint(drive):
    bb, gate, pm = drive
    step(bb, pm, 100, 121)
    gate.set_quiet_mode(30, 121)
    restored = ParkingStateManager(settings, pm.notes, pm.timeline, gate, now=pm.now + 20)
    assert gate.quiet_remaining_min > 0
    gate.set_quiet_mode(0)
    step(bb, restored, 122, 123)
    restored.listen("我去吃饭", bb)
    restored.simulate_stop(bb, 1800)
    restored.photo({"id": 1, "score": 12})
    step(bb, restored, 124, 150, 40)
    assert "味道" in restored.candidate().prompt

async def test_parking_resolves_original_fix_and_survives_restart(drive):
    from app.roadbook.repository import RoadbookRepository
    from app.roadbook.event_places import EventPlaces, Place

    bb, gate, pm = drive
    bb.lat, bb.lng = 30.05, 101.96
    step(bb, pm, 100, 285)
    db = pm.timeline.db_path
    worker = EventPlaces(RoadbookRepository(db, "test"))
    worker.lookup = AsyncMock(return_value=Place("云杉停车场附近", "康定市测试路", "amap"))
    pm.update_places(await worker.resolve("trip", False))
    worker.lookup.assert_not_awaited()
    bb.lng += .01
    pm.update_places(await worker.resolve("trip", True))
    worker.lookup.assert_awaited_once_with(30.05, 101.96)
    assert pm.state.visit.place == "云杉停车场附近"
    assert "康定市测试路" in pm.listen("我的车停在哪", bb)
    step(bb, pm, 286, 300, 40)
    pm.update_places(await worker.resolve("trip", False))
    events = pm.timeline.list_events(1)
    assert {ev["event_type"] for ev in events} == {"parking_start", "parking_resume"}
    assert all("云杉停车场附近" in ev["title"] and ev["lng"] == 101.96 for ev in events)
    resumed = ParkingStateManager(settings, TripCompanion(db, "trip"), pm.timeline, gate)
    assert resumed.hud()["spot"]["address"] == "康定市测试路"
    assert "云杉停车场附近" in resumed.listen("帮我找车", bb)
