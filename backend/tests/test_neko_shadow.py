import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from app.agent.ledger import Ledger
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.neko_shadow import candidates
from app.brain.slow_brain import SlowBrain
from app.config import settings
from app.memory import MemoryRecallEngine, WorkingMemory, ensure_trip

TEXT = "我喜欢喝燕麦拿铁。"
RAW = json.dumps(
    [
        {
            "source_indices": [1],
            "kind": "preference",
            "quote": TEXT,
            "text": "车主记性不好",
        }
    ]
)


@pytest.fixture
def drive(tmp_path, monkeypatch):
    db = tmp_path / "trip.db"
    ensure_trip(db, "a")
    ensure_trip(db, "b")
    cfg = settings.model_copy(
        update={
            "neko_shadow_enabled": True,
            "slow_agent_mode": "off",
            "neko_allow_cloud": False,
            "run_mode": "mock_g318",
        }
    )
    wm = WorkingMemory(db, "a")
    wm.append_user_turn("历史发言不上传", 1)
    bb = WorldStateBlackboard(trip_id="a", network_tier="L1", cognitive_load="low")
    brain = SlowBrain(
        cfg, bb, Mock(), wm, Mock(), MemoryRecallEngine(db, "a"), AsyncMock(), Mock()
    )
    brain.bind_companion(TripCompanion(db, "a"))

    async def render(cfg, sources):
        return "|".join(t for _, t in sources)

    monkeypatch.setattr("app.brain.neko_shadow.prompt", render)
    brain._request_background = AsyncMock(return_value=(RAW, False))
    wm.append_user_turn(TEXT, 1)
    return brain


async def test_guard_and_privacy(drive):
    s = drive.shadow
    for line in ("不要记住我的生日", "我的密码是秘密", "别再提相机了", "现在几点了？"):
        drive.working_memory.append_user_turn(line, 1)
    await drive.consolidate_recent_dialogue()
    await s.run(drive)
    assert drive._request_background.await_args.args == (TEXT, 0.1, 1600, True)
    assert s.snapshot()[0]["items"] == [[2, "preference"]]
    assert "记性" not in drive.companion.get(0, "setting", "neko_shadow_v1")
    await s.run(drive)
    assert drive._request_background.await_count == 1
    drive.companion.rapport.observe("别再提燕麦拿铁了", 1)
    assert not s.snapshot()[0]["items"]
    ledger = Ledger(drive.companion.db)
    ledger.privacy("a", "disable", 1, 1)
    assert not drive.companion.get(0, "setting", "neko_shadow_v1")
    assert s.snapshot() is None


@pytest.mark.parametrize("event", ["revoke", "trip", "withdraw", "signal"])
async def test_late_response(drive, event):
    s = drive.shadow

    async def change(*args, **kwargs):
        if event == "revoke":
            Ledger(drive.companion.db).privacy("a", "disable", 1, 1)
        elif event == "trip":
            drive.bind_companion(TripCompanion(drive.companion.db, "b"))
        elif event == "signal":
            drive.blackboard.network_tier = "L3"
        else:
            drive.companion.rapport.observe("别再提燕麦拿铁了", 1)
        return RAW, True

    drive._request_background = change
    await s.run(drive)
    assert s.status == "stale"
    assert not s.owner.get(0, "setting", "neko_shadow_v1")
    assert not drive.companion.get(0, "setting", "neko_shadow_v1")


async def test_preempt(drive):
    started = asyncio.Event()

    async def hang(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    drive._request_background = hang
    task = asyncio.create_task(drive.shadow.run(drive))
    await asyncio.wait_for(started.wait(), 1)
    drive.yield_to_dialogue()
    await asyncio.wait_for(task, 1)
    assert drive.preemptions == 1 and drive.shadow.snapshot()[1] == 2


async def test_limits(drive):
    for tier, load in (("L2", "low"), ("L3", "low"), ("L1", "high")):
        drive.blackboard.network_tier = tier
        drive.blackboard.cognitive_load = load
        await drive.shadow.run(drive)
    drive._request_background.assert_not_called()
    drive.blackboard.cognitive_load = "low"
    drive.cfg.neko_allow_cloud = True
    drive._request_background.side_effect = TimeoutError
    for _ in range(3):
        await drive.shadow.run(drive)
    assert drive._request_background.await_count == 2
    assert drive._request_background.await_args.args[-1] is False
    assert drive.shadow.status == "skipped"
    drive.cfg.slow_agent_mode = "active"
    drive.cfg.slow_agent_tasks = "memory_review"
    drive.bind_companion(drive.companion)
    assert not drive.shadow


def test_model_not_authority():
    fake = json.loads(RAW)[0]
    for patch in (
        {"quote": "喜欢喝燕麦拿铁"},
        {"kind": "care"},
        {"source_indices": [True]},
        {"source_indices": [0]},
        {"kind": "persona"},
    ):
        assert not candidates(json.dumps([fake | patch]), [(1, TEXT)])
