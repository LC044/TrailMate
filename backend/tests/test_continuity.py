"""Shadow-backed continuity uses only verified, still permitted driver turns."""

from time import monotonic

import pytest
from app.agent.ledger import Ledger
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.continuity import EMPTY
from app.brain.neko_shadow import save
from app.memory import WorkingMemory, connect_memory_db, ensure_trip

ASK = "还记得我昨天想做什么吗？"
WIN = "我今天终于拍到日出了！"


@pytest.fixture
def road(tmp_path):
    db = tmp_path / "trip.db"
    ensure_trip(db, "a")
    wm = WorkingMemory(db, "a")
    buddy = TripCompanion(db, "a")
    bb = WorldStateBlackboard(
        trip_id="a", trip_day=2, cognitive_load="low", network_tier="L3"
    )

    def add(text, day=1, kind="event"):
        uid = wm.append_user_turn(text, day)
        with connect_memory_db(db) as conn:
            key = conn.execute(
                "SELECT id FROM dialogue_turns WHERE turn_uid=?", (uid,)
            ).fetchone()[0]
            save(conn, "a", {"version": [1, 1], "cursor": key, "items": [[key, kind]]})

    def say(line, persona="buddy", emotion="neutral"):
        wm.append_user_turn(line, bb.trip_day)
        return buddy.listen(line, bb, emotion, monotonic(), continuity_persona=persona)

    return buddy, bb, add, say


def test_disabled_and_unreviewed(road):
    buddy, _, add, say = road
    add("我明天想拍日出。")
    assert not say(ASK)
    buddy.continuity_enabled = True
    assert "日出" in say(ASK)
    assert "不再" in say("忘掉这件事")
    assert say(ASK) == EMPTY


@pytest.mark.parametrize(
    "reason", ["high", "quiet", "tired", "custom", "other", "care", "radio"]
)
def test_limits(road, reason):
    buddy, bb, add, say = road
    buddy.continuity_enabled = True
    add("我明天想拍日出。")
    if reason == "high":
        bb.cognitive_load = "high"
    elif reason == "quiet":
        bb.quiet_remaining_min = 5
    elif reason == "other":
        bb.trip_id = "b"
    elif reason == "care":
        buddy.rapport.presence.care(monotonic())
    elif reason == "radio":
        buddy.radio = True
    assert not say(
        ASK,
        None if reason == "custom" else "buddy",
        "tired" if reason == "tired" else "neutral",
    )


@pytest.mark.parametrize("action", ["clear", "disable"])
def test_revoked(road, action):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("我明天想拍日出。")
    assert "日出" in say(ASK)
    Ledger(buddy.db).privacy("a", action, 1, 1)
    assert say(ASK) == EMPTY
    assert not say(WIN)


@pytest.mark.parametrize(
    "source",
    [
        "如果明天能拍到日出就好了。",
        "别记我想拍日出。",
        "我想拍日出吗？",
        "我明天想拍急弯。",
        "我想看事故现场。",
        "我想看病历。",
        "我没想拍日出。",
    ],
)
def test_rejects_bad_candidates(road, source):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add(source)
    assert say(ASK) == EMPTY


@pytest.mark.parametrize(
    "line",
    [
        "我今天终于看到日出了！",
        "我今天终于拍到日落了！",
        "我今天终于拍到日出了吗？",
        "要是我今天拍到日出就好了。",
        "我今天终于拍到日出了，有点失望。",
        "我今天想拍日出。",
    ],
)
def test_no_false_success(road, line):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("今天没拍到日出，有点失落。", kind="emotion")
    assert not say(line)


def test_withdrawal_and_expiry(road):
    buddy, bb, add, say = road
    buddy.continuity_enabled = True
    add("我明天想去看看灯塔。")
    bb.trip_day = 9
    assert say("还记得我之前想做什么吗？") == EMPTY
    add("我明天想去看看灯塔。", 8)
    assert say(ASK) == "昨天你说想看灯塔。"
    assert say("别再提灯塔了") == "好，不提了。"
    assert say(ASK) == EMPTY
    assert not say("我终于看到灯塔了")


def test_repeated_disappointment_and_recovery(road):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("我今天没看到海豚，有点遗憾。", kind="emotion")
    assert "又落空" in say("我今天还是没看到海豚，有点失落。")
    assert buddy.rapport.presence.current() == "care"
    assert buddy.rapport.presence.tone("happy") == "care"
    say("我好多了")
    assert buddy.rapport.presence.current() == "calm"


def test_superseded_before_review(road):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("我明天想拍星空。")
    say("我改主意了，星空就算了。")
    assert say(ASK) == EMPTY


def test_completion_keeps_existing_wish(road):
    buddy, bb, add, say = road
    buddy.continuity_enabled = True
    add("我想拍日出。")
    bb.trip_day = 1
    buddy.listen("我想拍日出。", bb, "neutral", monotonic())
    bb.trip_day = 2
    assert "如愿" in say(WIN)
    with connect_memory_db(buddy.db) as db:
        assert (
            db.execute(
                "SELECT body FROM companion_notes WHERE kind='fulfilled'"
            ).fetchone()[0]
            == "日出"
        )
    assert say(ASK) == EMPTY
    assert not say(WIN)


def test_persona_respects_no_jokes(road):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("今天没拍到日出，有点失落。", kind="emotion")
    assert "上镜" in say(WIN, "witty_roast")
    add("今天没拍到日出，有点失落。", kind="emotion")
    say("以后别开玩笑")
    assert "上镜" not in say(WIN, "witty_roast")


@pytest.mark.parametrize(
    "line,expected",
    [
        ("今天又出发晚了。", "计划起得早"),
        ("今天早早就出发了。", "真做到了"),
        ("今天会出发晚吗？", None),
        ("快八点了。", None),
    ],
)
def test_explicit_departure(road, line, expected):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("我明天想早点出发。")
    reply = say(line, "witty_roast")
    if expected:
        assert expected in reply
        assert say(ASK) == EMPTY
    else:
        assert not reply


def test_no_retroactive_departure(road):
    buddy, bb, add, say = road
    buddy.continuity_enabled = True
    add("我明天想早点出发。")
    bb.trip_day = 3
    assert not say("今天又出发晚了。")
    add("今天又出发晚了。", 2)
    assert not say("今天早早就出发了。")


def test_deleted_source_and_stale_revision(road):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    add("我明天想去看看灯塔。")
    with connect_memory_db(buddy.db) as db:
        db.execute("DELETE FROM dialogue_turns")
    assert say(ASK) == EMPTY
    add("我明天想拍日落。")
    Ledger(buddy.db).reset("a")
    assert say(ASK) == EMPTY


def test_persona_variants(road):
    buddy, _, add, say = road
    buddy.continuity_enabled = True
    replies = set()
    for name in (
        "buddy",
        "gentle_healing",
        "witty_roast",
        "calm_veteran",
        "lively_cute",
    ):
        add("今天没拍到日出，有点失落。", kind="emotion")
        line = say("我终于拍到了日出！", name)
        assert "日出" in line and "昨天" in line
        replies.add(line)
    assert len(replies) == 5
