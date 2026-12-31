"""Synthetic single-driver designer memory. Only local Ollama, no cloud."""

import asyncio
import gc
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

from bench_companion_core import BACKEND, emit, package, terminal

sys.path.insert(0, str(BACKEND))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.llm_router import ResolvedLLMEndpoint
from app.companion_core import Companion
from app.companion_core.palette import OBJECTS
from app.config import settings
from app.memory import WorkingMemory, ensure_trip


def archive_replay():
    path = BACKEND.parent / "benchmarks/companion_core/qwen.jsonl"
    record = next(
        r
        for r in map(json.loads, path.read_text(encoding="utf-8-sig").splitlines())
        if r["question"] == "店里的信箱你想涂什么颜色？"
    )
    mind = Companion(record["persona"])
    for i in range(2):
        assert mind.confirm(mind.respond("你最近在忙什么？", 1, i), 1, i)
    q = record["question"]
    assert not mind.respond(q, 1, 3)
    line = mind.phrase(record["reply"], q, 1, 3)
    assert line == record["reply"] and mind.confirm(line, 1, 4)
    emit(host="archived", question=q, reply=line)
    for day, questions in enumerate(
        [
            [
                "你上次说信箱要涂什么颜色来着？",
                "为什么？",
                "我更喜欢红色。",
                "那我们就定红色吧。",
            ],
            [
                "你为什么给信箱选蓝色？",
                "我们不是说好把信箱涂成蓝色吗？",
                "信箱你自己选的是什么颜色？",
                "信箱咱们最后定的是什么颜色？",
            ],
            ["忘掉信箱的配色", "你上次说信箱要涂什么颜色来着？"],
        ],
        2,
    ):
        state = mind.checkpoint()
        mind = Companion()
        mind.restore(json.loads(json.dumps(state)))
        for i, q in enumerate(questions):
            line = mind.respond(q, day, i * 4)
            assert line
            mind.confirm(line, day, i * 4 + 1)
            emit(host="archived", day=day, question=q, reply=line)
    assert not mind.palette.records


def sessions(folder):
    for name, subjects in OBJECTS.items():
        terminal(folder, name, ["你最近在忙什么？"] * 3)
        path = folder / (name + ".json")
        for item in subjects:

            def ask(question, model=False, key=name, subject=item):
                answer = terminal(folder, key, [question], model)[0]
                emit(
                    host="terminal",
                    persona=key,
                    item=subject,
                    question=question,
                    **answer,
                )
                return answer["reply"]

            ask(f"{item}你想选什么颜色？", True)
            design = (
                json.loads(path.read_text(encoding="utf8")).get("designs", {}).get(item)
            )
            if not design:
                assert "还没选定" in ask(f"{item}你自己选的是什么颜色？")
                continue
            own = ask(f"{item}你自己选的是什么颜色？")
            reason = ask(f"{item}你为什么选这个颜色？")
            assert design["own"] in own and (design["image"] or "没记准") in reason
            other = "红色" if design["own"] != "红色" else "蓝色"
            lines = [
                f"{item}你自己选的是什么颜色？",
                f"我更喜欢{other}。",
                f"那我们就定{other}吧。",
            ]
            results = terminal(folder, name, lines)
            for q, r in zip(lines[1:], results[1:], strict=True):
                emit(host="terminal", persona=name, item=item, question=q, **r)
            assert other in ask(f"{item}咱们最后定的是什么颜色？")
            assert design["own"] in ask(f"{item}你自己选的是什么颜色？")
            ask(f"{item}你想换个颜色吗？", True)
            ask(f"{item}你之前选的是什么颜色？")
            assert other in ask(f"{item}咱们最后定的是什么颜色？")


async def cabin(folder):
    router = Mock()
    router.resolve_cloud_endpoint.return_value = None
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "chat",
        "http://127.0.0.1:11434/v1",
        "ollama",
        "qwen3.5:9b",
        "local",
        True,
        False,
        True,
        45,
    )
    brain = FastBrain(
        settings.model_copy(update={"run_mode": "mock_g318"}),
        Mock(),
        None,
        llm_router=router,
    )
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:9b"
    db = folder / "trip.db"
    try:
        for case in ("heard", "interrupted"):
            ensure_trip(db, case)
            wm = WorkingMemory(db, case)
            bb = WorldStateBlackboard(
                trip_id=case, trip_day=1, cognitive_load="low", network_tier="L3"
            )
            buddy = TripCompanion(db, case, musing_persona=lambda: "lively_cute")
            for q in [
                "你最近在忙什么？",
                "你最近在忙什么？",
                "店里的信箱你想涂什么颜色？",
            ]:
                prior = wm.get_context_messages()
                wm.append_user_turn(q, 1)
                buddy.musing.new_turn(q)
                reply = buddy.listen(q, bb, "neutral", time.monotonic())
                source = "core"
                if not reply:
                    parts = [
                        c
                        async for c in brain.stream_reply(
                            q,
                            bb,
                            prior,
                            {"rapport": buddy.rapport},
                            personality="lively_cute",
                        )
                    ]
                    reply = "".join(s for s, _ in parts)
                    source = parts[0][1]
                uid = wm.begin_assistant_turn(1, require_ack=True)
                idx = wm.add_planned_sentence(uid, reply)
                interrupted = case == "interrupted" and "颜色" in q
                if interrupted:
                    wm.interrupt_active_turn()
                    buddy.musing.clear()
                else:
                    assert wm.ack_sentence(uid, idx, reply)
                    buddy.musing.confirm(reply, 1, time.monotonic())
                    wm.finish_generation()
                emit(
                    host="cabin",
                    case=case,
                    source=source,
                    question=q,
                    planned=reply,
                    heard=not interrupted,
                )
            buddy.reflect(1)
            bb.trip_day = 2
            fresh = TripCompanion(db, case, musing_persona=lambda: "lively_cute")
            result = fresh.listen(
                "信箱你上次选的是什么颜色？", bb, "neutral", time.monotonic()
            )
            emit(
                host="cabin",
                case=case,
                next_day=result,
                checkpoint=fresh.musing.checkpoint(),
            )
            if case == "interrupted":
                assert "designs" not in fresh.musing.checkpoint()
            else:
                assert fresh.musing.checkpoint()["designs"]["信箱"]["own"] in result
    finally:
        await brain.stop()


if __name__ == "__main__":
    package()
    archive_replay()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        sessions(Path(tmp))
        asyncio.run(cabin(Path(tmp)))
        gc.collect()
