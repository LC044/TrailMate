"""Exercise the actual P2 scheduler against a private trip, including playback boundaries."""
import os
import time
from unittest.mock import AsyncMock, Mock

import pytest

from app.blackboard.world_state import CognitiveLoadEstimator, WorldStateBlackboard
from app.brain.cognition import Cognition
from app.brain.companion import TripCompanion
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.playback import Playback, when_heard
from app.config import settings
from app.memory import ensure_trip
from app.sensors.gps_service import GPSService


@pytest.fixture
def drive(tmp_path):
    db = tmp_path / "drive.db"
    ensure_trip(db, "A")
    bb = WorldStateBlackboard(trip_id="A", trip_day=1, speed_kmh=44, cognitive_load="low",
                              local_time_str="10:30", current_section="河谷")
    recall = Mock()
    recall.recall_for_turn.return_value = {}
    gate = AttentionGatekeeper(settings, bb, Mock(db_path=db), recall, AsyncMock(return_value=None))
    gate.roadbook.get_route_context.return_value = {}
    gate.companion = TripCompanion(db, "A")
    gate.mark_user_active(1000)
    return gate, bb, gate.companion


async def test_highway_replay_and_exit(drive):
    gate, bb, buddy = drive
    gps = GPSService(run_mode="mock_g318")
    gps.set_simulation("highway", 8)
    def tick(second):
        gps.step_simulation_once()
        bb.update_from_sensors(telemetry=gps.hud_telemetry(), route_ctx={}, climb_30m=0,
                               network_tier="L1", rtt_ms=0, quiet_remaining_min=0,
                               last_user_active_mono=1000, now_mono=1000+second)
    for i in range(60):
        tick(i)
        assert not bb.stable_cruise
    tick(60)
    assert bb.stable_cruise and bb.local_time_str == "10:30"
    assert not gate.can_emit_proactive("P2", 1060)
    gate.on_dispatch.return_value = False
    line = await gate.evaluate_once(1060)
    assert line.trigger_type == "cruise_aside" and len(line.prompt) <= 26 and "？" not in line.prompt
    assert not buddy.get(1, "setting", "cruise")
    gate.on_dispatch.return_value = None
    assert (await gate.evaluate_once(1070)).prompt == line.prompt
    assert buddy.get(1, "setting", "cruise") == "1"
    assert await gate.evaluate_once(1210) is None
    for i in range(61, 149):
        tick(i)
    assert not gate.load_allows("cruise_aside")


@pytest.mark.parametrize("speed,angle,night,gap", [(100, 0, True, 1), (111, 0, False, 1),
                                                    (65, 0, False, 1), (100, 35, False, 1),
                                                    (100, 0, False, 5)])
def test_cruise_revoked(speed, angle, night, gap):
    load = CognitiveLoadEstimator()
    for t in range(61):
        load.push_sample(100, 0, t, night=False)
    assert load.stable_cruise
    load.push_sample(speed, angle, 60+gap, night=night)
    assert not load.stable_cruise


async def test_input_preempts_and_task_survives_reset(drive):
    gate, bb, buddy = drive
    await gate.start()
    try:
        task = gate._task
        gate.reset_session()
        assert gate._running and gate._task is task
        gate.last_user_active_mono = 0
        gate.voice_onset()
        assert not gate.can_emit_proactive("P1") and not gate.can_emit_proactive("P2")
        assert gate.can_emit_proactive("P0")
        gate._speaking_until = 0
        gate.input_busy = lambda: True
        assert not gate.can_emit_proactive("P2")
        gate.interrupted(1000)
        gate.interrupted(1100)
        assert buddy.rest_until == 1700
    finally:
        await gate.stop()


def test_silence_is_temporary_and_not_dislike(drive, monkeypatch):
    gate, bb, buddy = drive
    buddy.save(0, "setting", "affinity", "-3")
    assert TripCompanion(buddy.db, "A").pace == 1
    gate.record_external_proactive("P2", 1000, True)
    bb.cognitive_load = "high"
    assert not gate.refresh_unanswered_backoff(1050)
    bb.cognitive_load = "low"
    gate.record_external_proactive("P2", 1100, True)
    assert gate.refresh_unanswered_backoff(1146) == 1
    assert not buddy.topic_scores
    monkeypatch.setattr(time, "time", lambda: buddy.feedback_at+1801)
    assert buddy.pace == 1 and not gate.refresh_unanswered_backoff(3000)


