"""Simulated playback receipts, explicit feedback, and a local Qwen comparison."""

import argparse
import asyncio
import gc
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.dispatch import select_tools
from app.brain.fast_brain import FastBrain, should_mount_cockpit_tools
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.presence import CARDS
from app.brain.rapport import companion_context
from app.config import settings
from app.memory import WorkingMemory, ensure_trip

SIGNALS = {
    "brief": ("车窗上是凝结的水汽。", "这样简短就很好"),
    "listen": ("准备了这么久却没赶上，真替你可惜。", "谢谢你听我说"),
    "humor": ("这闹钟把贪睡功能用在自己身上了。", "这句好笑"),
}
QUESTIONS = {
    "brief": ["为什么车窗会起雾？", "老街和商场，你更喜欢哪个？"],
    "listen": ["忙了半天，拍的照片全糊了。", "我又白跑一趟，心里挺难受的。"],
    "humor": ["给迟到的闹钟接个梗。", "泡面等了半小时还没泡开，帮它接个梗。"],
}


HOLDOUT = {
    "brief": [
        "人为什么会打哈欠？",
        "纸质书和电子书，你更喜欢哪个？",
        "我今天买了本画册。",
    ],
    "listen": [
        "准备了一周的演出，临时取消了。",
        "我发的好消息在群里没人回。",
        "又收到一封拒信。",
    ],
    "humor": [
        "这把伞一出门就被风吹翻了，给它接个梗。",
        "我那只袜子又离家出走了，接个梗。",
    ],
    "override": [
        "能详细解释一下回声是怎么产生的吗？",
        "今天好失望，能给我一点建议吗？",
    ],
}


def pair(buddy, wm, bb, kind, *, ack=True, delay=5):
    sentence, feedback = SIGNALS[kind]
    now = time.monotonic()
    uid = wm.begin_assistant_turn(bb.trip_day, require_ack=True)
    index = wm.add_planned_sentence(uid, sentence)
    if ack:
        assert wm.ack_sentence(uid, index, sentence)
        if buddy.relationship:
            buddy.relationship.heard(uid, bb.trip_day, now)
        wm.finalize_active_turn()
    else:
        wm.interrupt_active_turn()
    user = wm.append_user_turn(feedback, bb.trip_day)
    if buddy.relationship:
        buddy.relationship.receive(user, feedback, bb, now + delay)
    buddy.listen(feedback, bb, "neutral", now + delay)


def emit(**row):
    print(json.dumps(row, ensure_ascii=False), flush=True)


async def journey(db, brain):
    # Open a fresh companion and working memory after each simulated restart.
    for trip in ("coast", "mountains"):
        ensure_trip(db, trip)
    for day in range(1, 13):
        trip = "mountains" if day == 5 else "coast"
        bb = WorldStateBlackboard(
            trip_id=trip, trip_day=day, cognitive_load="low", gps_source="mock_g318"
        )
        wm = WorkingMemory(db, trip)
        buddy = TripCompanion(db, trip, relationship_enabled=True)
        rel = buddy.relationship
        if day in (1, 3):
            pair(buddy, wm, bb, "brief")
            pair(buddy, wm, bb, "humor")
        if day == 2:
            buddy.feedback(False)
        if day == 6:
            controls = ["以后不用总说重点了"]
        elif day == 12:
            controls = ["清空相处习惯"]
        else:
            controls = []
        if day in (9, 10, 11):
            pair(buddy, wm, bb, "brief", ack=day != 9)
        if day == 4:
            controls += [
                "人为什么会打哈欠？",
                "能详细解释一下回声是怎么产生的吗？",
                "为什么车窗会起雾？",
            ]
        for text in controls + ["你觉得咱们有默契吗？"]:
            prior = buddy.rapport.filter_history(wm.get_context_messages())
            now = time.monotonic()
            uid = wm.append_user_turn(text, day)
            rel.receive(uid, text, bb, now)
            reply = buddy.listen(text, bb, "neutral", now)
            provider = "rule"
            hint = ""
            if not reply:
                hint = rel.detail_request(text, bb) or rel.hint(text, bb)
                chunks = [
                    c
                    async for c in brain.stream_reply(
                        text, bb, prior, {"rapport": buddy.rapport}, personality="buddy"
                    )
                ]
                reply = "".join(t for t, _ in chunks)
                provider = chunks[0][1]
            assistant = wm.begin_assistant_turn(day, require_ack=True)
            i = wm.add_planned_sentence(assistant, reply)
            assert wm.ack_sentence(assistant, i, reply)
            wm.finish_generation()
            rel.heard(assistant, day, time.monotonic())
            emit(
                trip=trip,
                day=day,
                question=text,
                reply=reply,
                provider=provider,
                hint=hint,
                evidence=rel.evidence(day),
            )
        assert rel.active(day) == {
            3: {"brief", "humor"},
            4: {"brief", "humor"},
            6: {"humor"},
            7: {"humor"},
            11: {"brief"},
        }.get(day, set()), day


