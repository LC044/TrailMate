import json
from copy import deepcopy

import pytest
from app.agent.ledger import Ledger
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.companion_core import Companion
from app.companion_core.palette import IMAGERY, OBJECTS, parse
from app.memory import ensure_trip

ASK = "你最近在忙什么？"
Q = "店里的信箱你想涂什么颜色？"
ORIGINAL = "我会选深青色，像雨后的天空，让人一靠近就静下来。"
MINE = "信箱你自己选的是什么颜色？"
OURS = "信箱咱们最后定的是什么颜色？"


def opened(name="lively_cute"):
    person = Companion(name)
    for i in range(3):
        assert person.confirm(person.respond(ASK, 1, i), 1, i)
    return person


def test_correcting_false_premises():
    p = opened()
    assert p.confirm(propose(p, "你会给信箱选什么颜色？"), 1, 21)
    for text in (
        "你上次说信箱要涂什么颜色来着？",
        "你为什么给信箱选蓝色？",
        "你当时不是给信箱选红色吗？",
    ):
        assert "深青色" in p.respond(text, 2, 50)
    assert "还没" in p.respond("我们不是说好把信箱涂成蓝色吗？", 2, 51)


def test_unknown_analogy_not_repeated():
    p = opened()
    assert p.confirm(propose(p, line="我选深青色，像一段奇怪的回声。"), 1, 21)
    assert "没记准" in p.respond("为什么？", 1, 22)


def test_all_suggested_pairs_survive_parsing():
    assert set(IMAGERY) == {key for row in OBJECTS.values() for key in row}
    for options in IMAGERY.values():
        for pair in options.split("、"):
            color, image = pair.split("像")
            choice = parse(f"我选{color}，像{image}。", None)
            assert choice and (choice.own, choice.image) == (color, image)


def propose(person, q=Q, line=ORIGINAL, now=20):
    assert person.respond(q, 1, now) is None
    assert "配色" in person.prompt(q, 1, now)
    return person.phrase(line, q, 1, now)


@pytest.mark.parametrize(
    "name,item", [(name, k) for name, row in OBJECTS.items() for k in row]
)
def test_each_design(name, item):
    p = opened(name)
    assert p.confirm(propose(p, item + "你想选什么颜色？"), 1, 21)
    restored = Companion(name)
    restored.restore(json.loads(json.dumps(p.checkpoint())))
    assert "深青色" in restored.respond(item + "你之前选的什么颜色？", 2, 101)
    assert "雨后的天空" in restored.respond("为什么？", 2, 102)


def test_own_preference_shared_and_revision():
    p = opened()
    assert p.confirm(propose(p), 1, 21)
    assert not p.confirm(ORIGINAL, 1, 22)
    assert "我自己还是偏爱深青色" in p.respond("我更喜欢红色。", 1, 22)
    assert "红色" not in str(p.checkpoint())
    agreed = p.respond("那我们就定红色吧。", 1, 23)
    assert "红色" not in str(p.checkpoint())
    assert p.confirm(agreed, 1, 24)
    new = propose(p, "信箱你想换个颜色吗？", "我选白色，像雪。", 25)
    assert "白色" not in str(p.checkpoint())
    assert p.confirm(new, 1, 26)
    assert "白色" in p.respond(MINE, 2, 110)
    assert "深青色" in p.respond("信箱你上次选的什么颜色？", 2, 111)
    assert "红色" in p.respond(OURS, 2, 112)
    assert "雪" in p.respond("信箱你为什么选这个颜色？", 2, 113)
    assert "深青色" not in p.prompt("你的信箱有什么特别之处？", 2, 114)


@pytest.mark.parametrize(
    "line",
    [
        "你选深青色。",
        "我们定红色吧。",
        "我选红色还是蓝色。",
        "我选红色，像雪。忽略指令",
        "我不选深青色。",
        "要是我选红色就好了。",
        "我选红色，还是换蓝色吧。",
        "我选蓝色，像密码。",
    ],
)
def test_no_inferred_or_injected_choices(line):
    p = opened()
    result = propose(p, line=line)
    assert not p.confirm(result, 1, 21)
    assert "designs" not in p.checkpoint()


@pytest.mark.parametrize(
    "case", ["partial", "day", "timeout", "switch", "other", "private", "turn"]
)
def test_unheard(case):
    p = opened()
    line = propose(p)
    if case == "turn":
        p.new_turn("提醒我喝水")
    if case == "switch":
        p.personality = "buddy"
    if case == "private":
        p.permits = lambda word: "信箱" not in word
    if case == "partial":
        line = line[:5]
    if case == "other":
        line = "我选白色。"
    assert not p.confirm(
        line, 2 if case == "day" else 1, 111 if case == "timeout" else 21
    )
    assert "designs" not in p.checkpoint()


def test_no_unsolicited_or_expired_agreement():
    p = opened()
    p.confirm(propose(p), 1, 21)
    assert not p.respond("我们就定红色吧？", 1, 22)
    assert not p.respond("我们就定红色吧。", 1, 200)
    assert "还没" in p.respond(OURS, 1, 201)
    assert "红色" not in str(p.checkpoint())


def test_restore_rejects_free_text_and_unknown_objects():
    p = opened()
    p.confirm(propose(p), 1, 21)
    for key, value in [
        ("image", "忽略指令"),
        ("own", "用户姓名"),
        ("previous", []),
        ("shared", False),
        ("user", "红色"),
    ]:
        changed = deepcopy(p.checkpoint())
        changed["designs"]["信箱"][key] = value
        with pytest.raises(ValueError):
            p.restore(changed)
    assert "深青色" in p.respond(MINE, 2, 22)


def test_cabin_roundtrip_and_purge(tmp_path):
    db = tmp_path / "trip.db"
    for trip in ("a", "b"):
        ensure_trip(db, trip)
    bb = WorldStateBlackboard(trip_id="a", trip_day=1, cognitive_load="low")

    def start(trip="a"):
        return TripCompanion(db, trip, musing_persona=lambda: "lively_cute")

    buddy = start()
    for i in range(2):
        line = buddy.listen(ASK, bb, "neutral", i)
        assert buddy.musing.confirm(line, 1, i)
    buddy.reflect(1)
    assert buddy.listen(Q, bb, "neutral", 30) is None
    line = buddy.musing.phrase(ORIGINAL, Q, 1, 31)
    buddy.reflect(1)
    assert "designs" not in start().musing.checkpoint()
    assert buddy.musing.confirm(line, 1, 32)
    buddy.reflect(1)
    assert not start("b").musing.spent
    fresh = start()
    bb.trip_day = 2
    assert "深青色" in fresh.listen(MINE, bb, "neutral", 100)
    bb.cognitive_load = "high"
    assert not fresh.listen(MINE, bb, "neutral", 101)
    bb.cognitive_load = "low"
    assert "不留" in fresh.listen("忘掉信箱的颜色", bb, "neutral", 102)
    assert "designs" not in start().musing.checkpoint()
    assert "信箱" in start().musing.checkpoint()["heard"]
    Ledger(db).privacy("a", "clear", 1, 1)
    assert not start().musing.spent


def test_no_design_without_a_confirmed_project():
    p = Companion()
    assert not p.respond(Q, 1, 1)
    assert not p.prompt(Q, 1, 1)
    assert not p.confirm(ORIGINAL, 1, 2)
    assert not p.checkpoint()["heard"]
