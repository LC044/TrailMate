import time

import pytest
from app.agent.ledger import Ledger
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import should_mount_cockpit_tools
from app.brain.rapport import companion_context
from app.memory import WorkingMemory, connect_memory_db, ensure_trip


@pytest.fixture
def road(tmp_path):
    path = tmp_path / "sim.db"
    for trip in ("A", "B"):
        ensure_trip(path, trip)
    return (
        TripCompanion(path, "A", relationship_enabled=True),
        WorkingMemory(path, "A"),
        WorldStateBlackboard(trip_id="A", gps_source="mock_g318", cognitive_load="low"),
    )


def pair(
    road,
    day,
    text="这句好笑",
    *,
    ack=True,
    interrupted=False,
    delay=4,
    source="闹钟也想赖床。",
    gap=False,
):
    buddy, wm, bb = road
    bb.trip_day = day
    rel = buddy.relationship
    now = time.monotonic()
    uid = wm.begin_assistant_turn(day, require_ack=True)
    index = wm.add_planned_sentence(uid, source)
    if ack:
        assert wm.ack_sentence(uid, index, source)
        rel.heard(uid, day, now)
    if interrupted or not ack:
        wm.add_planned_sentence(uid, "另一句。")
        wm.interrupt_active_turn()
    else:
        wm.finish_generation()
    if gap:
        wm.append_user_turn("临时插一句", day)
    user = wm.append_user_turn(text, day)
    rel.receive(user, text, bb, now + delay)
    buddy.listen(text, bb, "neutral", now + delay)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"ack": False},
        {"interrupted": True},
        {"delay": 46},
        {"delay": -1},
        {"gap": True},
        {"text": "这句好笑吗？"},
        {"text": "这句好笑，别记住"},
        {"source": "这是我的手机号1234567"},
        {"source": "前面有急弯。"},
        {"text": "这句好笑才怪"},
    ],
)
def test_no_false_learning(road, kwargs):
    for day in (1, 2):
        pair(road, day, **kwargs)
    buddy = road[0]
    assert not buddy.relationship.samples
    assert buddy.rapport.state["humor"] == 0


def test_scoped_decay_and_explicit_rules(road):
    buddy, _, bb = road
    pair(road, 1)
    pair(road, 1)
    assert not buddy.relationship.active(1)
    pair(road, 2)
    r = buddy.relationship
    assert r.active(2) == {"humor"}
    assert r.active(7) == {"humor"}
    assert not r.active(1) and not r.active(8)
    assert TripCompanion(buddy.db, "A", relationship_enabled=True).relationship.active(
        2
    ) == {"humor"}
    assert not TripCompanion(
        buddy.db, "B", relationship_enabled=True
    ).relationship.active(2)
    q = "给闹钟接个梗"
    assert r.hint(q, bb) in companion_context(buddy.rapport, q, bb, "buddy")
    assert r.hint(q, bb) not in companion_context(buddy.rapport, q, bb, "buddy", True)
    assert r.hint(q, bb) not in companion_context(
        buddy.rapport, q, bb, "buddy", conversational=False
    )
    bb.cognitive_load = "high"
    assert not r.hint(q, bb)
    bb.cognitive_load = "low"
    buddy.listen("以后别开玩笑了", bb, "neutral", time.monotonic())
    assert not r.hint(q, bb) and "梗" not in r.describe(2)


def test_privacy_and_reset(road):
    buddy, _, bb = road
    for day in (1, 2):
        pair(road, day)
    with connect_memory_db(buddy.db) as db:
        notes = db.execute(
            "SELECT body FROM companion_notes WHERE kind='relationship'"
        ).fetchall()
        assert len(notes) == 2 and all(row[0].startswith("u_") for row in notes)
    buddy.listen("忘掉我们的相处习惯", bb, "neutral", time.monotonic())
    assert not TripCompanion(
        buddy.db, "A", relationship_enabled=True
    ).relationship.samples
    pair(road, 3)
    ledger = Ledger(buddy.db)
    ledger.privacy("A", "disable", 1, 1)
    buddy.relationship.invalidate()
    for day in (4, 5):
        pair(road, day)
    assert not buddy.relationship.samples
    ledger.privacy("A", "enable", 1, 2)
    pair(road, 6)
    assert not buddy.relationship.active(6)


