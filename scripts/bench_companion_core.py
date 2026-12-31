"""Build the standalone Python app, then compare a clean terminal with simulated cabin state."""

import argparse
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
APP = ROOT / "benchmarks/companion_core/companion.pyz"


def package():
    APP.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(APP, "w") as archive:
        for path in sorted((BACKEND / "app/companion_core").glob("*.py")):
            archive.writestr(
                zipfile.ZipInfo("companion_core/" + path.name),
                path.read_text(encoding="utf-8-sig"),
            )
        archive.writestr(
            zipfile.ZipInfo("__main__.py"),
            "from companion_core.__main__ import main\nmain()\n",
        )


def terminal(folder, name, lines, with_model=False):
    cmd = [
        sys.executable,
        "-IS",
        "-X",
        "utf8",
        str(APP),
        "--trace",
        "--persona",
        name,
        "--state",
        str(folder / (name + ".json")),
    ]
    if not with_model:
        cmd.append("--rules-only")
    result = subprocess.run(
        cmd,
        input="\n".join(lines),
        cwd=folder,
        text=True,
        encoding="utf8",
        stdout=subprocess.PIPE,
        check=True,
        timeout=120,
    )
    answers = list(map(json.loads, result.stdout.splitlines()))
    assert len(answers) == len(lines)
    return answers


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def compare(folder):
    sys.path.insert(0, str(BACKEND))
    from app.blackboard import WorldStateBlackboard
    from app.brain.companion import TripCompanion
    from app.companion_core.mind import THREADS
    from app.memory import ensure_trip

    db = folder / "private.db"
    for name, ideas in THREADS.items():
        ensure_trip(db, name)
        for day, idea in enumerate(ideas, 1):
            bb = WorldStateBlackboard(trip_id=name, trip_day=day, cognitive_load="low")
            cabin = TripCompanion(db, name, musing_persona=lambda key=name: key)
            lines = ["你最近在忙什么？", "为什么呀？"]
            answers = terminal(folder, name, lines)
            for idx, (q, record) in enumerate(zip(lines, answers, strict=True)):
                now = day * 86400 + idx * 5
                got = cabin.listen(q, bb, "neutral", now)
                assert got == record["reply"] == (idea.line if not idx else idea.reason)
                cabin.musing.confirm(got, day, now + 1)
                emit(
                    persona=name,
                    day=day,
                    question=q,
                    terminal=record["reply"],
                    cabin=got,
                )
            cabin.reflect(day)
            assert (
                json.loads((folder / (name + ".json")).read_text(encoding="utf8"))
                == cabin.musing.checkpoint()
            )
    mind = cabin.musing
    mind.respond("我喜欢日出", 3, 300000)
    bb.cognitive_load = "high"
    assert mind.suggest(3, 300500) and not mind.candidate(bb, 300500)
    emit(mode="high", wanted=mind.suggest(3, 300500).line, allowed=False)


def dialogue(folder):
    probes = {
        "lively_cute": "店里的信箱你想涂什么颜色？",
        "gentle_healing": "那两段声音你会怎么衔接？",
        "witty_roast": "你想把那张歌单送给谁？",
        "calm_veteran": "你画的倒影里，那条船是什么颜色？",
        "buddy": "黑板上要是只能写四个字，你写什么？",
    }
    for name, q in probes.items():
        terminal(folder, name, ["你最近在忙什么？"])
        questions = [
            "你最近有什么新想法？",
            q,
            "你现在心情怎么样？",
            "我今天有点难过。",
            "我好多了。",
        ]
        for line, record in zip(
            questions, terminal(folder, name, questions, True), strict=True
        ):
            emit(persona=name, question=line, **record)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qwen", action="store_true")
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    package()
    if not args.build_only:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            (dialogue if args.qwen else compare)(Path(tmp))
