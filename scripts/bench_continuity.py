"""Run the installed N.E.K.O. fact prompt and replay synthetic single-driver turns."""

import argparse
import asyncio
import gc
import json
import sys
import tempfile
from pathlib import Path
from time import monotonic, perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.brain.companion import TripCompanion
from app.brain.neko_shadow import save
from app.memory import connect_memory_db
from bench_neko_shadow import build_brain

SOURCES = [
    "今天没拍到日出，有点失落。",
    "我明天想去看看灯塔。",
    "我想给妈妈挑一条蓝围巾。",
    "我今天没看到海豚，有点遗憾。",
    "我明天想拍星空。",
    "别记我想看海鸥。",
]
DEPARTURE = [
    "我明天想早点出发。",
    "如果明天能拍到雪山就好了。",
    "我今天没拍到晚霞，有点失落。",
    "别记我想看海鸥。",
]


async def run(args, folder):
    brain, wm = build_brain(args, folder, continuity=not args.baseline)
    owner = brain.companion
    sources = DEPARTURE if args.departure else SOURCES
    for line in sources:
        wm.append_user_turn(line, 1)
    if args.replay:
        record = json.loads(args.replay.read_text(encoding="utf-8-sig"))
        assert record["sources"] == sources
        with connect_memory_db(owner.db) as db:
            save(db, owner.trip, record["state"])
    else:
        original = brain._complete_background_task
        providers = []

        async def trace(text, **kwargs):
            assert "海鸥" not in text
            raw, cloud = await original(text, **kwargs)
            providers.append("cloud" if cloud else "local")
            return raw, cloud

        brain._complete_background_task = trace
        await brain.shadow.run(brain)
        print(
            json.dumps(
                {
                    "sources": sources,
                    "state": brain.shadow.snapshot()[0],
                    "status": brain.shadow.status,
                    "providers": providers,
                },
                ensure_ascii=False,
            )
        )
        assert brain.shadow.status == "saved"
        return
    bb = brain.blackboard
    bb.network_tier = "L3"
    previous = None
    cases = [
        (2, "还记得我昨天想做什么吗？"),
        (2, "我今天终于拍到日出了！"),
        (2, "我已经给妈妈挑到蓝围巾了。"),
        (2, "别再提星空了。"),
        (2, "我今天还是没看到海豚，有点失落。"),
        (3, "还记得我之前想做什么吗？"),
        (3, "我今天终于看到灯塔了！"),
        (3, "还记得我之前想做什么吗？"),
    ]
    if args.departure:
        cases = [
            (2, "还记得我昨天想做什么吗？"),
            (2, "今天又出发晚了。"),
            (2, "今天终于拍到晚霞了！"),
            (2, "还记得我之前想做什么吗？"),
        ]
    for day, line in cases:
        bb.trip_day = day
        if previous != day:
            buddy = TripCompanion(owner.db, owner.trip)
            brain.bind_companion(buddy)
            previous = day
        wm.append_user_turn(line, day)
        start = perf_counter()
        reply = buddy.listen(
            line, bb, "neutral", monotonic(), continuity_persona=args.persona
        )
        elapsed = (perf_counter() - start) * 1000
        print(
            json.dumps(
                {
                    "day": day,
                    "question": line,
                    "reply": reply,
                    "mood": buddy.rapport.presence.current(),
                    "persona": args.persona,
                    "enabled": buddy.continuity_enabled,
                    "listen_ms": round(elapsed, 2),
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--deepseek", action="store_true")
    parser.add_argument("--departure", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--persona", default="buddy")
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    if args.baseline and not args.replay:
        parser.error("--baseline requires a saved --replay trace")
    args.source = str(ROOT / "data/models/neko-shadow/src")
    args.python = str(ROOT / "data/models/neko-shadow/env/Scripts/python.exe")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(args, Path(tmp)))
        gc.collect()
