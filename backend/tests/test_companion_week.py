from unittest.mock import AsyncMock, Mock

import pytest

from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.conversation import INVITE, OPENING, TOPICS, check_short_reply, style_for_turn, voice_cue
from app.brain.fast_brain import should_mount_cockpit_tools
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.playback import Playback
from app.brain.slow_brain import SlowBrain
from app.config import settings
from app.memory import ensure_trip, MemoryRecallEngine


def test_week_persists_across_restarts_and_stops(tmp_path):
    db = tmp_path / "week.db"
    ensure_trip(db, "A")
    ensure_trip(db, "B")
    heard = []
    jokes = [{"content": "行李箱叫胖橘"}]
    for day in range(1, 8):
        for i in range(4):
            buddy = TripCompanion(db, "A")
            cand = buddy.icebreak(day, 100, 0, jokes)
            assert cand and cand.prompt not in heard
            assert cand.prompt.endswith(INVITE) == (i == 0)
            assert not should_mount_cockpit_tools(cand.prompt)
            heard.append(cand.prompt)
            cand.on_heard()
        assert not buddy.icebreak(day, 110, 0, jokes)
    assert len(set(heard)) == 28
    assert sum("胖橘" in line for line in heard) == 1
    assert TripCompanion(db, "B").icebreak(1, 100, 0, jokes).prompt == heard[0]
    for day in range(8, 21):
        for _ in range(4):
            cand = buddy.icebreak(day, 100, 0, jokes)
            if cand:
                assert cand.prompt not in heard
                heard.append(cand.prompt)
                cand.on_heard()
    assert len(heard) == sum(len(row) - 1 for row in TOPICS) + 1
    assert not buddy.icebreak(21, 100, 0, jokes)


async def test_playback_and_unanswered(tmp_path):
    db = tmp_path / "week.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    bb = WorldStateBlackboard(trip_id="A")
    p = Playback("silence_p2_icebreak", "P2", 99999, turn="hello", sent={0})
    gate = AttentionGatekeeper(settings, bb, Mock(), Mock(), AsyncMock(return_value=p))
    gate.companion = buddy
    gate.last_user_active_mono = 1
    one = buddy.icebreak(1, 1000, 0, [])
    await gate._dispatch(one, 1000)
    assert p.asks and not p.acknowledge("wrong", 0)
    assert buddy.icebreak(1, 1001, 0, []).prompt == one.prompt
    assert p.acknowledge("hello", 0)
    assert buddy.icebreak(1, 1100, 0, []).prompt != one.prompt
    assert not buddy.icebreak(1, 1200, 1, [])
    assert not buddy.icebreak(2, 1200, 1, []).prompt.endswith(INVITE)


async def test_stable_preferences_newest_wins(tmp_path):
    db = tmp_path / "week.db"
    ensure_trip(db, "A")
    recall = MemoryRecallEngine(db, "A")
    working = Mock()
    slow = SlowBrain(
        settings, WorldStateBlackboard(), Mock(), working, Mock(), recall, Mock(), llm_router=Mock()
    )
    for day, text in enumerate(("我喜欢香菜", "我不喜欢香菜", "我喜欢香菜吗？"), 1):
        working.fetch_unconsolidated_turns.return_value = [
            dict(id=day, trip_day=day, role="user", spoken_text=text)
        ]
        await slow.consolidate_recent_dialogue(False)
    memories = recall.list_companion_memories()
    assert len(memories) == 1
    assert memories[0]["origin_day"] == 2
    assert "不喜欢香菜" in memories[0]["content"]
    for i in range(8):
        recall.upsert_companion_memory("user_preference", str(i), f"爱听歌曲{i}", 3)
    context = recall.recall_for_turn("面里放香菜行吗", 4, 100, "模拟", rich_mode=False)
    assert "不喜欢香菜" in context["memory_prompt"]


def test_tone_boundaries():
    assert voice_cue("真好，演出又取消了") == "倾听"
    assert voice_cue("别劝我，想吐个槽") == "倾听"
    assert voice_cue("我买书比读书快，接个梗") == "玩笑"
    assert "运动视差" in style_for_turn("为什么近处的树比远山移动快？", [])
    assert "遗书" not in check_short_reply("接个梗", "都在写遗书了", [])
    assert "至少" not in check_short_reply("没通过", "至少你努力了。", [])
    assert "至少" not in check_short_reply("拍了一下午，照片全糊了。", "留在相册里就好，至少还有那个下午。", [])
    assert should_mount_cockpit_tools("帮我设置一个闹钟，顺便开个玩笑")
    assert not should_mount_cockpit_tools(OPENING + "明天十点提醒我")
    assert not should_mount_cockpit_tools("别给我上课，我就是想吐个槽")


def test_grief_overrides_celebration_and_prevents_early_chat(tmp_path):
    db = tmp_path / "journey.db"
    ensure_trip(db, "one")
    buddy = TripCompanion(db, "one")
    text = "终于毕业了，可最想告诉的人已经不在了。"
    assert voice_cue(text) == "倾听"
    assert "恭喜" not in check_short_reply(text, "恭喜你呀。", [])
    buddy.listen(text, WorldStateBlackboard(), "neutral", 300)
    assert buddy.rest_until >= 1200


def test_proactive_topic_quota_and_session_isolation(tmp_path):
    db = tmp_path / "journey.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    buddy.preference = "少聊"
    for _ in range(2):
        buddy.icebreak(1, 2000, 0, []).on_heard()
    assert buddy.icebreak(1, 3000, 0, []) is None
    buddy.preference = "多聊"
    assert buddy.icebreak(1, 3200, 0, []) is not None
    assert buddy.offer(WorldStateBlackboard(trip_day=4), 3000) is None


def test_explanation_scope_and_updates():
    from app.brain.conversation import short_update, simple_explanation

    assert "气压" in simple_explanation("为什么高原上水开得快？")
    assert not simple_explanation("为什么火星天空是红色？")
    assert not simple_explanation("为什么我拍的天空不蓝，帮我调相机")
    history = [{"role": "assistant", "content": "它在蹭裤脚吗？"}]
    assert short_update("它今天很亲人", history)
    assert not short_update("你刚才说什么？", history)
