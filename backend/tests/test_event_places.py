from unittest.mock import AsyncMock

import pytest

from app.memory import TimelineService, ensure_trip, connect_memory_db
from app.roadbook.event_places import EventPlaces, Place, parse_place
from app.roadbook.repository import RoadbookRepository
from app.roadbook.trip_manager import wgs84_to_gcj02


@pytest.fixture
def places(tmp_path):
    db = tmp_path / "test.db"
    ensure_trip(db, "trip")
    return TimelineService(db, "trip"), EventPlaces(RoadbookRepository(db, "test"))


async def test_local_poi_then_reconnect_and_reuse(places):
    timeline, worker = places
    with connect_memory_db(timeline.db_path) as conn:
        conn.execute("""INSERT INTO trip_corridor_pois(trip_id,service_type,name,lat,lng)
                        VALUES ('trip','gas','云杉加油站',30.05,101.9605)""")
    timeline.record_event(1, "departure", "出发", lat=30.05, lng=101.96)
    worker.roadbook._amap_get = AsyncMock(return_value={"status": "1", "regeocode": {
        "formatted_address": "康定市测试路", "pois": [
            {"name": "远处酒店", "distance": "90"}, {"name": "云杉停车场", "distance": "18"}]}})
    result = await worker.resolve("trip", False)
    assert result[0]["location_name"] == "云杉加油站附近"
    worker.roadbook._amap_get.assert_not_awaited()
    result = await worker.resolve("trip", True)
    assert result[0]["location_name"] == "云杉停车场附近"
    y, x = wgs84_to_gcj02(30.05, 101.96)
    assert worker.roadbook._amap_get.await_args.args[2]["location"] == f"{x:.6f},{y:.6f}"
    timeline.record_event(1, "drive_brake", "急减速", lat=30.0501, lng=101.96)
    timeline.record_event(1, "drive_fast", "提速", lat=30.05025, lng=101.96)
    await worker.resolve("trip", False)
    far, near, original = timeline.list_events(1)
    assert near["location_source"] == "cache" and near["location_address"] == "康定市测试路"
    assert far["location_source"] == "offline"
    assert original["lat"] == 30.05
    worker.roadbook._amap_get.assert_awaited_once()


async def test_timeout_retry_restart_and_isolation(places):
    timeline, worker = places
    other = TimelineService(timeline.db_path, "another")
    other.record_event(1, "drive_flow", "恢复行驶", lat=30, lng=100)
    timeline.record_event(1, "parking_start", "停车", location_name="山路", lat=30, lng=100)
    timeline.record_event(1, "route_change", "改道")
    worker.lookup = AsyncMock(side_effect=TimeoutError)
    await worker.resolve("trip", True)
    empty, stop = timeline.list_events(1)
    assert empty["location_source"] == "invalid"
    assert stop["location_source"] == "offline" and stop["location_retry_at"] > 0
    worker = EventPlaces(worker.roadbook)
    worker.lookup = AsyncMock(return_value=Place("测试路", "测试路", "amap"))
    await worker.resolve("trip", True)
    worker.lookup.assert_not_awaited()
    with connect_memory_db(timeline.db_path) as conn:
        conn.execute("UPDATE timeline_events SET location_retry_at=0")
    await worker.resolve("trip", True)
    assert timeline.list_events(1)[1]["title"] == "停车 · 测试路"
    assert other.list_events(1)[0]["location_source"] == ""
    assert (await worker.resolve("another", False))[0]["location_source"] == "offline"


def test_address_only_and_empty_results():
    assert parse_place({"status": "0"}) is None
    assert parse_place({"status": "1", "regeocode": {"formatted_address": []}}) is None
    address = parse_place({"status": 1, "regeocode": {"formatted_address": "川藏公路",
                           "pois": [{"name": "远处饭店", "distance": 130}, {"name": "未标距离"}]}})
    assert address.name == "川藏公路"
