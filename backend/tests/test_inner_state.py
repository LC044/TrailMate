import time
from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.inner_state import QUESTION, appraise
from app.brain.presence import CARDS
from app.config import settings
from app.memory import TimelineService, WorkingMemory, ensure_trip

Q = "你现在心情怎么样？"


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (-1, "calm"),
        (0, "delight"),
        (599, "delight"),
        (600, "content"),
        (3599, "content"),
        (3600, "calm"),
    ],
)
def test_decay(age, expected):
    now = 1700000000
    goal = {
        "status": "done",
        "evidence": [1, 2, 3],
        "progress_at": datetime.fromtimestamp(now - age).isoformat(),
    }
    assert appraise(goal, now).phase == expected
    goal["progress_at"] = "bad"
    assert appraise(goal, now).phase == "calm"


@pytest.fixture
def trip(tmp_path):
    db = tmp_path / "day.db"
    ensure_trip(db, "A")
    bb = WorldStateBlackboard(
        trip_id="A", trip_day=1, cognitive_load="low", gps_source="mock_g318"
    )
    buddy = TripCompanion(db, "A")
    buddy.listen("开始三日明信片", bb, "neutral", time.monotonic())
    timeline = TimelineService(db, "A")
    cfg = settings.model_copy(
        update={"companion_affect_enabled": True, "run_mode": "mock_g318"}
    )
    brain = FastBrain(cfg, Mock(), None, llm_router=Mock())
    return buddy, bb, timeline, brain


async def ask(trip, history=None, name="buddy"):
    buddy, bb, _, brain = trip
    cb = AsyncMock()
    parts = [
        p
        async for p in brain.stream_reply(
            Q,
            bb,
            history or [],
            {"rapport": buddy.rapport},
            personality=name,
            on_emotion=cb,
        )
    ]
    brain.llm_router.resolve_cloud_endpoint.assert_not_called()
    if not parts:
        cb.assert_not_awaited()
        return "", ""
    assert len(parts) == 1 and parts[0][1] == "local_affect"
    cb.assert_awaited_once()
    return cb.await_args.args[0], parts[0][0]


def add(trip, day):
    _, bb, timeline, _ = trip
    bb.trip_day = day
    timeline.record_event(day, "journal_snap", "test", photo_path=f"{day}.jpg")


async def test_progress_restart_abandon(trip):
    buddy, bb, _, _ = trip
    add(trip, 1)
    add(trip, 1)
    assert "平静" in (await ask(trip))[1]
    add(trip, 2)
    assert "盼" in (await ask(trip))[1]
    assert "progress_at" not in buddy.postcard(2)
    goal = buddy.postcard(2, timing=True)
    assert appraise(goal, time.time() + 86500).phase == "calm"
    add(trip, 3)
    assert (await ask(trip))[0] == "happy"
    assert buddy.rapport.presence.current() == "calm"
    other = TripCompanion(buddy.db, "A")
    assert (await ask((other, *trip[1:])))[0] == "happy"
    assert len({(await ask(trip, name=k))[1] for k in CARDS}) == 5
    buddy.listen("放弃三日明信片", bb, "neutral", time.monotonic())
    assert "平静" in (await ask(trip))[1]


async def test_precedence_and_withdrawal(trip):
    buddy, bb, *_ = trip
    for day in (1, 2, 3):
        add(trip, day)
    assert "平静" in (await ask(trip, [{"role": "user", "content": "换个话题吧"}]))[1]
    bb.cognitive_load = "high"
    assert await ask(trip) == ("", "")
    bb.cognitive_load = "low"
    bb.trip_id = "B"
    assert await ask(trip) == ("", "")
    bb.trip_id = "A"
    buddy.listen("别再提明信片了", bb, "neutral", time.monotonic())
    assert "平静" in (await ask(trip))[1]
    buddy.listen("我很难过", bb, "neutral", time.monotonic())
    assert (await ask(trip))[0] == "care"
    buddy.listen("我就想静静，先别说话", bb, "neutral", time.monotonic())
    assert await ask(trip) == ("", "")


async def test_repeat_only_after_ack(trip):
    buddy, bb, *_ = trip
    for day in (1, 2, 3):
        add(trip, day)
    wm = WorkingMemory(buddy.db, "A")
    original = await ask(trip)
    for ack in (False, True):
        wm.append_user_turn(Q, bb.trip_day)
        uid = wm.begin_assistant_turn(bb.trip_day, require_ack=True)
        index = wm.add_planned_sentence(uid, original[1])
        if ack:
            assert wm.ack_sentence(uid, index, original[1])
            wm.finalize_active_turn()
        else:
            wm.interrupt_active_turn()
        reply = await ask(trip, wm.get_context_messages())
        assert (reply != original) == ack


def test_direct_questions_only():
    assert QUESTION.fullmatch("你自己今天的心情如何？")
    for text in (
        "你心情不好吗",
        "你心情怎么样，帮我改道",
        "你觉得我的心情怎么样",
        "我问他你心情如何",
    ):
        assert not QUESTION.fullmatch(text)


def test_opinion_only_when_invited(trip):
    from app.brain.fast_brain import should_mount_cockpit_tools
    from app.brain.inner_state import opinion

    buddy, _, *_ = trip
    q = "我喜欢大商场。安静的湖边和大商场，你更喜欢哪个？"
    assert not should_mount_cockpit_tools(q)
    assert should_mount_cockpit_tools("请安静十分钟")
    assert "湖岸" in opinion(q, "gentle_healing", buddy.rapport)
    assert not opinion("我想去商场", "buddy", buddy.rapport)
    assert not opinion("咖啡和红茶，你更喜欢哪个？", "buddy", buddy.rapport)
    assert not opinion("急弯和山路，你更喜欢哪个？", "buddy", buddy.rapport)
    buddy.rapport.presence.observe("我好难过", False, time.monotonic())
    assert not opinion(q, "buddy", buddy.rapport)


async def test_failure_and_late_withdrawal(trip, monkeypatch):
    import sqlite3

    buddy, _, *_ = trip

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("busy")

    monkeypatch.setattr(buddy, "postcard", locked)
    assert "平静" in (await ask(trip))[1]

    def withdraw(*args, **kwargs):
        buddy.rapport.observe("别再提照片了", 1)
        return {
            "status": "done",
            "evidence": [1, 2, 3],
            "progress_at": datetime.now().isoformat(),
        }

    monkeypatch.setattr(buddy, "postcard", withdraw)
    assert "平静" in (await ask(trip))[1]
