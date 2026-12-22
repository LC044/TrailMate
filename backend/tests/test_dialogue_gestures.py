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
