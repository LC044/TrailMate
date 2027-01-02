"""Deterministic mock drive with real SQLite and an explicit audio sink."""

import asyncio
import time
from unittest.mock import AsyncMock, Mock

import pytest

from app.blackboard.world_state import CognitiveLoadEstimator, WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.gatekeeper import AttentionGatekeeper, ProactiveCandidate
from app.brain.playback import Playback
from app.config import settings
from app.main import TrailMateOrchestrator
from app.memory import TimelineService, ensure_trip


@pytest.fixture
def drive(tmp_path):
    db = tmp_path / "buddy.db"
    ensure_trip(db, "A")
    bb = WorldStateBlackboard(
        trip_id="A",
        trip_day=1,
        speed_kmh=40,
        cognitive_load="low",
        local_time_str="10:00",
        current_section="沿海公路",
    )
    bb.daylight_window = {"solar": {"now_hhmm": "10:00"}}
    road = Mock(db_path=db)
    recall = Mock()
    recall.recall_for_turn.return_value = {"past_chronicles_count": 2}
    gate = AttentionGatekeeper(
        settings, bb, road, recall, AsyncMock(return_value=None), timeline_service=TimelineService(db, "A")
    )
    gate.mark_user_active(1000)
    gate.companion = TripCompanion(db, "A")
    return gate, bb, gate.companion


async def test_quiet_busy_then_confirmed_visit(drive):
    gate, bb, buddy = drive
    bb.nearest_milestone = dict(id=8, name="海湾", direct_dist_km=1, category="viewpoint", altitude_m=32)
    gate.proactivity_level = "quiet_guard"
    assert await gate.evaluate_once(1050) is None
    gate.proactivity_level = "standard_buddy"
    gate.on_dispatch.return_value = False
    await gate.evaluate_once(1100)
    assert not gate.last_proactive_mono
    pending = Playback("geofence_p2_scenic", "P2", 1300, turn="t", sent={0}, planned={0})
    gate.on_dispatch.return_value = pending
    await gate.evaluate_once(1150)
    assert not pending.acknowledge("bad", 0)
    assert not pending.acknowledge("t", 1)
    gate.roadbook.mark_milestone_visited.assert_not_called()
    assert pending.acknowledge("t", 0)
    assert not pending.acknowledge("t", 0)
    gate.roadbook.mark_milestone_visited.assert_called_once_with(8)
    assert gate.awaiting_user_reply_since == 0


async def test_custom_due_busy_and_quiet(drive):
    gate, bb, _ = drive
    gate.create_custom_trigger("A", "delay_minutes", "带上相机", delay_minutes=1, now_epoch=10)
    gate.set_quiet_mode(1, 1000)
    assert await gate.evaluate_once(1050, 80) is None
    gate.on_dispatch.return_value = False
    await gate.evaluate_once(1061, 91)
    assert len(gate.list_custom_triggers("A")) == 1
    assert not gate.timeline_service.list_events(1)
    gate.on_dispatch.return_value = None
    assert (await gate.evaluate_once(1071, 101)).trigger_type == "custom_user_trigger"
    assert not gate.list_custom_triggers("A")
    assert len(gate.timeline_service.list_events(1)) == 1


async def test_observations_restart_icebreak_clock(drive):
    gate, bb, buddy = drive
    gate.record_external_proactive("P2", 1750)
    assert not gate.can_emit_proactive("P2", 1800)
    assert gate.can_emit_proactive("P2", 1890)
    assert await gate.evaluate_once(1901) is None
    assert (await gate.evaluate_once(2651)).trigger_type == "silence_p2_icebreak"
    assert gate.refresh_unanswered_backoff(2697) == 1
    assert buddy.pace > 1
    gate.mark_user_active(2700)
    assert gate.unanswered_p2_streak == 0
    assert gate.awaiting_user_reply_since == 0
    gate.record_external_proactive("P2", 2750, True)
    gate.mark_user_active(2752)
    assert buddy.pace == 1


