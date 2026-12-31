"""Offline, single-driver P2 scheduling and Qwen follow-up probes."""

import asyncio
import gc
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.playback import Playback
from app.config import settings
from app.memory import WorkingMemory, ensure_trip


def emit(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


async def run(db):
    cfg = settings.model_copy(update={"run_mode": "mock_g318"})
    for mode in ("baseline", "quiet", "association", "no_ack", "withdrawn", "high"):
        ensure_trip(db, mode)
        bb = WorldStateBlackboard(
            trip_id=mode,
            trip_day=1,
            speed_kmh=44,
            cognitive_load="low",
            local_time_str="10:30",
            current_section="河谷",
        )
        buddy = TripCompanion(
            db, mode, musing_persona=None if mode == "baseline" else lambda: "buddy"
        )
        receipt = Playback("personal_thought", "P2", 1600, turn="t", sent={1})
        gate = AttentionGatekeeper(
            cfg, bb, Mock(db_path=db), Mock(), AsyncMock(return_value=receipt)
        )
        gate.roadbook.get_route_context.return_value = {}
        gate.recall_engine.recall_for_turn.return_value = {}
        gate.companion = buddy
        text = "好" if mode in ("baseline", "quiet") else "我喜欢老街"
        gate.mark_user_active(1000, text)
        buddy.listen(text, bb, "neutral", 1000)
        if mode == "withdrawn":
            gate.mark_user_active(1050, "别再提老街了")
            buddy.listen("别再提老街了", bb, "neutral", 1050)
        if mode == "high":
            bb.cognitive_load = "high"
        for now in (1510, 3400):
            hit = await gate.evaluate_once(now)
            ack = bool(hit and mode != "no_ack" and receipt.acknowledge("t", 1))
            emit(
                mode=mode,
                second=now - 1000,
                kind=hit.trigger_type if hit else None,
                line=hit.prompt
                if hit and hit.trigger_type == "personal_thought"
                else None,
                heard=ack,
                asked=receipt.asks,
                spent=len(buddy.musing.spent) if buddy.musing else None,
            )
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
    brain = FastBrain(cfg, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:9b"
    try:
        for persona in ("lively_cute", "buddy"):
            ensure_trip(db, persona)
            wm = WorkingMemory(db, persona)
            bb = WorldStateBlackboard(
                trip_id=persona, trip_day=1, cognitive_load="low", network_tier="L3"
            )
            buddy = TripCompanion(db, persona, musing_persona=lambda p=persona: p)
            for text in (
                "你在想什么呢？",
                "为什么呀？",
                "那家店叫什么？",
                "卖什么呀？",
                "店里只能留一件旧东西，你会选什么？",
                "店门口摆盆仙人掌怎么样？",
                "你那家店下雨天有什么特别的规矩？",
                "换个话题吧",
            ):
                prior = wm.get_context_messages()
                wm.append_user_turn(text, 1)
                reply = buddy.listen(text, bb, "neutral", time.monotonic())
                provider = "local_rule"
                if not reply:
                    chunks = [
                        c
                        async for c in brain.stream_reply(
                            text,
                            bb,
                            prior,
                            {"rapport": buddy.rapport},
                            personality=persona,
                        )
                    ]
                    reply = "".join(t for t, _ in chunks)
                    provider = chunks[0][1]
                uid = wm.begin_assistant_turn(1, require_ack=True)
                i = wm.add_planned_sentence(uid, reply)
                assert wm.ack_sentence(uid, i, reply)
                wm.finish_generation()
                buddy.musing.confirm(reply, 1, time.monotonic())
                emit(
                    persona=persona,
                    question=text,
                    reply=reply,
                    provider=provider,
                    scene=bool(buddy.musing.scene),
                )
    finally:
        await brain.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(Path(tmp) / "ride.db"))
        gc.collect()