async def test_personal_interest_after_speech_only(drive):
    gate, bb, buddy = drive
    item = await gate.evaluate_once(2000)
    assert item.topic
    gate.mark_user_active(2004, "然后呢")
    assert TripCompanion(buddy.db, "A").topic_scores[item.topic] == 1
    gate.initiative.heard(item, 2020)
    gate.mark_user_active(2022, "嗯")
    assert buddy.topic_scores[item.topic] == 1
    gate.initiative.heard(item, 2040)
    gate.mark_user_active(2041, "我不想聊这个")
    assert buddy.topic_scores[item.topic] == -1
    ensure_trip(buddy.db, "B")
    assert not TripCompanion(buddy.db, "B").topic_scores


async def test_rank_scene_vs_meal_and_ack(drive):
    gate, bb, buddy = drive
    bb.local_time_str = "12:00"
    bb.ahead_milestones = [dict(category="town", name="小镇", direct_dist_km=10)]
    heard = Mock()
    stub = gate.queue_scene("scout_periodic_discovery", "蓝天白云", 1998)
    when_heard(stub, heard)
    receipt = Playback("scout_periodic_discovery", "P2", 2100, turn="a", sent={0})
    gate.on_dispatch.return_value = receipt
    choice = await gate.evaluate_once(2000)
    assert choice.trigger_type == receipt.kind
    assert len(gate.diagnostics()["ranking"]) == 3
    assert not gate._meal_prompted_slots
    assert not heard.called
    assert receipt.acknowledge("a", 0)
    heard.assert_called_once()
    assert not receipt.acknowledge("a", 0)


async def test_expired_scene_not_replayed(drive):
    gate, bb, buddy = drive
    bb.continuous_driving_min = 10
    gate.queue_scene("scout_tunnel_exit", "出隧道", 1040)
    assert await gate.evaluate_once(1065) is None
    assert not gate.initiative.visual


async def test_merge_wish_with_live_observation(drive):
    gate, bb, buddy = drive
    gate.cognition = Cognition(buddy, 90)
    gate.cognition.observe("我想看雪山", 1, "a", 1010)
    bb.trip_day = 2
    bb.ahead_milestones = [dict(category="viewpoint", name="雪山观景点", direct_dist_km=8)]
    gate.queue_scene("scout_periodic_discovery", "亲眼看到：『近处雪山』", 1099)
    choice = await gate.evaluate_once(1100)
    assert choice.topic == "snow" and "想看雪山" in choice.prompt
    assert gate.cognition.items["snow"]["status"] == "watching"


def test_fulfilled_thread_across_days(drive):
    gate, bb, buddy = drive
    buddy.listen("我想看到彩虹", bb, "neutral", 1000)
    bb.trip_day = 3
    buddy.listen("我没看到彩虹", bb, "neutral", 1100)
    assert "如愿" not in buddy.offer(bb, 1200).prompt
    buddy.listen("我终于看到彩虹了", bb, "neutral", 1300)
    bb.trip_day = 4
    line = TripCompanion(buddy.db, "A").offer(bb, 1400)
    assert "第1天" in line.prompt and "第3天" in line.prompt and "彩虹" in line.prompt
    line.on_heard()
    assert not buddy.offer(bb, 1500)


def test_album_uses_distinct_photos_and_respects_mute(drive, monkeypatch):
    gate, bb, buddy = drive
    bb.trip_day = 4
    photos = [dict(id=i, title="视觉发现 · 湖泊", photo_path=path) for i, path in enumerate(["a", "b", "b"])]
    monkeypatch.setattr(buddy, "events", lambda day: photos)
    assert not buddy.offer(bb, 1001)
    photos.append(dict(id=3, title="公路", photo_path="c"))
    item = buddy.offer(bb, 1002)
    assert "3张" in item.prompt and "湖泊" in item.prompt and "2张" in item.prompt
    buddy.rapport.state["muted"].append("湖泊")
    assert not buddy.offer(bb, 1003)


def test_restore_interest(drive):
    gate, bb, buddy = drive
    buddy.learn("音乐", -2)
    assert buddy.listen("重置聊天兴趣", bb, "neutral", 1200)
    assert not TripCompanion(buddy.db, "A").topic_scores