def test_cross_day_thread_revisit_and_badges(drive):
    gate, bb, buddy = drive
    buddy.listen("我想看到彩虹", bb, "neutral", 1)
    tl = gate.timeline_service
    tl.record_event(
        1, "journal_snap", "海边", location_name=bb.current_section, photo_path="one.jpg", altitude_m=4010
    )
    assert buddy.overview(1)["wish"]["done"]
    assert len(buddy.overview(1)["badges"]) == 2
    bb.trip_day = 2
    tl.record_event(2, "proactive_care", "视觉发现：彩虹", location_name="山顶", photo_path="two.jpg")
    other = TripCompanion(buddy.db, "B")
    assert "彩虹" not in other.overview(1)["diary"]
    assert not other.overview(1)["badges"]
    restarted = TripCompanion(buddy.db, "A")
    item = restarted.offer(bb, 10)
    assert "我想看到彩虹" in item.prompt
    item.on_heard()
    revisit = restarted.offer(bb, 1000)
    assert "沿海公路" in revisit.prompt
    revisit.on_heard()
    assert not restarted.overview(2)["wish"]["done"]
    tl.record_event(2, "journal_snap", "第二张", location_name="海边", photo_path="three.jpg")
    assert restarted.overview(2)["wish"]["done"]
    assert "实现" in restarted.offer(bb, 2000).prompt


def test_games_emotion_and_preferences(drive):
    gate, bb, buddy = drive
    assert "山里" in buddy.listen("玩个游戏", bb, "neutral", 10)
    assert "海" in buddy.listen("海边", bb, "neutral", 20)
    buddy.listen("旅行关键词", bb, "neutral", 21)
    buddy.listen("关键词大海、风筝、晴天", bb, "neutral", 22)
    diary = buddy.overview(1)["diary"]
    assert "风筝" in diary and "选了海" in diary
    buddy.listen("换一题", bb, "neutral", 25)
    buddy.listen("结束游戏", bb, "neutral", 30)
    assert not buddy.game
    buddy.listen("少说一点", bb, "neutral", 40)
    assert TripCompanion(buddy.db, "A").pace > 1
    buddy.listen("恢复默认频率", bb, "neutral", 45)
    assert buddy.pace == 1
    buddy.listen("好累", bb, "tired", 1000)
    assert not gate.can_emit_proactive("P2", 1250)
    assert gate.can_emit_proactive("P1", 1250)
    assert gate.can_emit_proactive("P2", 1901)


async def test_stable_daytime_radio_only(drive, monkeypatch):
    gate, bb, buddy = drive
    daytime = time.struct_time((2026, 1, 1, 12, 0, 0, 3, 1, 0))
    with monkeypatch.context() as patch:
        patch.setattr(time, "localtime", lambda: daytime)
        load = CognitiveLoadEstimator()
        for i in range(61):
            state, _, _ = load.push_sample(85, 30, i)
        assert load.stable_cruise and state == "medium"
        assert load.push_sample(100, 30, 62)[0] == "high"
        assert not load.stable_cruise
    buddy.listen("给我开一会儿公路电台", bb, "neutral", 1001)
    bb.cognitive_load = "medium"
    assert await gate.evaluate_once(1100) is None
    bb.stable_cruise = True
    assert not gate.can_emit_proactive("P2", 1100)
    assert (await gate.evaluate_once(1100)).trigger_type == "road_radio"
    assert not gate.awaiting_user_reply_since
    bb.cognitive_load = "high"
    assert await gate.evaluate_once(1500) is None
    buddy.listen("关闭电台", bb, "neutral", 1510)
    assert not buddy.radio


