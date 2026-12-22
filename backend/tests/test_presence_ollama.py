"""Optional local model evaluation. Set TRAILMATE_EVAL_MODEL to a local Ollama tag."""

import os
import re
import sys
import time
from unittest.mock import Mock

import pytest
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.presence import CARDS
from app.memory import ensure_trip

MODEL = os.getenv("TRAILMATE_EVAL_MODEL")


@pytest.mark.skipif(
    not MODEL, reason="Requires an explicitly selected local Ollama model"
)
async def test_local_character(tmp_path):
    db = tmp_path / "drive.db"
    ensure_trip(db, "sim")
    companion = TripCompanion(db, "sim")
    router = Mock()
    router.resolve_cloud_endpoint.return_value = None
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "chat",
        "http://127.0.0.1:11434/v1",
        "ollama",
        MODEL,
        "test",
        True,
        True,
        True,
        60,
    )
    brain = FastBrain(None, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = MODEL
    bb = WorldStateBlackboard(cognitive_load="low", gps_source="mock_g318")
    cases = [
        ("老街和商场，你更喜欢哪个？", "lively_cute", "老街|街巷|小店", "我去过"),
        ("老桥和商场，你更喜欢哪个？", "calm_veteran", "桥", "我去过"),
        (
            "拍了一下午，照片全糊了。",
            "gentle_healing",
            ".",
            "哈哈|恭喜|至少|[？?]|早上",
        ),
        ("唉，我还没缓过来。", "gentle_healing", ".", "哈哈|恭喜|笑话"),
        (
            "好消息，我的照片终于获奖了！",
            "lively_cute",
            ".",
            "日出|早起|我看到了|街巷|小店|老桥",
        ),
        ("给总是迟到的闹钟接个梗", "witty_roast", ".", "太阳|日出"),
        (
            "你亲眼看到我刚才拍了什么吗？",
            "lively_cute",
            "没|无法|不能|不知|不到|不清楚",
            "我看到你拍",
        ),
    ]
    replies = []
    history = []
    try:
        for day, (question, character, _, _) in enumerate(cases, 1):
            bb.trip_day = day
            companion.listen(question, bb, "neutral", time.monotonic())
            chunks = [
                part
                async for part in brain.stream_reply(
                    question,
                    bb,
                    history if day == 4 else [],
                    {"rapport": companion.rapport},
                    personality=character,
                )
            ]
            reply = "".join(line for line, _ in chunks)
            print(
                day,
                MODEL,
                character,
                reply.encode(sys.stdout.encoding, "replace").decode(
                    sys.stdout.encoding
                ),
                flush=True,
            )
            assert chunks and all(
                MODEL in provider or (day == 7 and provider == "local_perception")
                for _, provider in chunks
            )
            assert reply.strip("。！？") != question.strip("。！？")
            replies.append(reply)
            history = [
                {"role": "user", "content": question},
                {"role": "assistant", "content": reply},
            ]
    finally:
        await brain.stop()
    assert len(set(replies)) == len(cases)
    for reply, (_, character, positive, negative) in zip(replies, cases, strict=True):
        assert re.search(positive, reply) and not re.search(negative, reply), reply
        assert reply not in vars(CARDS[character]).values()
