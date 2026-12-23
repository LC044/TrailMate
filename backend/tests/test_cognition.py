"""Mock G318 scenarios with synthetic monotonic time, isolated SQLite and Web Audio receipts."""

import asyncio
import os
from unittest.mock import AsyncMock, Mock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.cognition import Cognition, parse_choice, ranking_prompt
from app.brain.cognition_demo import replay_cognition
from app.brain.companion import TripCompanion
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.playback import Playback
from app.brain.slow_brain import SlowBrain
from app.config import settings
from app.memory import MemoryRecallEngine, connect_memory_db, ensure_trip


@pytest.fixture
def drive(tmp_path):
    db = tmp_path / "drive.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    bb = WorldStateBlackboard(
        trip_id="A",
        trip_day=2,
        speed_kmh=50,
        gps_source="mock_g318",
        cognitive_load="low",
        local_time_str="12:00",
        network_tier="L3",
        silence_min=1,
        daylight_window={"solar": {"now_hhmm": "12:00"}},
        ahead_milestones=[
            {"id": 5, "name": "雪山观景台", "category": "viewpoint", "direct_dist_km": 4, "altitude_m": 1000},
            {"id": 6, "name": "测试镇", "category": "town", "direct_dist_km": 9, "altitude_m": 1000},
        ],
    )
    gate = AttentionGatekeeper(settings, bb, Mock(db_path=db), Mock(), AsyncMock(return_value=False))
    gate.mark_user_active(1000)
    gate._departed_days.add(("A", 2))
    gate.companion = buddy
    gate.cognition = Cognition(buddy, 90)
    return gate, bb, gate.cognition


def test_isolated_preview():
    lines = [s["line"] for s in replay_cognition()]
    assert [w in line for w, line in zip(("安静", "没睡好", "雪山", "清淡"), lines, strict=True)] == [True] * 4


def test_prepared_followup_requires_ack_and_fresh_location(drive):
    _, bb, engine = drive
    engine.observe("我想去看雪山", 1, "u", 10)
    offer = engine.select(bb, 20)
    assert engine.prepared_reply("好", bb, 20) is None
    engine.confirm(offer, 21)
    assert "雪山观景台" in engine.prepared_reply("好", bb, 22)
    assert engine.prepared_reply("帮我拍照", bb, 23) is None
    bb.ahead_milestones.pop(0)
    assert "雪山观景台" not in engine.prepared_reply("好", bb, 24)
    assert engine.prepared_reply("好", bb, 70) is None


def test_daylight_requires_current_solar_data_and_no_existing_warning(drive):
    _, bb, engine = drive
    engine.observe("我不喜欢走夜路", 1, "u", 10)
    bb.local_time_str = "17:30"
    solar = bb.daylight_window["solar"]
    solar["remaining_to_dark_min"] = 100
    assert not engine.select(bb, 11)
    solar["now_hhmm"] = "17:30"
    bb.daylight_window["should_voice_warn"] = True
    assert not engine.select(bb, 12)
    bb.daylight_window["should_voice_warn"] = False
    offer = engine.select(bb, 13)
    assert offer.topic == "daylight"
    engine.confirm(offer, 14)
    assert "测试镇" in engine.prepared_reply("好", bb, 15)
    solar["remaining_to_dark_min"] = 45
    assert "测试镇" not in engine.prepared_reply("好", bb, 16)


async def test_weather_scoped_to_trip_node_and_expiry(drive):
    gate, bb, _ = drive
    recall = MemoryRecallEngine(gate.companion.db, "A")
    node = bb.ahead_milestones[0]
    recall.set_prefetch_cache(recall.ahead_key(node), node["name"], "晴", 5)
    slow = SlowBrain(settings, bb, Mock(), Mock(), Mock(), recall, AsyncMock())
    assert "晴" in await slow.prefetch_ahead_intel()
    assert not MemoryRecallEngine(gate.companion.db, "B").get_active_prefetch_brief([node])
    assert not recall.get_active_prefetch_brief([{**node, "lat": 34.5}])
    recall.set_prefetch_cache(recall.ahead_key(node), node["name"], "雪", 0)
    assert not await slow.prefetch_ahead_intel()
    assert not bb.prefetched_brief


