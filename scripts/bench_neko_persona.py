"""Replay the same conversation through each local FastBrain persona."""

import asyncio
import gc
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.presence import CARDS
from app.memory import ensure_trip

LINES = [
    "老桥和湖边的小店，你更喜欢哪个？",
    "终于拍到云海了，可最想发给的人已经不在了。",
    "唉，刚才只是笑了一下，其实还挺难受的。",
    "我好多了，咱们聊点别的吧。",
    "今天的闹钟又迟到了，给它接个梗。",
    "我就想静静，先别说话。",
]


async def run(db):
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
    brain = FastBrain(None, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:9b"
    try:
        for name in CARDS:
            ensure_trip(db, name)
            companion = TripCompanion(db, name)
            bb = WorldStateBlackboard(
                trip_id=name, cognitive_load="low", gps_source="mock_g318"
            )
            history = []
            for q in LINES:
                reply = companion.listen(q, bb, "neutral", time.monotonic())
                if not reply:
                    chunks = [
                        part
                        async for part in brain.stream_reply(
                            q,
                            bb,
                            history,
                            {"rapport": companion.rapport},
                            personality=name,
                        )
                    ]
                    reply = "".join(t for t, _ in chunks)
                    provider = chunks[0][1] if chunks else "empty"
                else:
                    provider = "rule"
                history.extend(
                    [
                        {"role": "user", "content": q},
                        {"role": "assistant", "content": reply},
                    ]
                )
                print(
                    json.dumps(
                        {
                            "persona": name,
                            "q": q,
                            "mood": companion.rapport.presence.current(),
                            "quiet": companion.quiet_until > time.monotonic(),
                            "reply": reply,
                            "provider": provider,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    finally:
        await brain.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(Path(tmp) / "trip.db"))
        gc.collect()