async def test_orchestrator_real_ack_and_interrupt(monkeypatch):
    app = TrailMateOrchestrator()
    app.clients = {Mock()}
    app.broadcast = AsyncMock()
    monkeypatch.setattr(app, "_sync_blackboard", lambda: {})
    app.blackboard.cognitive_load = "low"
    app.parking.tick(app.blackboard, "mock_g318")
    app.gatekeeper.last_user_active_mono = 0
    app.gatekeeper.proactivity_level = "standard_buddy"

    async def audio(*args, **kwargs):
        yield b"synthetic", "audio/wav", "mock"

    monkeypatch.setattr(app.tts, "synthesize_sentence_stream", audio)
    called = Mock()
    app.blackboard.lat = 30.055
    app.blackboard.gps_source = "mock_g318"
    item = ProactiveCandidate("P2", "travel_story", "今天的风很轻。", on_heard=called)
    await app.gatekeeper._dispatch(item, time.monotonic())
    await app._speak_task
    receipt = app._playback
    assert receipt.generated and receipt.sent == {0}
    abandoned = receipt.turn
    called.assert_not_called()
    assert await app.interrupt_speaking() is None
    app.on_sentence_ack(receipt.turn, 0, item.prompt)
    called.assert_not_called()
    await app.gatekeeper._dispatch(item, time.monotonic())
    await app._speak_task
    receipt = app._playback
    app.blackboard.lat = 30.065
    app.on_sentence_ack(receipt.turn, 0, item.prompt)
    app.on_sentence_ack(receipt.turn, 0, item.prompt)
    await asyncio.gather(*list(app._background))
    records = app.timeline.list_events(limit=100)
    assert not any(e["turn_uids"] == abandoned for e in records)
    assert [e["lat"] for e in records if e["turn_uids"] == receipt.turn] == [30.055]
    called.assert_called_once()
    assert app._playback is None
    assert not app.gatekeeper.awaiting_user_reply_since


@pytest.mark.parametrize("line,expected", [("前面有家面馆。", False), ("要不要吃面？", True)])
def test_answer_window_after_last_sentence(drive, line, expected):
    gate, _, _ = drive
    app = TrailMateOrchestrator.__new__(TrailMateOrchestrator)
    app.gatekeeper = gate
    app.blackboard = gate.blackboard
    app.asr_vad = Mock()
    app.working_memory = Mock()
    receipt = Playback(
        "mealtime_town_prompt",
        "P2",
        time.monotonic() + 90,
        asks=True,
        turn="a",
        generated=True,
        planned={0, 1},
        sent={0, 1},
    )
    app._playback = receipt
    app.on_sentence_ack("a", 0, "到镇上了。")
    assert not gate.awaiting_user_reply_since
    app.on_sentence_ack("a", 1, line)
    assert bool(gate.awaiting_user_reply_since) == expected
    assert app._playback is None
    app.working_memory.finalize_active_turn.assert_called_once()


def test_partial_proactive_memory_and_expiry(drive):
    from app.memory.working_memory import WorkingMemory

    gate, bb, buddy = drive
    wm = WorkingMemory(buddy.db, "A")
    turn = wm.begin_assistant_turn(1, require_ack=True)
    wm.add_planned_sentence(turn, "听到了。")
    wm.add_planned_sentence(turn, "没有播放。")
    wm.ack_sentence(turn, 0)
    assert wm.interrupt_active_turn()["spoken_text"] == "听到了。"
    app = TrailMateOrchestrator.__new__(TrailMateOrchestrator)
    app.blackboard, app.gatekeeper = bb, gate
    receipt = Playback("travel_story", "P2", time.monotonic() + 30)
    app._playback = receipt
    assert app._playback_allowed()
    bb.cognitive_load = "high"
    assert not app._playback_allowed()
    bb.cognitive_load = "low"
    receipt.deadline = 0
    assert not app._playback_allowed()


async def test_silent_glance_low_load_only_and_scene_expiry(drive):
    gate, bb, buddy = drive
    app = TrailMateOrchestrator.__new__(TrailMateOrchestrator)
    app.gatekeeper, app.blackboard, app.companion = gate, bb, buddy
    app.parking = Mock(suppress_chat=False)
    app.broadcast = AsyncMock()
    bb.cognitive_load = "high"
    await app._silent_glance("left")
    app.broadcast.assert_not_called()
    bb.cognitive_load = "low"
    await app._silent_glance("left")
    await app._silent_glance("right")
    app.broadcast.assert_awaited_once_with({"type": "silent_glance", "slot": "left"})
    now = time.monotonic()
    app._playback = Playback("scout_periodic_discovery", "P2", now + 60,
                             start_before=now - 1, section=bb.current_section)
    assert not app._playback_allowed()
    app._playback.start_before = now + 5
    assert app._playback_allowed()
    bb.current_section += "下一段"
    assert not app._playback_allowed()