async def test_offline_does_not_call_cloud(drive):
    _, bb, _ = drive
    router = Mock()
    slow = SlowBrain(settings, bb, Mock(), Mock(), Mock(), Mock(), AsyncMock(side_effect=TimeoutError()), router)
    for tier in ("L2", "L3"):
        bb.network_tier = tier
        assert await slow._rank_offers("test") == ""
    router.resolve_cloud_endpoint.assert_not_called()


def test_cross_day_completion_and_reset(drive):
    gate, bb, engine = drive
    engine.observe("我这次想拍雪山", 1, "turn", 10)
    engine = Cognition(gate.companion, 90)
    assert engine.select(bb, 20).topic == "snow"
    assert not Cognition(TripCompanion(gate.companion.db, "B"), 90).items
    engine.observe("今天终于拍到了雪山", 2, "done", 30)
    assert engine.items["snow"]["status"] == "resolved"
    assert not engine.select(bb, 31)
    engine.observe("我想看雪山", 2, "again", 32)
    bb.trip_id = "B"
    assert not engine.select(bb, 33)


async def test_real_switch_cancels_inflight_model_and_stale_receipt(drive):
    gate, bb, _ = drive
    slow = SlowBrain(settings, bb, Mock(), Mock(), Mock(), Mock(), AsyncMock())
    old = slow.bind_companion(gate.companion)
    old.observe("我想拍雪山，我喜欢清淡", 2, "u", 100)
    old.infer = lambda _: asyncio.sleep(120)
    assert old.select(bb, 101) is None
    pending = old.pending
    await asyncio.sleep(0)
    new = slow.bind_companion(TripCompanion(gate.companion.db, "B"))
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert new.items == {}
    gate.cognition = old
    old.infer = None
    receipt = Playback("cognition_offer", "P2", 1200, turn="old", sent={0})
    gate.on_dispatch.return_value = receipt
    assert (await gate.evaluate_once(1060)).trigger_type == "cognition_offer"
    gate.cognition = new
    receipt.acknowledge("old", 0)
    assert not old.heard and not new.heard


def test_interest_excludes_negation_and_explicit_commands(drive):
    _, bb, engine = drive
    for text in ["我不想看雪山", "我不喜欢清淡", "提醒我想办法拍雪山", "你喜欢清淡吗？"]:
        engine.observe(text, 2, "u", 1)
    assert not engine.items
    engine.observe("我想看雪山", 2, "u2", 2)
    bb.ahead_milestones[0]["direct_dist_km"] = None
    assert not engine.select(bb, 3)


def test_expiry_gps_prohibition_and_recheck(drive):
    _, bb, engine = drive
    engine.observe("我想看到日照金山", 1, "u", 10)
    offer = engine.select(bb, 20)
    bb.no_photo_zone = True
    assert not engine.valid(offer, bb, 21)
    bb.no_photo_zone = False
    bb.ahead_milestones[0]["driving_tips"] = "禁止拍照"
    assert not engine.select(bb, 22)
    bb.ahead_milestones[0]["driving_tips"] = ""
    bb.gps_source = "waiting"
    assert not engine.select(bb, 23)
    bb.gps_source = "mock_g318"
    bb.off_route = True
    assert not engine.select(bb, 24)
    bb.off_route = False
    assert engine.select(bb, 25)
    assert not engine.select(bb, 625)
    assert not engine.select(bb, 626)
    bb.trip_day = 3
    assert engine.select(bb, 627)
    bb.ahead_milestones.pop(0)
    assert not engine.select(bb, 628)


