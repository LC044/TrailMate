"""Single-driver companionship through the actual low-priority scheduler."""

from unittest.mock import AsyncMock, Mock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.musing import FAVORITE, SUN
from app.brain.playback import Playback
from app.config import settings
from app.memory import ensure_trip


@pytest.fixture
def road(tmp_path):
    db = tmp_path / "ride.db"
    ensure_trip(db, "a")
    bb = WorldStateBlackboard(
        trip_id="a",
        trip_day=1,
        speed_kmh=44,
        cognitive_load="low",
        local_time_str="10:30",
        current_section="河谷",
    )
    gate = AttentionGatekeeper(
        settings, bb, Mock(db_path=db), Mock(), AsyncMock(return_value=None)
    )
    gate.roadbook.get_route_context.return_value = {}
    gate.recall_engine.recall_for_turn.return_value = {}
    buddy = TripCompanion(db, "a", musing_persona=lambda: "buddy")
    gate.companion = buddy

    def say(text, now=1000):
        gate.mark_user_active(now, text)
        return buddy.listen(text, bb, "neutral", now)

    return gate, bb, buddy, say


async def test_silence_alone_is_not_a_prompt(road):
    gate, bb, buddy, say = road
    say("好")
    for now in (1600, 3000, 4500):
        assert not await gate.evaluate_once(now)
    bb.cognitive_load = "medium"
    bb.stable_cruise = True
    assert not await gate.evaluate_once(6000)
    gate.on_dispatch.assert_not_called()
    assert not buddy.musing.spent


async def test_share_then_leave_space(road):
    gate, _, buddy, say = road
    say("我今天终于拍到日出了！")
    assert not await gate.evaluate_once(1470)
    hit = await gate.evaluate_once(1490)
    assert hit.trigger_type == "personal_thought"
    assert hit.prompt == SUN.line
    assert not gate.awaiting_user_reply_since
    assert not await gate.evaluate_once(1600)
    assert not gate.unanswered_p2_streak
    say("我喜欢老街", 1700)
    assert not await gate.evaluate_once(2200)
    assert gate.on_dispatch.await_count == 1
    assert buddy.musing.shared_day == 1


async def test_playback(road, monkeypatch):
    gate, _, buddy, say = road
    say("我喜欢日出")
    receipt = Playback("personal_thought", "P2", 1540, turn="reply", sent={1})
    gate.on_dispatch.return_value = receipt
    await gate.evaluate_once(1500)
    assert not receipt.asks
    assert not receipt.acknowledge("wrong", 1)
    assert not buddy.musing.spent
    monkeypatch.setattr("app.brain.gatekeeper.time.monotonic", lambda: 1501)
    assert receipt.acknowledge("reply", 1)
    assert SUN in buddy.musing.spent
    assert say("为什么呀？", 1510) == SUN.reason
    assert not say("为什么呀？", 1511)


@pytest.mark.parametrize(
    "block",
    [
        "quiet",
        "high",
        "medium",
        "tired",
        "night",
        "day",
        "trip",
        "changed",
        "withdraw",
        "cancel",
        "private",
        "expired",
        "interrupted",
        "persona",
        "rest",
    ],
)
async def test_never_share_stale_or_unsafe(road, block):
    gate, bb, buddy, say = road
    say("我喜欢日出")
    if block == "quiet":
        gate.set_quiet_mode(1, 1020)
    elif block in ("high", "medium"):
        bb.cognitive_load = block
    elif block == "tired":
        bb.driver_mood_hint = "tired"
    elif block == "night":
        bb.is_night_driving = True
    elif block == "day":
        bb.trip_day += 1
    elif block == "trip":
        bb.trip_id = "b"
    elif block == "changed":
        say("换个话题", 1010)
    elif block == "withdraw":
        say("别再提日出了", 1010)
    elif block == "private":
        say("这事别记了", 1010)
    elif block == "interrupted":
        gate.interrupted(1020)
    elif block == "persona":
        buddy.musing.personality = lambda: "lively_cute"
    elif block == "rest":
        assert say("不用特意找话题", 1010) == "嗯。"
        assert gate.can_emit_proactive("P0", 1020)
    elif block == "cancel":
        say("好难过", 1010)
    hit = await gate.evaluate_once(2200 if block == "expired" else 1510)
    assert not hit or hit.trigger_type != "personal_thought"
    assert not buddy.musing.spent


