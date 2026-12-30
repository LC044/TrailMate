from unittest.mock import AsyncMock, Mock

import pytest

from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.conversation import voice_cue
from app.brain.persona import _render_companion_soul
from app.brain.slow_brain import SlowBrain
from app.brain.vision_scout import CALIBRATED_SCOUT_PROMPT, QWEN_SCOUT_PROMPT
from app.config import settings
from app.memory import MemoryRecallEngine, WorkingMemory, ensure_trip


@pytest.fixture
def trip(tmp_path):
    db = tmp_path / "coast.db"
    ensure_trip(db, "a")
    bb = WorldStateBlackboard(trip_id="a", cognitive_load="low", current_section="海南海岸")
    return TripCompanion(db, "a"), bb


async def test_no_invented_route_vehicle_or_passengers(trip):
    buddy, bb = trip
    wm = WorkingMemory(buddy.db, "a")
    rec = MemoryRecallEngine(buddy.db, "a")
    slow = SlowBrain(settings, bb, Mock(), wm, Mock(), rec, Mock(), llm_router=Mock())
    wm.append_user_turn("给这台车起名小白", 1)
    slow._complete_background_task = AsyncMock(return_value=("", False))
    await slow.compile_day_chronicle(1)
    memory = rec.list_companion_memories()[0]["content"]
    assert "小白" in memory
    soul = _render_companion_soul(False, False, {"trip_title": "海南环岛", "vehicle_name": "小蓝"})
    assert "海南环岛" in soul and "小蓝" in soul
    for prompt in (memory, soul, slow._complete_background_task.call_args.args[0],
                   CALIBRATED_SCOUT_PROMPT, QWEN_SCOUT_PROMPT, _render_companion_soul(True, False)):
        assert not any(k in prompt for k in ("捷途", "G318", "拉萨", "单人", "川藏"))


def test_recovery_preserves_explicit_hold(trip):
    buddy, bb = trip
    assert voice_cue("今天这条路开着挺好的") == "闲聊"
    assert voice_cue("终于把我气笑了") == "倾听"
    buddy.listen("我有点想家了", bb, "neutral", 10)
    assert buddy.rest_until == 910
    buddy.listen("我好多了", bb, "neutral", 20)
    assert buddy.rest_until <= 20
    buddy.listen("我想静静", bb, "neutral", 30)
    buddy.listen("好难过", bb, "neutral", 40)
    buddy.listen("我好多了", bb, "neutral", 50)
    assert buddy.rest_until == 930


async def test_relationship_recall_and_revoke(trip):
    buddy, bb = trip
    buddy.listen("这首老歌我爸以前最爱听了", bb, "neutral", 10)
    await buddy.returns.prepare(bb, 500)
    assert "你爸" in buddy.returns.pick(bb, 501, True)[2]
    bb.current_section = "老歌博物馆"
    bb.trip_day = 2
    buddy = TripCompanion(buddy.db, "a")
    await buddy.returns.prepare(bb, 800)
    assert "你爸" in buddy.returns.pick(bb, 801, True)[2]
    buddy.listen("别再提老歌了", bb, "neutral", 900)
    assert not buddy.returns.pick(bb, 901, True)


@pytest.mark.parametrize("cancel", ["我不想拍彩虹了", "这事别记了", "别再提彩虹了"])
def test_withdrawal_survives_restart(trip, cancel):
    buddy, bb = trip
    rec = MemoryRecallEngine(buddy.db, "a")
    buddy.listen("我想拍彩虹", bb, "neutral", 10)
    rec.upsert_daily_chronicle(1, "彩虹")
    buddy.listen(cancel, bb, "neutral", 20)
    bb.trip_day = 2
    buddy = TripCompanion(buddy.db, "a")
    assert not buddy.offer(bb, 1000)
    assert "彩虹" not in buddy.overview(1)["diary"]
    assert "彩虹" not in rec.recall_for_turn("昨天", 2, 0, "海边")["memory_prompt"]


async def test_private_and_revised_preferences(trip):
    buddy, bb = trip
    rec = MemoryRecallEngine(buddy.db, "a")
    wm = WorkingMemory(buddy.db, "a")
    slow = SlowBrain(settings, bb, Mock(), wm, Mock(), rec, Mock(), llm_router=Mock())
    for text in ("我喜欢吃辣，这事别记下来", "我喜欢香菜", "忘掉我喜欢香菜这件事",
                 "我喜欢喝咖啡", "我现在不喝咖啡了"):
        wm.append_user_turn(text, 1)
    await slow.consolidate_recent_dialogue(False)
    assert [r["content"] for r in rec.list_companion_memories()] == ["车主偏好：我现在不喝咖啡了"]


def test_legacy_vehicle_and_paired_history(trip):
    buddy, _ = trip
    rec = MemoryRecallEngine(buddy.db, "a")
    rec.upsert_companion_memory("inside_joke", "joke_vehicle_nickname",
                                "车主给这台捷途旅行者起了专属外号叫「小白」（原话：车叫小白）", 1)
    assert rec.list_companion_memories()[0]["content"] == "这辆车的外号是「小白」（原话：车叫小白）"
    buddy.rapport.observe("别再提小白了", 1)
    assert not rec.list_companion_memories()
    history = [
        {"role": "user", "content": "说说小白"},
        {"role": "assistant", "content": "这名字是你起的"},
        {"role": "user", "content": "我想吃面"},
        {"role": "assistant", "content": "好呀"},
    ]
    assert buddy.rapport.filter_history(history) == history[2:]


def test_recovery_needs_more_than_one_joke(trip):
    buddy, bb = trip
    buddy.listen("好累", bb, "tired", 1)
    buddy.listen("接个梗", bb, "neutral", 5)
    assert 5 < buddy.rest_until < 901
    buddy.listen("终于拍到了，太开心了", bb, "neutral", 10)
    assert buddy.rest_until <= 10
    assert buddy.rapport.presence.current(11) == "happy"


def test_completed_wish_with_classifier(trip):
    buddy, bb = trip
    buddy.listen("我想拍彩虹", bb, "neutral", 10)
    bb.trip_day = 2
    buddy.listen("终于拍到了那道彩虹", bb, "neutral", 20)
    assert "如愿" in buddy.offer(bb, 30).prompt


def test_scoped_withdrawal_preserves_other_trips_and_reminders(trip):
    buddy, bb = trip
    buddy.listen("别再提醒我喝水了", bb, "neutral", 10)
    assert buddy.rapport.permits("喝水")
    buddy.listen("别再提彩虹了", bb, "neutral", 20)
    assert not buddy.rapport.permits("彩虹")
    ensure_trip(buddy.db, "b")
    assert TripCompanion(buddy.db, "b").rapport.permits("彩虹")
    buddy.listen("可以再聊彩虹了", bb, "neutral", 30)
    assert buddy.rapport.permits("彩虹")


def test_no_invented_offline_landmarks():
    from app.llm.router import LLMRouter

    for snapshot in (None, {"slot": "front"}):
        _, lines = LLMRouter._build_smart_roadbook_reply(Mock(), "你好", {"altitude_m": 18}, {}, 0, snapshot)
        assert "18米" in lines[0]
        assert not any(word in "".join(lines) for word in ("雪山", "冬日", "公里", "拉萨", "观景台"))
