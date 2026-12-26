import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.agent.dialogue import classify, delegate, route_limits
from app.agent.ledger import Conflict
from app.agent.lookup import parse_lookup
from app.brain.dispatch import MATCHES, SCHEMAS, direct_reply, select_tools, valid_args
from test_agent_api import instance as instance  # noqa: PLC0414 - shared pytest fixture


async def test_fast_commands():
    host = SimpleNamespace(
        blackboard=SimpleNamespace(gps_unavailable=True),
        gatekeeper=Mock(),
        handle_cockpit_tool=AsyncMock(
            return_value={"trigger_id": 1, "recorded_entry": 1}
        ),
    )
    assert "15分钟" in await direct_reply(host, "十五分钟后提醒我喝水")
    assert host.handle_cockpit_tool.await_args.args[1]["delay_minutes"] == 15
    assert "21:30" in await direct_reply(host, "晚上九点半提醒我休息")
    assert "300元" in await direct_reply(host, "记一笔加油三百元")
    await direct_reply(host, "安静十分钟")
    host.gatekeeper.set_quiet_mode.assert_called_once_with(10)
    assert "定位" in await direct_reply(host, "现在海拔多少")
    assert await direct_reply(host, "算了，不用提醒了")
    assert await direct_reply(host, "要是十分钟后提醒我就好了") is None
    assert host.handle_cockpit_tool.await_count == 3


def test_bounded():
    assert MATCHES.keys() == SCHEMAS.keys()
    assert not select_tools("今天真开心")
    assert not select_tools("算了，不改道了")
    assert len(select_tools("天气加油酒店海拔提醒记账行程规划声音时间轴名字")) == 6
    assert parse_lookup("附近十公里有没有充电站？") == {"place": "充电站", "km": 10}
    assert parse_lookup("我喜欢今天的天气") is None
    assert classify("不要帮我规划行程") is None
    assert route_limits("安排三天，每天最多开五小时") == {
        "days": 3,
        "max_drive_min": 300,
    }


def setup_lookup(service):
    service.host.blackboard = SimpleNamespace(
        gps_unavailable=False, lat=30, lng=102, off_route=False
    )
    service.host.fast_brain.roadbook = SimpleNamespace(
        has_amap=True,
        search_ahead_places=Mock(return_value=[{"dist_km": 2.8, "name": "测试站"}]),
        query_amap_weather_or_poi=AsyncMock(return_value={"pois": []}),
    )
    return service.host.fast_brain.roadbook


async def test_concurrent_and_heard(instance):
    service, client = instance
    book = setup_lookup(service)
    trip = service.host.active_trip_id
    await delegate(service, "帮我规划三天行程", "slow")
    slow = service.store.claim(trip, {"route_plan"})
    assert slow
    worker = asyncio.create_task(service.lookup_loop())
    try:
        assert "查" in await delegate(service, "帮我查附近加油站", "a")
        async with asyncio.timeout(3):
            while not service.store.pending_notice(trip):
                await asyncio.sleep(0.03)
        assert client.get("/api/agent/hud").json()["status"] == "succeeded"
        line, heard = await service.notice()
        assert "2.8" in line and await service.notice_current()
        book.query_amap_weather_or_poi.assert_not_called()
        heard()
        await asyncio.gather(*service.refreshes)
        assert not await service.notice_current()
        service.store.heartbeat(slow)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


async def test_revision_and_hotel_scope(instance):
    service, _ = instance
    setup_lookup(service)
    trip = service.host.active_trip_id
    await delegate(service, "帮我找附近酒店", "one")
    old = service.store.claim(trip)
    await delegate(service, "最好有停车场，预算三百以内", "two")
    with pytest.raises(Conflict):
        service.store.finish(old, "failed")
    new = service.store.claim(trip)
    assert new["revision"] == 2
    await delegate(service, "成都天气怎么样", "three")
    assert "已取消" in await delegate(service, "算了不找酒店了", "four")
    with pytest.raises(Conflict):
        service.store.heartbeat(new)
    assert "成都" in service.store.claim(trip)["input"]
    assert not await service.notice()


async def test_offline_and_trip(instance):
    service, _ = instance
    book = setup_lookup(service)
    trip = service.host.active_trip_id
    service.host.fast_brain.network_tier = "L3"
    await delegate(service, "帮我用地图查附近酒店", "a")
    await service.run(service.store.claim(trip))
    book.query_amap_weather_or_poi.assert_not_called()
    assert await service.notice()
    service.host.active_trip_id = "new"
    assert not await service.notice_current()
    assert not service.store.hud("new")


