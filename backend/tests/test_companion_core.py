import json
import subprocess
import sys
from pathlib import Path

import pytest
from app.agent.ledger import Ledger
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.companion_core import Companion
from app.companion_core.mind import THREADS
from app.memory import ensure_trip

ASK = "你最近在忙什么？"


def test_isolated_without_site_packages_or_backend(tmp_path):
    root = Path(__file__).resolve().parents[1] / "app"
    process = subprocess.run(
        [
            sys.executable,
            "-IS",
            "-c",
            """
import sys
sys.path.insert(0, sys.argv[1])
from companion_core import Companion
assert Companion().respond(sys.argv[2], 1, 100)
assert not any(k.split('.')[0] in {'app', 'sqlite3', 'httpx', 'openai','fastapi','socket'} for k in sys.modules)
""",
            str(root),
            ASK,
        ],
        cwd=tmp_path,
        check=True,
    )
    assert process.returncode == 0
    assert not list(tmp_path.iterdir())


def test_terminal_reopens_without_transcript(tmp_path):
    state = tmp_path / "progress.json"

    def run(text):
        return subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-S",
                "-m",
                "app.companion_core",
                "--state",
                str(state),
                "--rules-only",
            ],
            cwd=Path(__file__).resolve().parents[1],
            input=text,
            capture_output=True,
            encoding="utf8",
            check=True,
        ).stdout.strip()

    assert "手写" in run("\ufeff" + ASK)
    assert "信箱" in run("你那家店后来怎么样了？")
    assert json.loads(state.read_text(encoding="utf8")) == {
        "version": 1,
        "heard": ["信箱", "老街"],
    }


@pytest.mark.parametrize("name", THREADS)
def test_same_person_switch_hosts(name, tmp_path):
    db = tmp_path / "demo.db"
    ensure_trip(db, "demo")
    bb = WorldStateBlackboard(trip_id="demo", trip_day=1, cognitive_load="low")
    room = Companion(name)
    cabin = TripCompanion(db, "demo", musing_persona=lambda: name)
    for day, idea in enumerate(THREADS[name], 1):
        bb.trip_day = day
        for now, text, expected in [
            (100, ASK, idea.line),
            (110, "为什么呀？", idea.reason),
        ]:
            a = room.respond(text, day, now)
            b = cabin.listen(text, bb, "neutral", now)
            assert a == b == expected
            room.confirm(a, day, now + 1)
            cabin.musing.confirm(b, day, now + 1)
        cabin.reflect(day)
        state = json.loads(json.dumps(room.checkpoint()))
        room = Companion(name)
        room.restore(state)
        cabin = TripCompanion(db, "demo", musing_persona=lambda: name)
        assert cabin.musing.checkpoint() == state
    assert "没添" in room.respond(ASK, 4, 100)


def test_choices_and_interrupted_delivery():
    mind = Companion()
    first = mind.respond(ASK, 1, 10)
    assert not mind.confirm("其他内容", 1, 11)
    assert not mind.checkpoint()["heard"]
    assert not mind.confirm(first, 2, 12)
    assert not mind.confirm(first, 1, 102)
    assert mind.respond(ASK, 1, 103) == first
    assert mind.confirm(first, 1, 104)
    assert "蜗牛" in mind.respond("给你的小店加个邮戳吧", 1, 105)
    assert "邮戳" not in mind.checkpoint()["heard"]
    assert "信箱" in mind.respond(ASK, 2, 200)


def test_emotion_rest_and_revocation():
    mind = Companion()
    mind.respond("我喜欢老街", 1, 10)
    assert mind.suggest(1, 500)
    mind.respond("我今天好难过", 1, 501)
    assert mind.presence.current(502) == "care"
    assert not mind.respond(ASK, 1, 503)
    assert not mind.suggest(1, 504)
    assert "放心" in mind.respond("我好多了", 1, 505)
    assert mind.respond("别再提那家店了", 1, 510)
    assert not mind.respond(ASK, 1, 512)
    assert not mind.instructions(ASK, 1, 512)
    mind.respond("可以再聊小店了", 1, 513)
    assert "手写" in mind.respond(ASK, 1, 514)
    assert mind.respond("不用特意找话题", 1, 520) == "嗯。"
    assert not mind.respond(ASK, 1, 530)
    assert not mind.instructions(ASK, 1, 530)


