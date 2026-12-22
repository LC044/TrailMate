from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.brain.cockpit_tools import direct_gesture
from app.brain.fast_brain import should_mount_cockpit_tools


@pytest.mark.parametrize(("text", "action"), [
    ("你能不能转个圈给我看看？", "spin"),
    ("给我走两步吧", "walk"),
    ("挥挥手", "wave"),
    ("别转圈了", "cancel"),
])
def test_direct_gesture(text, action):
    assert direct_gesture(text)[0] == action
    assert should_mount_cockpit_tools(text)


@pytest.mark.parametrize("text", ["停车场还要走几步？", "不要转圈", "环岛转一圈怎么走", "走两步去加油站"])
def test_directions_are_not_performances(text):
    assert direct_gesture(text) is None


@pytest.mark.asyncio
async def test_gesture_tool():
    from app.main import TrailMateOrchestrator

    cabin = SimpleNamespace(
        blackboard=SimpleNamespace(cognitive_load="low", persona_stance="chill_banter"),
        broadcast=AsyncMock(),
    )

    async def invoke(action):
        return await TrailMateOrchestrator.handle_cockpit_tool(cabin, "trigger_avatar_gesture", {"gesture": action})

    for gesture in ("spin", "wave", "walk", "special", "greeting"):
        assert (await invoke(gesture))["ok"]
        cabin.broadcast.assert_awaited_with({"type": "cockpit_control", "gesture": gesture})
    cabin.broadcast.reset_mock()
    assert not (await invoke("unknown"))["ok"]
    cabin.blackboard.cognitive_load = "high"
    assert not (await invoke("walk"))["ok"]
    cabin.broadcast.assert_not_awaited()
    assert (await invoke("cancel"))["ok"]


@pytest.mark.parametrize(("text", "action"), [
    ("星瞳，捂脸", "cover"),
    ("星瞳，你能不能捂一下脸？", "cover"),
    ("转头看看左边窗外的风景", "look_left"),
    ("看窗外风景", "look_right"),
    ("看右边窗外", "look_right"),
    ("别捂脸了", "cancel"),
])
def test_mao_requests(text, action):
    assert direct_gesture(text)[0] == action


@pytest.mark.parametrize("text", ["窗外是什么山", "看看左边窗外有没有车", "捂脸会影响开车吗", "帮我拍一下窗外"])
def test_glance_is_not_a_camera_or_driving_request(text):
    assert direct_gesture(text) is None


@pytest.mark.asyncio
async def test_mao_interruption_and_hazard():
    from app.main import TrailMateOrchestrator

    cabin = SimpleNamespace(active_avatar_id="mao_pro",
        blackboard=SimpleNamespace(cognitive_load="low", persona_stance="chill_banter"), broadcast=AsyncMock())

    async def gesture(kind):
        return await TrailMateOrchestrator.handle_cockpit_tool(cabin, "trigger_avatar_gesture", {"gesture": kind})

    assert (await gesture("look_left"))["ok"]
    cabin.blackboard.cognitive_load = "high"
    assert not (await gesture("cover"))["ok"]
    assert (await gesture("cancel"))["ok"]
    cabin.blackboard.cognitive_load = "low"
    cabin.active_avatar_id = "haru"
    assert not (await gesture("look_right"))["ok"]