async def test_cloud_priority(instance):
    service, _ = instance
    trip = service.host.active_trip_id
    service.host.llm_router.resolve_cloud_endpoint = lambda *args: SimpleNamespace(
        base_url="https://example.org"
    )
    await delegate(service, "帮我分析攻略", "a")
    await delegate(service, "请用云端帮我分析攻略", "b")
    job = service.store.claim(trip, cloud_only=True)
    assert service.remote_available() and service.endpoint(job)[1]
    service.host.fast_brain.network_tier = "L2"
    assert not service.remote_available() and not service.endpoint(job)[1]
    assert not service.store.claim(trip, cloud_only=True)
    assert service.store.claim(trip)


def test_schema_validation():
    fn = SCHEMAS["create_custom_trigger"]["function"]
    args = {"remind_message": "喝水", "trigger_kind": "delay_minutes"}
    assert valid_args(fn, args | {"delay_minutes": 15})
    assert not valid_args(fn, args)
    for bad in (0, -1, True, float("inf"), "15"):
        assert not valid_args(fn, args | {"delay_minutes": bad})
    assert not valid_args(
        fn, args | {"trigger_kind": "clock_time", "clock_hhmm": "24:01"}
    )


async def test_recent_amend_cancel(instance):
    service, client = instance
    book = setup_lookup(service)
    trip = service.host.active_trip_id
    await delegate(service, "帮我用高德查附近酒店", "a")
    await service.run(service.store.claim(trip))
    book.query_amap_weather_or_poi.assert_awaited_once()
    assert await service.notice()
    assert "记下" in await delegate(service, "最好有停车场，预算三百以内", "b")
    assert not await service.notice_current()
    await service.run(service.store.claim(trip))
    assert "还需核实" in (await service.notice())[0]
    assert book.query_amap_weather_or_poi.await_count == 1
    assert "已取消" in await delegate(service, "别找酒店了", "c")
    assert not await service.notice_current()
    assert client.get("/api/agent/hud").json()["detail"] == ""
    assert "已取消" in await delegate(service, "途中查询进度", "d")


async def test_expired_result(instance):
    service, client = instance
    setup_lookup(service)
    trip = service.host.active_trip_id
    await delegate(service, "附近有加油站吗", "a")
    await service.run(service.store.claim(trip))
    assert await service.notice()
    future = service.store.clock() + 121
    service.store.clock = lambda: future
    assert not await service.notice_current()
    assert client.get("/api/agent/hud").json() is None
    assert "已过期" in await delegate(service, "任务进度", "b")


async def test_trip_distance(instance):
    from datetime import date

    service, _ = instance
    setup_lookup(service)
    service.host.roadbook = SimpleNamespace(db_path=service.store.path)
    service.host.gps = SimpleNamespace(state=SimpleNamespace(simulated=True))
    with service.store.db() as db:
        for index in range(2):
            db.execute(
                """INSERT INTO telemetry_logs(trip_id,recorded_at,lat,lng,is_simulated)
                VALUES(?,?,?,?,1)""",
                (
                    "synthetic",
                    f"{date.today()} 11:00:0{index * 5}",
                    30 + 0.001 * index,
                    100,
                ),
            )
    assert "0.1公里" in await direct_reply(service.host, "今天开了多少公里")
    service.host.gps.state.simulated = False
    assert "不足" in await direct_reply(service.host, "今天跑了多少公里")