def test_privacy_version_wins_over_delayed_write(tmp_path):
    db = tmp_path / "a.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A", musing_persona=lambda: "buddy")
    line = buddy.musing.respond(ASK, 1, 100)
    buddy.musing.confirm(line, 1, 101)
    Ledger(db).privacy("A", "clear", 1, 1)
    buddy.reflect(1)
    buddy.musing.reload()
    assert not buddy.musing.spent


def test_malformed_checkpoint():
    core = Companion()
    for data in (
        None,
        [],
        {"version": 1, "heard": ["陌生资料"]},
        {"version": 2, "heard": []},
    ):
        with pytest.raises(ValueError):
            core.restore(data)


def test_ephemeral_emotion_has_a_cause_and_yields_to_care():
    core = Companion()
    intro = core.respond(ASK, 1, 10)
    assert core.confirm(intro, 1, 11)
    line = core.respond(ASK, 1, 20)
    assert core.feeling(1, 21) == "calm"
    assert core.confirm(line, 1, 22)
    assert core.feeling(1, 23) == "delighted"
    assert "信箱" in core.respond("你现在心情怎么样？", 1, 24)
    assert core.feeling(1, 142) == "content"
    assert core.feeling(1, 922) == "calm"
    fresh = Companion()
    fresh.restore(core.checkpoint())
    assert fresh.feeling(1, 23) == "calm"
    core.respond("我有点难过", 1, 925)
    assert core.feeling(1, 926) == "care"
    assert (
        core.phrase("（轻轻点头）嗯，我在。再说一句。", "我有点难过", 1, 927)
        == "嗯，我在。"
    )
    assert core.phrase("想哭就哭吧。", "我有点难过", 1, 928) == "嗯，我在听。"


def test_core_and_cabin_speech_permissions_are_independent(tmp_path):
    db = tmp_path / "cabin.db"
    ensure_trip(db, "solo")
    cabin = TripCompanion(db, "solo", musing_persona=lambda: "buddy")
    bb = WorldStateBlackboard(
        trip_id="solo", trip_day=1, cognitive_load="low", speed_kmh=48
    )
    cabin.listen("我喜欢日出", bb, "neutral", 100)
    thought = cabin.musing.suggest(1, 601)
    assert thought and cabin.musing.candidate(bb, 601) == thought
    bb.cognitive_load = "high"
    assert not cabin.musing.candidate(bb, 601)
    assert cabin.musing.suggest(1, 601) == thought
    assert not cabin.listen(ASK, bb, "neutral", 602)


def test_approved_order_can_change_without_log():
    mind = Companion()
    for now, text in [(1, ASK), (3, "给你的小店加个邮戳吧")]:
        assert mind.confirm(mind.respond(text, 1, now), 1, now + 1)
    other = Companion()
    other.restore(mind.checkpoint())
    assert "信箱" in other.respond("你那家店后来怎么样了？", 2, 100)
    assert "给你" not in str(mind.checkpoint())


def test_indirect_creative_followup_has_context():
    mind = Companion("witty_roast")
    for now in (10, 20):
        assert mind.confirm(mind.respond(ASK, 1, now), 1, now + 1)
    text = "你想把那张歌单送给谁？"
    assert "嘴边" in mind.prompt(text, 1, 22)
    assert "我家" not in mind.phrase("我家有台收音机。", text, 1, 22)
    assert not mind.prompt("帮我打开歌单", 1, 22)


@pytest.mark.parametrize("name", THREADS)
def test_filter_keeps_personal_tone_without_stage_directions(name):
    from app.companion_core.presence import LISTENING

    core = Companion(name)
    core.respond("我有点难过", 1, 100)
    assert core.phrase("（挥手）为什么？", "我有点难过", 1, 101) == LISTENING[name]
    assert core.phrase("嗯，我在呢。", "我有点难过", 1, 101) == "嗯，我在呢。"
