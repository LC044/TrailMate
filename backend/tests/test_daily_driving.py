"""Daily driving, map-independent protection and temporary stops on isolated SQLite trips."""

import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain import AttentionGatekeeper
from app.brain.dispatch import direct_reply
from app.config import Settings
from app.memory import (
    MemoryRecallEngine,
    TimelineService,
    connect_memory_db,
    get_or_set_trip_day,
)
from app.roadbook import RoadbookRepository, TripManager
from app.roadbook.daily_drives import DailyDrives, list_legs
from app.roadbook.event_places import Place
from app.roadbook.surroundings import Surroundings
from app.roadbook.temporary_stop import TemporaryStop
from app.sensors.gps_service import GPSService


@pytest.fixture
def daily(tmp_path):
    tm = TripManager(tmp_path / "daily.db", tmp_path / "trips")
    tid = tm.get_active_trip_id()
    repo = RoadbookRepository(tm.db_path, active_trip_id=tid)
    repo.sync_trip_mode(tid, "cruise", "")
    return tm, repo, tid


async def test_daily_default_existing_plan_and_unbounded_calendar(daily):
    tm, _repo, tid = daily
    assert tm.get_trip_profile(tid)["is_cruise_mode"]
    assert (await tm.create_new_trip())["is_cruise_mode"]
    plan = await tm.create_new_trip(template_id="preset_g318")
    assert tm.get_active_trip_id() == plan["trip_id"]
    assert tm.build_dashboard_analytics(plan["trip_id"])["route_nodes"]
    assert not tm.build_dashboard_analytics(tid)["route_nodes"]
    date = datetime.date.today() + datetime.timedelta(days=400)
    assert tm.check_calendar_rollover_needed(tid, str(date)) == 401
    assert get_or_set_trip_day(tm.db_path, tid, 401) == 401
    assert tm.update_trip_profile(tid, {"trip_title": "每天"})["current_day"] == 401
    assert GPSService(run_mode="mock_g318").set_trip_day(401) == 401


@pytest.mark.parametrize("mode", ["cruise", "custom", "preset_g318"])
def test_no_photo_does_not_depend_on_route_or_nearest(daily, mode):
    tm, repo, tid = daily
    with connect_memory_db(tm.db_path) as conn:
        conn.execute(
            """INSERT INTO custom_milestones(trip_id,route_order,name,lat,lng)
                        VALUES(?,1,'普通节点',30.0886,97.1082)""",
            (tid,),
        )
    repo.sync_trip_mode(tid, mode, "终点")
    ctx = repo.get_route_context(30.0886, 97.1082, now_hhmm="22:00")
    assert ctx["no_photo_zone"] and ctx["daylight_window"]["solar"]["is_night_driving"]
    if mode == "cruise":
        assert not ctx["ahead"] and not ctx["daylight_window"]["should_voice_warn"]
        assert not repo.get_route_context(34.26, 108.95)["no_photo_zone"]


async def test_surroundings_move_stale_reconnect_and_local_weather(daily, monkeypatch):
    _tm, repo, tid = daily
    scope, point = (tid, "mock_g318"), (34.26, 108.95)
    service = Surroundings(repo)
    repo.amap_key = "test"
    service.places.lookup = AsyncMock(
        return_value=Place("公园附近", "西安市测试路", "amap")
    )
    repo.weather.current = AsyncMock(
        return_value={
            "provider": "amap",
            "city": "西安",
            "weather": "大雨",
            "temperature": 18,
        }
    )
    search = AsyncMock(return_value=[{"name": "补给站", "lat": 34.261, "lng": 108.95}])
    monkeypatch.setattr("app.roadbook.surroundings.around", search)
    await service.refresh(scope, point, 50, False)
    repo.weather.current.assert_not_awaited()
    search.assert_not_awaited()
    await service.refresh(scope, point, 50, True)
    ctx = repo.get_route_context(*point)
    service.apply(scope, point, ctx, 50)
    assert ctx["current_section"] == "公园附近" and "大雨" in ctx["local_weather"]
    assert ctx["nearest_gas"]["nearby"] and not ctx["ahead"]
    await service.refresh(scope, point, 50, False)
    service.places.lookup.assert_awaited_once()
    for other, location in [(("another", scope[1]), point), (scope, (39.0, 116.0))]:
        blank = {}
        service.apply(other, location, blank, 50)
        assert not blank