async def test_orchestrator_delegates_before_model(tmp_path, monkeypatch):
    from app import main
    from app.agent.supervisor import Supervisor
    from app.config import Settings
    from app.database import migrate_database

    db_path = tmp_path / "pipeline.sqlite"
    monkeypatch.setattr(Settings, "db_path", property(lambda _: db_path))
    migrate_database(db_path)
    cabin = main.TrailMateOrchestrator()
    service = Supervisor(
        cabin,
        Settings(slow_agent_mode="active", slow_agent_tasks="quick_lookup,route_plan"),
        tmp_path / "agent",
    )
    monkeypatch.setattr(main, "agent_service", service)
    monkeypatch.setattr(cabin, "_sync_blackboard", dict)
    cabin.fast_brain.network_tier = "L3"
    speech = AsyncMock()
    monkeypatch.setattr(cabin, "_stream_sentence_to_hud", speech)
    for utterance, expected in [
        ("安静十分钟", "10分钟"),
        ("十五分钟后提醒我喝水", "15分钟"),
        ("记一笔加油三百元", "300元"),
        ("帮我找附近酒店", "查一下"),
        ("帮我规划三天行程", "后台分析"),
    ]:
        speech.reset_mock()
        await cabin.submit_dialogue(utterance, from_voice=True)
        await asyncio.wait_for(cabin._speak_task, 2)
        assert speech.await_count == 1, utterance
        assert expected in speech.await_args.args[2]
        assert speech.await_args.args[3] == "local_fast_intent"
    assert {
        t["kind"] for t in service.store.listing(cabin.active_trip_id)["tasks"]
    } == {"route_plan", "quick_lookup"}


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_LIVE") != "1", reason="uses the configured background endpoint"
)
async def test_live_cloud_while_foreground_busy(instance):
    service, _ = instance
    trip = service.host.active_trip_id
    setup_lookup(service)
    service.host.broadcast = AsyncMock()
    service.host.gatekeeper.input_busy = lambda: True
    service.start()
    start = time.perf_counter()
    try:
        receipt = await delegate(
            service, "请用云端帮我分析攻略，比较两天驾驶时长，差值用分钟表示", "guide"
        )
        accepted = time.perf_counter()
        assert "后台" in receipt
        async with asyncio.timeout(6):
            while service.store.hud(trip)["status"] != "running":
                await asyncio.sleep(0.025)
        query = time.perf_counter()
        assert "查一下" in await delegate(service, "附近有没有加油站", "lookup")
        async with asyncio.timeout(3):
            while not service.store.pending_notice(trip):
                await asyncio.sleep(0.01)
        completed = time.perf_counter()
        assert "2.8" in (await service.notice())[0]
        assert service.store.listing(trip)["tasks"][-1]["status"] == "running"
        async with asyncio.timeout(100):
            while True:
                result = service.store.listing(trip)["tasks"][-1]
                if result["status"] != "running":
                    break
                await asyncio.sleep(0.1)
        assert result["metrics"]["slot"] == "background"
        assert result["metrics"]["tools"] >= 2
        assert "129" in result["payload"]["summary"]
        print(
            f"accept_ms={(accepted - start) * 1000:.1f} query_ms={(completed - query) * 1000:.1f} guide_s={time.perf_counter() - start:.1f} tools={result['metrics']['tools']}"
        )
    finally:
        await service.stop()


@pytest.mark.parametrize("bad", [True, False])
async def test_tool_validation_before_write_and_no_replay(monkeypatch, bad):
    from app.blackboard import WorldStateBlackboard
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint

    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat",
        "https://example.invalid/v1",
        "mock",
        "deepseek-v4-flash",
        "test",
        False,
        False,
        True,
        8,
    )
    brain = FastBrain(None, None, None, llm_router=router)
    monkeypatch.setattr(brain, "_get_http_client", Mock())
    monkeypatch.setattr("app.brain.fast_brain.AsyncOpenAI", Mock())
    execute = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(brain, "_execute_l1_tool", execute)
    calls = []

    async def chunks(client, params, **kw):
        calls.append(params)
        if len(calls) > 1:
            return
        fn = SimpleNamespace(
            name="create_custom_trigger",
            arguments='{"trigger_kind":"delay_minutes","delay_minutes":15,"remind_message":"喝水"}',
        )
        other = (
            SimpleNamespace(name="record_expense_or_energy", arguments="{}")
            if bad
            else fn
        )
        tools = [
            SimpleNamespace(index=i, id=str(i), function=t)
            for i, t in enumerate([fn, other])
        ]
        yield SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(tool_calls=tools))]
        )

    monkeypatch.setattr("app.brain.fast_brain.stream_chat", chunks)
    replies = [
        item
        async for item in brain.stream_reply(
            "十五分钟后提醒我喝水", WorldStateBlackboard(), [], {}
        )
    ]
    assert len(calls[0]["tools"]) == 1
    assert execute.await_count == (0 if bad else 1)
    if not bad:
        assert replies[0][1] == "tool_interrupted"
    router.resolve_local_endpoint.assert_not_called()