def test_negative_feedback_and_style_overrides(road):
    buddy, _, bb = road
    for day in (1, 2):
        pair(road, day, "谢谢你听我说", source="没赶上那班船，真可惜。")
        pair(road, day, "这样简短就很好", source="风里有水汽。")
        buddy.feedback(False)
    rel = buddy.relationship
    assert rel.active(2) == {"brief", "listen"}
    assert rel.hint("为什么天空是蓝的？", bb)
    assert not rel.hint("详细解释一下为什么天空是蓝的？", bb)
    assert rel.hint("今天又白跑一趟", bb)
    assert not rel.hint("今天白跑了，怎么办", bb)
    buddy.listen("以后可以给建议", bb, "neutral", time.monotonic())
    assert not rel.hint("今天又白跑一趟", bb)
    buddy.listen("别再提那班船了", bb, "neutral", time.monotonic())
    assert rel.active(2) == {"brief"}


def test_condensation_is_not_a_weather_request():
    for q in ("为什么车窗会起雾？", "眼镜为什么容易起雾"):
        assert not should_mount_cockpit_tools(q)
    for q in ("前面起雾了吗", "为什么车窗会起雾，帮我查下天气", "现在起雾了怎么办"):
        assert should_mount_cockpit_tools(q)


def test_advice_request_overrides_history(road):
    from app.brain.conversation import style_for_turn, voice_cue

    buddy, _, bb = road
    for d in (1, 2):
        pair(road, d, "谢谢你听我说")
    q = "今天好失望，能给我一点建议吗？"
    buddy.listen(q, bb, "neutral", time.monotonic())
    assert voice_cue(q) == "求建议"
    assert buddy.rapport.presence.current() == "care"
    assert not buddy.relationship.hint(q, bb)
    assert "分开看" in style_for_turn(q, [])
    assert "不提建议" not in companion_context(buddy.rapport, q, bb, "buddy")
    for negative in (
        "今天好失望，别给我建议",
        "不用给我建议，听我说就好",
        "我说过不要给我建议。",
        "她想听你的建议",
    ):
        assert voice_cue(negative) != "求建议"


def test_missing_assistant_source_disables_inference(road):
    buddy, _, _ = road
    for day in (1, 2):
        pair(road, day)
    with connect_memory_db(buddy.db) as db:
        db.execute(
            "DELETE FROM dialogue_turns WHERE trip_id='A' AND role='assistant' AND trip_day=2"
        )
    buddy.relationship.refresh()
    assert not buddy.relationship.active(2)


def test_no_partial_receipt_or_invented_destination(road):
    from app.brain.conversation import check_short_reply

    buddy, wm, bb = road
    now = time.monotonic()
    uid = wm.begin_assistant_turn(1, require_ack=True)
    index = wm.add_planned_sentence(uid, "小闹钟也赖床。")
    wm.add_planned_sentence(uid, "还在睡呢。")
    assert wm.ack_sentence(uid, index)
    buddy.relationship.heard(uid, 1, now)
    user = wm.append_user_turn("这句好笑", 1)
    buddy.relationship.receive(user, "这句好笑", bb, now + 1)
    assert not buddy.relationship.samples
    q = "演出取消了，能给我点建议吗？"
    assert "书店" not in check_short_reply(q, "去附近那家你喜欢的书店。", [])
    assert "这个角度" not in check_short_reply(q, "允许自己失望，只陈述这个角度。", [])


def test_selective_revocation_across_trips(road):
    buddy, _, bb = road
    for d in (1, 3):
        pair(road, d, "这样简短就很好", source="光线在水滴内折射。")
        pair(road, d)
    assert buddy.relationship.evidence(3) == {"brief": [1, 3], "humor": [1, 3]}
    now = time.monotonic()
    assert "第1天和第3天" in buddy.listen("你觉得咱们有默契吗？", bb, "neutral", now)
    assert buddy.relationship.hint("为什么会有彩虹？", bb)
    assert not buddy.relationship.hint("展开讲讲为什么会有彩虹？", bb)
    assert "本轮明确要求展开" in companion_context(
        buddy.rapport, "展开讲讲为什么会有彩虹？", bb, "buddy"
    )
    assert not buddy.relationship.detail_request("不用详细解释了", bb)
    assert buddy.relationship.hint("为什么会有彩虹？", bb)
    buddy.listen("以后不用总说重点了", bb, "neutral", now + 1)
    after = TripCompanion(buddy.db, "A", relationship_enabled=True)
    assert after.relationship.active(4) == {"humor"}
    assert not after.relationship.hint("为什么会有彩虹？", bb)
    assert "玩笑" in after.relationship.describe(4)
    assert not TripCompanion(
        buddy.db, "B", relationship_enabled=True
    ).relationship.active(4)
    assert not after.relationship.active(8)