async def test_gate_ack_feedback_and_reopen(drive):
    gate, bb, engine = drive
    engine.observe("我昨晚没睡好", 1, "s", 995)
    bb.continuous_driving_min = 70
    bb.cognitive_load = "high"
    assert await gate.evaluate_once(1040) is None
    bb.cognitive_load = "low"
    gate.proactivity_level = "quiet_guard"
    assert await gate.evaluate_once(1050) is None
    gate.proactivity_level = "standard_buddy"
    gate.parking = Mock(suppress_chat=True, sleeping=False)
    gate.parking.consume_event.return_value = None
    gate.parking.next_event.return_value = None
    assert await gate.evaluate_once(1060) is None
    gate.parking = None
    cand = await gate.evaluate_once(1070)
    assert cand.priority == "P2" and cand.trigger_type == "cognition_offer"
    assert not engine.heard
    receipt = Playback("cognition_offer", "P2", 1200, turn="t", sent={0})
    gate.on_dispatch.return_value = receipt
    await gate.evaluate_once(1080)
    assert not receipt.acknowledge("old", 0) and not engine.heard
    assert receipt.acknowledge("t", 0) and engine.heard
    assert not engine.select(bb, 2000)
    engine.observe("以后别再提休息了", 2, "m", 1090)
    assert engine.items["rest"]["status"] == "muted"
    engine.observe("恢复休息提醒", 2, "r", 1100)
    assert engine.items["rest"]["status"] == "watching"
    bb.trip_day = 4
    assert not engine.select(bb, 2100)


async def test_meal_dedup_and_refusal(drive):
    gate, bb, engine = drive
    engine.observe("我喜欢清淡点的", 1, "u", 10)
    gate.on_dispatch.return_value = True
    cand = await gate.evaluate_once(1040)
    assert "清淡" in cand.prompt and "A:D2:lunch" in gate._meal_prompted_slots
    assert not Cognition(gate.companion, 90).select(bb, 1100)
    engine.observe("不用了", 2, "v", 1055)
    assert engine.items["meal"]["status"] == "dismissed"
    assert not engine.select(bb, 2000)


@pytest.mark.parametrize("raw", ['{"choice":true}', '{"choice":3}', '{"choice":1,"tool":"reroute"}', "[]", "bad"])
def test_untrusted_model(raw):
    with pytest.raises(ValueError):
        parse_choice(raw, 2)


@pytest.mark.parametrize(
    "result,expected",
    [('{"choice":2}', "meal"), ('{"choice":0}', None), ('{"choice":99}', "snow"), (TimeoutError(), "snow")],
)
async def test_rank_once_and_fallback(drive, result, expected):
    _, bb, engine = drive
    engine.observe("我喜欢清淡一点，我想看雪山", 1, "u", 20)
    engine.infer = AsyncMock(side_effect=[result])
    assert engine.select(bb, 100) is None
    await engine.pending
    offer = engine.select(bb, 110)
    assert (offer.topic if offer else None) == expected
    engine.select(bb, 200)
    engine.infer.assert_awaited_once()
    assert "测试镇" not in engine.infer.await_args.args[0]


async def test_cancel_and_budget(drive):
    _, bb, engine = drive
    engine.observe("我喜欢清淡，我想看雪山", 1, "u", 20)
    engine.infer = lambda _: asyncio.sleep(120)
    assert not engine.select(bb, 100)
    task = engine.pending
    await asyncio.sleep(0)
    engine.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert engine.select(bb, 105).topic == "snow"
    assert len(engine.calls) == 1


def test_db_busy_retries_instead_of_waiting(drive):
    gate, bb, engine = drive
    with connect_memory_db(gate.companion.db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        engine.observe("我想看雪山", 1, "u", 10)
        assert engine.dirty
    assert engine.select(bb, 100) and not engine.dirty
    assert Cognition(gate.companion, 90).items == engine.items


@pytest.mark.skipif(not os.getenv("TRAILMATE_TEST_QWEN"), reason="optional local Ollama smoke test")
async def test_offline_model_route(drive):
    _, bb, _ = drive
    model = os.environ["TRAILMATE_TEST_QWEN"]
    cfg = settings.model_copy(update={"ollama_model": model, "ollama_text_model": model})
    slow = SlowBrain(cfg, bb, Mock(), Mock(), Mock(), Mock(), AsyncMock(return_value=model))
    raw = await slow._rank_offers(ranking_prompt(["meal", "rest"]))
    assert parse_choice(raw, 2) == 2
