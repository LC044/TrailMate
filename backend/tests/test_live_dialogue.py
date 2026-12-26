from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from starlette.requests import Request

from app.blackboard import WorldStateBlackboard
from app.brain.fast_brain import FastBrain, _dialogue_context
from app.config import settings
from app.roadbook import RoadbookRepository
from app.sensors.gps_service import GPSService


async def test_sample_never_replaces_real_fix(monkeypatch, tmp_path):
    from app import main

    gps = GPSService()
    gps.step_simulation_once()
    repo = RoadbookRepository(settings.db_path)
    monkeypatch.setattr(type(settings), "db_path", property(lambda _: tmp_path / "test.db"))
    stub = SimpleNamespace(gps=gps, roadbook=repo, broadcast=AsyncMock(), build_hud_state=lambda: {})
    monkeypatch.setattr(main, "orchestrator", stub)

    async def push(params):
        req = Request({"type": "http", "method": "GET", "path": "/", "headers": [],
                       "query_string": params.encode()})
        return await main.push_phone_gps(req)

    point = "lat=31.0647&lng=120.9629"
    for alt in (8, -5, 0):
        reply = await push(f"{point}&alt={alt}&altitude_valid=true")
        assert reply["altitude_m"] == alt
        assert not reply["used_roadbook_altitude_fallback"]
    before = gps.state.to_dict()
    sample = await push("lat=30.0731&lng=101.8039&alt=4298&device=mobile_gps_test")
    assert sample["test_only"]
    gps.step_simulation_once()
    assert gps.state.to_dict() == before
    assert gps.phone_packets_received == 3
    assert gps.get_network_hint() is None
    await push(point)
    assert gps.state.altitude_source == "unknown"
    ctx = repo.get_route_context(gps.state.lat, gps.state.lng)
    assert ctx["off_route"] and ctx["nearest"] is None and not ctx["ahead"]
    assert ctx["estimated_altitude_m"] == 0
    assert "西安" not in ctx["current_section"]
    board = WorldStateBlackboard(prefetched_brief="折多山的旧天气")
    board.update_from_sensors(gps.hud_telemetry(), ctx, 0, "L1", 30, 0, 0)
    prompt = board.to_prompt_block()
    assert "折多山" not in prompt and "终点在望" not in prompt and "海拔:未知" in prompt
    gps.set_simulation("zheduoshan")
    assert gps.state.simulated and gps.state.lat != before["lat"]


OLD = "老周，别急嘛，刚才系统自检发现车窗摄像头没连上呢，这导致我刚才的位置显示有些小误差哦。"
HISTORY = [{"role": "user", "content": "我在哪？"}, {"role": "assistant", "content": OLD}]


@pytest.mark.parametrize("repeat_again", [True, False])
async def test_stream_blocks_repetition_before_audio(monkeypatch, repeat_again):
    router = Mock()
    router.resolve_cloud_endpoint.return_value = SimpleNamespace(
        model="qwen3.5:9b", is_local=True, enable_tools=True, base_url="", api_key="", timeout_sec=2
    )
    brain = FastBrain(None, None, None, llm_router=router)
    calls = []

    async def stream(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1 or repeat_again:
            yield OLD[:7]
            yield OLD[7:]
        else:
            yield "现在是上午十一点。"

    monkeypatch.setattr(brain, "_stream_openai_compatible", stream)
    board = WorldStateBlackboard(gps_source="phone_push", off_route=True)
    result = [x async for x in brain.stream_reply("现在几点了？", board, HISTORY, {"memory_prompt": OLD})]
    assert len(calls) == 2 and not calls[1]["enable_tools"]
    assert not calls[0]["working_context"] and OLD not in calls[0]["sys_prompt"]
    assert "定位已过期" in calls[0]["sys_prompt"]
    assert "西安" not in calls[0]["sys_prompt"]
    assert len(result) == 1 and "摄像头" not in result[0][0]
    assert (result[0][1] == "duplicate_guard") == repeat_again


def test_history_isolation():
    assert _dialogue_context("真的假的呀", HISTORY) == (HISTORY[:1], True)
    for query in ("刚才我在哪", "再说一遍", "昨天几点出发的"):
        assert _dialogue_context(query, HISTORY) == (HISTORY, False)


async def test_partial_failure_does_not_restart_speech(monkeypatch, caplog):
    router = Mock()
    router.resolve_cloud_endpoint.return_value = SimpleNamespace(
        model="chat", is_local=False, enable_tools=False, base_url="", api_key="", timeout_sec=2
    )
    brain = FastBrain(None, None, None, llm_router=router)

    async def stream(**kwargs):
        yield "已经播出的内容。"
        raise TimeoutError("sensitive request data")

    monkeypatch.setattr(brain, "_stream_openai_compatible", stream)
    replies = [s async for s, _ in brain.stream_reply("聊点别的吧", WorldStateBlackboard(), [], {})]
    assert replies == ["已经播出的内容。"]
    router.resolve_local_endpoint.assert_not_called()
    assert "error=TimeoutError partial=True elapsed_ms=" in caplog.text
    assert "sensitive request data" not in caplog.text


async def test_stale_phone_cannot_supply_current_address():
    repo = Mock()
    brain = FastBrain(None, repo, None, llm_router=Mock())
    result = await brain._execute_l1_tool(
        "query_live_weather_and_location", "{}", WorldStateBlackboard(gps_source="phone_push")
    )
    assert result["source"] == "stale_gps"
    repo.query_amap_weather_or_poi.assert_not_called()
