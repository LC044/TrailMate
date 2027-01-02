"""Cruise memory from confirmed visits, with a real isolated SQLite database."""

import time
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.dispatch import direct_reply
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.parking import ParkingStateManager, Visit
from app.config import Settings
from app.memory import TimelineService, connect_memory_db, ensure_trip
from app.roadbook.daily_memory import DailyMemory


@pytest.fixture
def host(tmp_path):
    db = tmp_path / "daily.db"
    ensure_trip(db, "daily")
    bb = WorldStateBlackboard(
        trip_id="daily",
        trip_day=1,
        is_cruise_mode=True,
        gps_source="mock_g318",
        gps_fix_fresh=True,
        lat=34.22,
        lng=108.92,
        speed_kmh=0,
        current_section="北门",
    )
    cfg = Settings(db_path=db, daily_memory_enabled=True)
    tl = TimelineService(db, bb.trip_id)
    gate = AttentionGatekeeper(
        cfg, bb, Mock(db_path=db), Mock(), AsyncMock(), timeline_service=tl
    )
    gate.companion = TripCompanion(db, bb.trip_id)
    pm = ParkingStateManager(cfg, gate.companion, tl, gate)
    pm.tick(bb, bb.gps_source)
    return SimpleNamespace(blackboard=bb, parking=pm)


def stop(pm, days, offset=0, source="mock_g318", hour=8, activity=""):
    day = date.today() - timedelta(days=days)
    at = f"{day} {hour:02d}:30:00"
    return pm.timeline.record_event(
        1,
        "parking_start",
        "停车",
        location_name="公园北门",
        lat=34.22 + offset,
        lng=108.92,
        visit=(source, at, activity),
    )["id"]


async def test_patterns_and_queries(host):
    pm = host.parking
    for day in (0, 1, 2):
        stop(pm, day, day * 0.0001, activity="用餐")
        at = f"{date.today() - timedelta(days=day)} 08:00:00"
        with connect_memory_db(pm.timeline.db_path) as conn:
            conn.execute(
                """INSERT INTO drive_legs(trip_id,trip_day,source,started_at,ended_at,start_place,end_place,distance_km,finished)
            VALUES('daily',1,'mock_g318',?,datetime(?,'+20 minutes'),'南门','北门',12,1)""",
                (at, at),
            )
    stop(pm, 1)
    stop(pm, 1, 0.01)
    stop(pm, 1, source="phone_push")
    stop(pm, 91)
    memory = pm.read_memory(pm.memory_key())
    frequent = memory.overview()["frequent"]
    assert len(frequent) == 1
    assert (
        frequent[0]["visits"] == 3
        and frequent[0]["activity"] == "用餐"
        and frequent[0]["period"] == "上午"
    )
    assert memory.departure == "上午"
    assert "上午" in await direct_reply(host, "我平时几点出发")
    assert "3段行驶" in await direct_reply(host, "近七天开了几趟")
    assert "公园北门" in await direct_reply(host, "我常去哪")
    assert "停过3次" in await direct_reply(host, "这里来过几次")
    assert "用餐" in await direct_reply(host, "我常在这里做什么")
    assert "上午" in await direct_reply(host, "什么时候常来这里")
    host.blackboard.gps_fix_fresh = False
    assert "定位" in await direct_reply(host, "这里来过几次")
    host.blackboard.gps_source = "phone_push"
    assert "还没有" in await direct_reply(host, "常去哪些地方")
    pm.cfg.daily_memory_enabled = False
    assert "关闭" in await direct_reply(host, "我常去哪")
    with connect_memory_db(pm.timeline.db_path) as conn:
        conn.execute("DELETE FROM timeline_events WHERE trip_id='daily'")
        assert not conn.execute("SELECT * FROM daily_visits").fetchall()


def test_repeat_welcome_and_opt_out(host):
    pm = host.parking
    stop(pm, 1)
    pm.simulate_stop(host.blackboard, 1200)
    pm.daily_key = pm.memory_key()
    pm.daily = pm.read_memory(pm.daily_key)
    assert pm.hud()["daily"]["visits"] == 2
    pm._resume(pm.state.visit)
    host.blackboard.speed_kmh = 20
    assert pm.candidate() is None
    pm.tick(host.blackboard, "mock_g318", now=pm.now + 13, mono=pm.mono + 13)
    assert "昨天" in pm.candidate().prompt
    host.blackboard.temporary_stop = {"name": "北门"}
    assert not pm.candidate()
    host.blackboard.temporary_stop = None
    pm.candidate().on_heard()
    assert pm.state.revisit_day and not pm.candidate()


def test_traffic_uncertain_and_late_correction(host):
    pm = host.parking
    for reason, uncertain in [("traffic", False), ("other", True), ("other", False)]:
        v = Visit(
            time.time() - 1200,
            1,
            [34.22, 108.92, 0],
            "北门",
            reason,
            uncertain=uncertain,
        )
        pm.state.visit = v
        pm._stationary(v, 0)
    assert len(pm.read_memory(pm.memory_key()).places[0].times) == 1
    pm.listen("堵车", host.blackboard)
    assert not pm.read_memory(pm.memory_key()).places
    assert not DailyMemory.read(
        pm.timeline.db_path, "another", True, str(date.today())
    ).places


def test_departure_and_multiple_drives(host):
    pm = host.parking
    pm.daily_key = pm.memory_key()
    pm.daily = pm.read_memory(pm.daily_key)
    pm.daily.departure = "上午"
    pm.now = time.mktime((*date.today().timetuple()[:3], 8, 30, 0, 0, 0, -1))
    assert "上午" in pm.departure_line()
    pm.daily.week[-1].update(drives=2, km=12.5)
    visit = Visit(pm.now, 1, [34.22, 108.92, 0], "北门", "other")
    assert "12.5公里" in pm.daily.welcome(visit)
    pm.cfg.daily_memory_enabled = False
    assert not pm.departure_line()
    pm.simulate_stop(host.blackboard, 1200)
    with connect_memory_db(pm.timeline.db_path) as conn:
        assert not conn.execute("SELECT * FROM daily_visits").fetchall()