@pytest.mark.parametrize("persona", FAVORITE)
def test_own_interest_only_explained_after_ack(road, persona):
    _, _, buddy, say = road
    buddy.musing.personality = lambda: persona
    line = say("你在想什么呢？")
    assert line == FAVORITE[persona].line
    buddy.musing.confirm("另一句", 1, 1001)
    assert not say("为什么", 1002)
    assert line == say("你在想什么？", 1003)
    buddy.musing.confirm(line, 1, 1004)
    assert say("怎么说？", 1005) == FAVORITE[persona].reason
    assert say("你在想什么？", 1010) != line


async def test_failed_sink_does_not_commit(road):
    gate, _, buddy, say = road
    gate.on_dispatch.return_value = False
    say("我特别喜欢日出")
    assert (await gate.evaluate_once(1500)).prompt == SUN.line
    assert not buddy.musing.spent
    assert not await gate.evaluate_once(1505)
    assert not say("为什么", 1510)


async def test_tool_turn_discards_unsaid_association(road):
    gate, _, buddy, say = road
    say("我喜欢日出")
    gate.mark_user_active(1010, "提醒我半小时后休息")
    assert not buddy.musing.pending
    assert not await gate.evaluate_once(1540)


def test_shop_is_anchored_and_yields_to_new_topic(road, monkeypatch):
    from app.brain.rapport import companion_context

    _gate, bb, buddy, say = road
    buddy.musing.personality = lambda: "lively_cute"
    line = say("你在想什么呢")
    assert not buddy.musing.scene
    buddy.musing.confirm(line, 1, 1002)
    assert "手写" in line
    assert "歪" in say("为什么呀", 1005)
    assert "慢半拍" in say("那家店叫什么", 1065)
    assert "明信片" in say("卖什么", 1100)
    question = "你那家店下雨天有什么特别的规矩？"
    assert say(question, 1110) is None
    monkeypatch.setattr("app.brain.musing.time.monotonic", lambda: 1110)
    assert "慢半拍" in companion_context(buddy.rapport, question, bb, "lively_cute")
    assert "慢半拍" not in companion_context(
        buddy.rapport, question, bb, "lively_cute", custom=True
    )
    assert "慢半拍" not in companion_context(
        buddy.rapport, question, bb, "lively_cute", conversational=False
    )
    assert say("换个话题吧", 1120) == "好，聊点别的。"
    assert not buddy.musing.scene
    assert say("卖什么", 1130) is None


@pytest.mark.parametrize(
    "reason", ["expired", "new_topic", "mute", "switch", "quiet", "real"]
)
def test_no_shop_leak(road, reason):
    gate, _bb, buddy, say = road
    line = say("你想啥呢")
    buddy.musing.confirm(line, 1, 1002)
    if reason == "new_topic":
        say("我想学画画", 1050)
    elif reason == "mute":
        say("别再提面馆了", 1050)
    elif reason == "switch":
        buddy.musing.personality = lambda: "lively_cute"
    elif reason == "quiet":
        gate.set_quiet_mode(1, 1050)
    elif reason == "real":
        say("查一下附近的面馆", 1050)
    assert say("那家店叫什么", 1700 if reason == "expired" else 1150) is None


def test_imagined_past_and_weather(road):
    from app.brain.fast_brain import should_mount_cockpit_tools
    from app.brain.musing import SHOP_RULE

    _, _, buddy, say = road
    buddy.musing.confirm(say("你在想什么"), 1, 1001)
    line = buddy.musing.short_line("我会选那台旧缝纫机，它记得我第一笔订单。", "旧东西")
    assert line == "我会选那台旧缝纫机。"
    assert (
        buddy.musing.short_line("下雨天我想把伞借给客人。还有第二句。", "下雨天")
        == "下雨天我想把伞借给客人。"
    )
    assert SHOP_RULE.fullmatch("你那家店下雨天有什么特别的规矩？")
    for live in ("前面会下雨吗？", "你那家店附近下雨吗？", "查一下附近的面馆"):
        assert not SHOP_RULE.fullmatch(live)
        assert should_mount_cockpit_tools(live)