@pytest.mark.skipif(not os.getenv("TRAILMATE_EVAL_MODEL"), reason="Local Ollama dialogue evaluation")
async def test_real_icebreaks(drive):
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint
    from app.brain.conversation import INVITE

    gate, bb, buddy = drive
    model = os.environ["TRAILMATE_EVAL_MODEL"]
    router = Mock()
    router.resolve_cloud_endpoint.return_value = None
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "http://127.0.0.1:11434/v1", "ollama", model, "test", True, True, True, 60
    )
    brain = FastBrain(None, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = model
    lines = []
    generated = 0
    try:
        for i in range(4):
            item = buddy.icebreak(1, 2000+i*1200, 0, [])
            chunks = [part async for part in brain.stream_reply(item.prompt, bb, [], {"rapport": buddy.rapport})]
            assert chunks and all(model in provider or provider == "local_opening" for _, provider in chunks)
            generated += int(model in chunks[0][1])
            line = "".join(s for s, _ in chunks)
            print(chunks[0][1], item.topic, line, flush=True)
            assert line and line not in lines and "【" not in line
            if not item.prompt.endswith(INVITE):
                assert "？" not in line and "?" not in line
            lines.append(line)
            item.on_heard()
        assert generated >= 2
    finally:
        await brain.stop()


def test_delivery_constraints_and_local_alternatives():
    from app.brain.conversation import ASIDE, INVITE, OPENING, TOPICS, natural_opening, offline_opening
    for _, first, *_ in TOPICS:
        prompt = OPENING + first + "。" + ASIDE
        line = offline_opening(prompt)
        assert line and "？" not in line and len(line) < 48
        assert not natural_opening(prompt, "题材是" + first)
        assert not natural_opening(prompt, first + "，你呢？")
    assert offline_opening(OPENING + TOPICS[0][1] + "。" + INVITE).endswith("？")
    assert not offline_opening(OPENING + "一段私人记忆" + ASIDE)


async def test_driver_objection_and_unrelated_scene(drive):
    gate, bb, buddy = drive
    gate.cognition = Cognition(buddy, 90)
    gate.cognition.observe("我想看雪山", 1, "a", 1010)
    bb.trip_day = 2
    bb.ahead_milestones = [dict(category="viewpoint", name="雪山观景点", direct_dist_km=8)]
    gate.queue_scene("scout_periodic_discovery", "在雪山镇附近，亲眼看到：『湖泊』", 1099)
    result = await gate.evaluate_once(1100)
    assert "自然接上" not in result.prompt
    gate.voice_onset()
    assert gate.initiative.visual is None


async def test_cruise_no_continuation_after_speed_drop(drive):
    gate, bb, buddy = drive
    bb.cognitive_load = "medium"
    bb.speed_kmh = 100
    bb.stable_cruise = True
    assert gate.load_allows("cruise_aside")
    bb.cognitive_load = "low"
    bb.speed_kmh = 40
    bb.stable_cruise = False
    assert not gate.load_allows("cruise_aside")
    gate.quiet_listeners.add("tablet")
    gate.reset_session()
    gate.last_user_active_mono = 0
    assert not gate.can_emit_proactive("P2")


async def test_empty_local_reply_retries_without_replaying_tools(drive, monkeypatch):
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint

    gate, bb, buddy = drive
    router = Mock()
    router.resolve_cloud_endpoint.return_value = None
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "http://127.0.0.1:11434/v1", "ollama", "qwen3.5:4b", "test", True, True, True, 60
    )
    brain = FastBrain(None, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:4b"
    calls = []

    async def empty_then_reply(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            yield "真替你可惜。"

    monkeypatch.setattr(brain, "_stream_openai_compatible", empty_then_reply)
    try:
        replies = [s async for s, _ in brain.stream_reply("照片全糊了", bb, [], {})]
        assert replies == ["真替你可惜。"]
        assert len(calls) == 2 and all(not c["enable_tools"] for c in calls)
    finally:
        await brain.stop()


async def test_follow_up_is_evidence_bound_and_committed_once(drive):
    gate, bb, buddy = drive
    buddy.listen("第一次自驾的故事还没说完", bb, "neutral", 1000)
    await buddy.returns.prepare(bb, 1100)
    assert not buddy.returns.pick(bb, 1100, False)
    gate.on_dispatch.return_value = False
    item = await gate.evaluate_once(1400)
    assert item.trigger_type == "conversation_return" and "第一次自驾" in item.prompt
    assert not buddy.get(1, "conversation_used", "第一次自驾")
    gate.on_dispatch.return_value = None
    assert (await gate.evaluate_once(1410)).prompt == item.prompt
    assert gate.awaiting_user_reply_since == 1410
    assert not buddy.returns.pick(bb, 1500, True)
    assert not await gate.evaluate_once(1540)


async def test_rolling_trip_memory_replay(drive):
    gate, bb, buddy = drive
    bb.current_section = "山谷"
    for day in range(1, 8):
        bb.trip_day = day
        buddy = TripCompanion(buddy.db, "A")
        gate.companion = buddy
        start = day * 86400
        gate.mark_user_active(start)
        if day == 1:
            buddy.listen("很喜欢那条古街", bb, "neutral", start)
        if day >= 3:
            bb.current_section = "沿河古街"
        await buddy.returns.prepare(bb, start + 100)
        item = await gate.evaluate_once(start + 450)
        if day in (1, 3):
            if day == 1:
                assert item and "古街" in item.prompt
                buddy.listen("想去逛逛那家博物馆", bb, "neutral", start + 500)
            else:
                bb.current_section = "市博物馆"
                await buddy.returns.prepare(bb, start + 600)
                assert "博物馆" in buddy.returns.pick(bb, start + 601, True)[2]
                buddy.returns.heard(day, "博物馆")
        else:
            assert not item or item.trigger_type != "conversation_return"
        assert not buddy.returns.pick(bb, start + 3600, True)


async def test_return_plan_revoke_expire_and_local_generation(drive):
    gate, bb, buddy = drive
    buddy.listen("昨天的藏餐真好吃", bb, "neutral", 1000)
    rank = AsyncMock(return_value=("1|藏餐里的香料很有意思", False))
    await buddy.returns.prepare(bb, 1100, rank)
    assert rank.call_args.kwargs["local_only"]
    assert "昨天" not in rank.call_args.args[0]
    assert buddy.returns.pick(bb, 1200, False)[3] == "藏餐里的香料很有意思。"
    assert not buddy.returns.pick(bb, 3800, True)
    buddy.listen("别再聊藏餐了", bb, "neutral", 3900)
    bb.trip_day = 2
    bb.current_section = "藏餐馆"
    await buddy.returns.prepare(bb, 5000)
    assert not buddy.returns.pick(bb, 5001, True)


def test_recent_speech_budget_and_dynamic_rhythm(drive):
    gate, bb, buddy = drive
    gate.initiative.airtime.append((1020, 42))
    assert not gate.can_emit_proactive("P2", 1100)
    assert gate.can_emit_proactive("P1", 1100)
    assert gate.can_emit_proactive("P2", 1621)
    for now in range(1700, 1703):
        gate.mark_user_active(now, "我喜欢旅行的故事")
    assert gate.cooldown_at(1710) < 15
    gate.initiative.response = ("聊天", 1750)
    gate.mark_user_active(1751, "嗯")
    assert gate.cooldown_at(1753) > 15
    assert gate.cooldown_at(4000) == 15


async def test_live_scene_age_and_wakeup(drive):
    gate, bb, buddy = drive
    kind = "scout_periodic_discovery"
    assert not gate.queue_scene(kind, "彩虹", 1450, captured=1440, lifetime=8)
    assert gate.queue_scene(kind, "彩虹", 1450, captured=1448, lifetime=8)
    assert gate._scene_ready.is_set()
    gate.on_dispatch.return_value = Playback(kind, "P2", 1600)
    assert (await gate.evaluate_once(1451)).trigger_type == kind
    assert gate.on_dispatch.return_value.start_before == 1456


async def test_scenic_sharing_restarts_silence_and_never_replays(drive):
    gate, bb, buddy = drive
    bb.continuous_driving_min = 15
    gate.queue_scene("scout_periodic_discovery", "山谷", 1790)
    assert (await gate.evaluate_once(1790)).trigger_type == "scout_periodic_discovery"
    assert await gate.evaluate_once(1900) is None
    assert (await gate.evaluate_once(2690)).trigger_type == "silence_p2_icebreak"


async def test_prepared_cruise_and_withdrawal_during_generation(drive):
    gate, bb, buddy = drive
    buddy.listen("我很喜欢老歌", bb, "neutral", 1000)
    await buddy.returns.prepare(bb, 1100, AsyncMock(return_value=("1|老歌听久了也不会腻", False)))
    bb.cognitive_load = "medium"
    bb.stable_cruise = True
    bb.speed_kmh = 85
    item = await gate.evaluate_once(1610)
    assert item.trigger_type == "cruise_aside" and item.prompt == "老歌听久了也不会腻。"

    async def revoked(*args, **kwargs):
        buddy.listen("不想聊藏餐", bb, "neutral", 2300)
        return "1|藏餐里的香料很有意思", False

    buddy.listen("我真的喜欢藏餐", bb, "neutral", 2250)
    await buddy.returns.prepare(bb, 2290, revoked)
    assert not buddy.returns.pick(bb, 2400, True)


@pytest.mark.skipif(not os.getenv("TRAILMATE_TEST_QWEN"), reason="local Ollama candidate generation")
async def test_local_draft(drive):
    from app.brain.slow_brain import SlowBrain
    gate, bb, buddy = drive
    model = os.environ["TRAILMATE_TEST_QWEN"]
    slow = SlowBrain(settings, bb, Mock(), Mock(), Mock(), Mock(), AsyncMock(return_value=model))
    buddy.listen("昨天的藏餐真好吃", bb, "neutral", 1000)
    rank = AsyncMock(wraps=slow._complete_background_task)
    await buddy.returns.prepare(bb, 1100, rank)
    rank.assert_awaited_once()
    assert buddy.returns.pick(bb, 1200, False)
    if buddy.returns.draft:
        assert "藏餐" in buddy.returns.draft[1] and len(buddy.returns.draft[1]) <= 23


@pytest.mark.parametrize("bad", ["1|老歌响起请立即变道", "1|今天天气真的很好", "2|老歌听久了也不会腻"])
async def test_reject_invalid_draft_and_keep_offline_line(drive, bad):
    _, bb, buddy = drive
    buddy.listen("我喜欢听老歌", bb, "neutral", 1000)
    await buddy.returns.prepare(bb, 1100, AsyncMock(return_value=(bad, False)))
    assert not buddy.returns.draft
    assert "有些歌" in buddy.returns.pick(bb, 1200, False)[3]


async def test_week_on_the_road_without_replies(drive):
    gate, bb, buddy = drive
    for day in range(1, 8):
        start = day * 86400
        gate.reset_session()
        gate.companion = TripCompanion(buddy.db, "A")
        bb.trip_day = day
        gate.mark_user_active(start)
        episodes = []
        for second in range(0, 3600, 30):
            now = start + second
            bb.continuous_driving_min = second / 60
            bb.cognitive_load = "high" if 600 <= second < 1200 else "low"
            if second == 1350:
                assert not gate.queue_scene("scout_periodic_discovery", "山谷", now)
            if second == 1650:
                assert gate.queue_scene("scout_periodic_discovery", "晚霞", now)
            item = await gate.evaluate_once(now)
            if item:
                assert bb.cognitive_load == "low"
                if item.trigger_type == "silence_p2_icebreak" and episodes:
                    assert second - episodes[-1] >= 900
                episodes.append(second)
        assert 1350 not in episodes and 1650 in episodes


async def test_agent_notice_obeys_gate_and_receipt(drive):
    gate, bb, _ = drive
    heard = Mock()
    gate.agent_notice = AsyncMock(return_value=("攻略分析已整理好。", heard))
    gate.quiet_until_mono = 2010
    assert await gate.evaluate_once(2000) is None
    gate.agent_notice.assert_not_called()
    receipt = Playback("agent_result", "P2", 2100, turn="notice", sent={0})
    gate.on_dispatch.return_value = receipt
    choice = await gate.evaluate_once(2020)
    assert choice.trigger_type == receipt.kind
    assert not receipt.asks and not heard.called
    assert not receipt.acknowledge("other", 0)
    assert receipt.acknowledge("notice", 0)
    heard.assert_called_once()