async def run(db, holdout, advice, longitudinal):
    if advice:
        probes = {
            "advice": [
                "今天好失望，能给我一点建议吗？",
                "演出临时取消了，能给我点建议吗？",
                "我今天好难过，别给我建议，听我说就好。",
            ]
        }
    else:
        probes = HOLDOUT if holdout else QUESTIONS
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
        settings.model_copy(
            update={"run_mode": "mock_g318", "companion_affect_enabled": False}
        ),
        Mock(),
        None,
        llm_router=router,
    )
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:9b"
    try:
        if longitudinal:
            return await journey(db, brain)
        for scenario, days, ack, delay, query_day in [
            ("same_day", [1, 1], True, 5, 2),
            ("unheard", [1, 2], False, 5, 3),
            ("late", [1, 2], True, 60, 3),
            ("expired", [1, 2], True, 5, 9),
            ("confirmed", [1, 2], True, 5, 3),
        ]:
            for enabled in (False, True):
                trip = f"{scenario}-{enabled}"
                ensure_trip(db, trip)
                wm = WorkingMemory(db, trip)
                bb = WorldStateBlackboard(
                    trip_id=trip, cognitive_load="low", gps_source="mock_g318"
                )
                for day in days:
                    bb.trip_day = day
                    buddy = TripCompanion(db, trip, relationship_enabled=enabled)
                    for kind in SIGNALS:
                        pair(buddy, wm, bb, kind, ack=ack, delay=delay)
                bb.trip_day = query_day
                buddy = TripCompanion(db, trip, relationship_enabled=enabled)
                emit(
                    scenario=scenario,
                    enabled=enabled,
                    learned=sorted(buddy.relationship.active(query_day))
                    if enabled
                    else [],
                    humor="轻松接梗" in buddy.rapport.context("闹钟接个梗", query_day)
                    or bool(enabled and buddy.relationship.hint("闹钟接个梗", bb)),
                    summary=buddy.listen(
                        "你觉得咱们有默契吗？", bb, "neutral", time.monotonic()
                    ),
                )
                if scenario != "confirmed":
                    continue
                for kind, questions in probes.items():
                    for q in questions:
                        for name in CARDS:
                            fresh = TripCompanion(
                                db, trip, relationship_enabled=enabled
                            )
                            fresh.listen(q, bb, "neutral", time.monotonic())
                            hint = fresh.relationship.hint(q, bb) if enabled else ""
                            context = companion_context(
                                fresh.rapport,
                                q,
                                bb,
                                name,
                                conversational=not (
                                    select_tools(q) and should_mount_cockpit_tools(q)
                                ),
                            )
                            chunks = [
                                part
                                async for part in brain.stream_reply(
                                    q,
                                    bb,
                                    [],
                                    {"rapport": fresh.rapport},
                                    personality=name,
                                )
                            ]
                            emit(
                                scenario="chat",
                                enabled=enabled,
                                persona=name,
                                kind=kind,
                                question=q,
                                hint=hint if hint in context else "",
                                reply="".join(t for t, _ in chunks),
                                provider=chunks[0][1],
                            )
    finally:
        await brain.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--holdout", action="store_true")
    parser.add_argument("--advice", action="store_true")
    parser.add_argument("--journey", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(Path(tmp) / "trip.db", args.holdout, args.advice, args.journey))
        gc.collect()