async def test_temporary_stop_keeps_plan_and_requires_confirmed_arrival(daily):
    tm, repo, tid = daily
    plan = await tm.apply_dynamic_itinerary(tid, [{"name": "北京"}, {"name": "成都"}])
    repo.sync_trip_mode(tid, "custom", "成都")
    origin = plan["custom_milestones"][0]
    point = (origin["lat"], origin["lng"])
    assert any(r["name"] == origin["name"] for r in repo.search_ahead_places(*point))
    assert all(
        r["name"] != origin["name"]
        for r in repo.search_ahead_places(*point, nearby_only=True)
    )
    stop = TemporaryStop(repo, tid)
    target = await stop.resolve("成都", (34.0, 108.0), False)
    stop.set(target)
    assert TemporaryStop(repo, tid).target["name"] == "成都"
    assert await stop.resolve("不存在的停车场123", (34.0, 108.0), False) is None
    bb = WorldStateBlackboard(
        gps_source="mock_g318",
        gps_fix_fresh=True,
        lat=target["lat"],
        lng=target["lng"],
        speed_kmh=45,
    )
    assert not stop.arrived(bb, 0)
    bb.speed_kmh = 0
    for i in range(15):
        assert not stop.arrived(bb, i)
    bb.gps_fix_fresh = False
    assert not stop.arrived(bb, 15)
    bb.gps_fix_fresh = True
    for i in range(16, 31):
        assert not stop.arrived(bb, i)
    assert stop.arrived(bb, 31)
    stop.set(None)
    assert TemporaryStop(repo, tid).target is None
    assert plan["custom_milestones"] == tm.get_trip_profile(tid)["custom_milestones"]
    host = SimpleNamespace(
        blackboard=bb, temporary_destination=AsyncMock(return_value="ok")
    )
    assert await direct_reply(host, "先去附近的加油站") == "ok"
    host.temporary_destination.assert_awaited_once_with("附近的加油站")
    await direct_reply(host, "取消临时目的地")
    host.temporary_destination.assert_awaited_with("")


def test_drives_confirmed_stop_day_filter_and_reset(daily):
    tm, _repo, tid = daily
    timeline = TimelineService(tm.db_path, tid)
    bb = WorldStateBlackboard(
        gps_source="mock_g318",
        trip_id=tid,
        trip_day=90,
        current_section="北门",
        speed_kmh=25,
        lat=34.26,
        lng=108.95,
    )
    trips = DailyDrives(timeline)
    state = SimpleNamespace(visit=None, last_spot={})
    pm = SimpleNamespace(state=state, fresh=True)
    now = 1700000000
    trips.tick(bb, pm, now)
    bb.lat += 0.0001
    trips.tick(bb, pm, now + 1)
    bb.speed_kmh = 0
    state.visit = SimpleNamespace(
        logged=False, reason="other", start=now + 2, place="东门"
    )
    trips.tick(bb, pm, now + 30)
    assert len(list_legs(tm.db_path, tid)) == 1
    state.visit.logged = True
    state.visit.event_id = timeline.record_event(
        90, "parking_start", "停车", location_name="东门停车场"
    )["id"]
    trips.tick(bb, pm, now + 185)
    first = list_legs(tm.db_path, tid, 90)[0]
    assert first["destination"] == "东门停车场" and first["finished"]
    assert first["seconds"] == 2 and 0 < first["distance_km"] < 0.02
    state.visit = None
    bb.speed_kmh = 30
    bb.trip_day = 91
    trips.tick(bb, pm, now + 86400)
    trips.flush(True)
    assert len(list_legs(tm.db_path, tid)) == 2
    assert len(tm.build_dashboard_analytics(tid, 90)["drive_legs"]) == 1
    tm.reset_trip_for_departure(tid)
    assert not list_legs(tm.db_path, tid)


async def test_cruise_weather_and_meal_without_waypoints(daily):
    tm, repo, tid = daily
    bb = WorldStateBlackboard(
        trip_id=tid,
        trip_day=1,
        gps_source="mock_g318",
        gps_fix_fresh=True,
        lat=34.26,
        lng=108.95,
        speed_kmh=25,
        local_time_str="12:15",
        local_weather="西安 大雨",
    )
    gate = AttentionGatekeeper(
        cfg=Settings(db_path=tm.db_path, trips_dir=tm.trips_dir),
        blackboard=bb,
        roadbook=repo,
        recall_engine=MemoryRecallEngine(tm.db_path, tid),
        on_dispatch=AsyncMock(),
        timeline_service=TimelineService(tm.db_path, tid),
    )
    gate.last_user_active_mono = 0
    gate._departed_days.add((tid, 1))
    bb.cognitive_load = "high"
    assert await gate.evaluate_once(now_mono=120) is None
    bb.cognitive_load = "low"
    warning = await gate.evaluate_once(now_mono=125)
    assert warning.priority == "P1" and "所在地实况" in warning.prompt
    bb.local_weather = ""
    bb.nearby = {"nearest_meal": {"name": "小饭馆", "direct_dist_km": 0.4}}
    meal = await gate.evaluate_once(now_mono=230)
    assert meal.trigger_type == "mealtime_town_prompt"
    assert "附近直线" in meal.prompt and "前方" not in meal.prompt
