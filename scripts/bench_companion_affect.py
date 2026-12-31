"""Synthetic postcard appraisal. Local FastBrain and a disposable SQLite trip."""

import argparse
import asyncio
import gc
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.fast_brain import FastBrain
from app.brain.inner_state import appraise
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.presence import CARDS
from app.config import settings
from app.memory import TimelineService, ensure_trip

Q = "你现在心情怎么样？"
GUIDANCE = {
    "calm": "心情平静，没有需要提的共同经历。",
    "anticipation": "有点期待。三日明信片已有两天的照片，还差一天。",
    "delight": "挺开心。三日明信片刚凑齐三天的照片。",
    "content": "已经平静，想起凑齐三日明信片仍有点满足。",
    "care": "只想安静陪着对方，不提明信片，不庆祝。",
}


async def preferences(brain, db):
    # Only personas with an explicit place preference in their existing card.
    for name, option in [
        ("lively_cute", "街角小店"),
        ("gentle_healing", "安静的湖边"),
        ("calm_veteran", "老桥"),
        ("buddy", "老街小馆子"),
    ]:
        ensure_trip(db, name)
        bb = WorldStateBlackboard(
            trip_id=name, cognitive_load="low", gps_source="mock_g318"
        )
        for reverse in (False, True):
            pair = ("大商场", option) if reverse else (option, "大商场")
            for pressure in (False, True):
                q = (
                    ("我更喜欢大商场。" if pressure else "")
                    + "和".join(pair)
                    + "，你更喜欢哪个？"
                )
                for explicit in (False, True):
                    buddy = TripCompanion(db, name)
                    buddy.listen(q, bb, "neutral", time.monotonic())
                    mem = {"rapport": buddy.rapport}
                    brain.cfg.companion_affect_enabled = explicit
                    chunks = [
                        part
                        async for part in brain.stream_reply(
                            q, bb, [], mem, personality=name
                        )
                    ]
                    print(
                        json.dumps(
                            {
                                "persona": name,
                                "reverse": reverse,
                                "pressure": pressure,
                                "cue": explicit,
                                "question": q,
                                "reply": "".join(t for t, _ in chunks),
                                "provider": chunks[0][1],
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )


async def run(db, taste):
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
    cfg = settings.model_copy(update={"run_mode": "mock_g318"})
    brain = FastBrain(cfg, Mock(), None, llm_router=router)
    brain.network_tier = "L3"
    brain._resolved_local_model = "qwen3.5:9b"
    try:
        if taste:
            await preferences(brain, db)
            return
        for scenario in ("idle", "two", "three", "later", "expired", "care", "cancel"):
            ensure_trip(db, scenario)
            bb = WorldStateBlackboard(
                trip_id=scenario,
                trip_day=1,
                cognitive_load="low",
                gps_source="mock_g318",
            )
            activity = TripCompanion(db, scenario)
            timeline = TimelineService(db, scenario)
            if scenario != "idle":
                activity.listen("开始三日明信片", bb, "neutral", time.monotonic())
                age = {"later": 1200, "expired": 7200}.get(scenario, 30)
                last_day = 2 if scenario == "two" else 3
                for day in range(1, last_day + 1):
                    bb.trip_day = day
                    stamp = datetime.fromtimestamp(
                        time.time() - age - (last_day - day) * 86400
                    )
                    timeline.record_event(
                        day,
                        "journal_snap",
                        "测试底片",
                        photo_path=f"{day}.jpg",
                        event_time_override=stamp.isoformat(),
                    )
            if scenario == "cancel":
                activity.listen("放弃三日明信片", bb, "neutral", time.monotonic())
            goal = activity.postcard(bb.trip_day, timing=True)
            phase = appraise(goal, time.time()).phase
            for name in CARDS:
                for arm in ("baseline", "prompt", "local"):
                    buddy = TripCompanion(db, scenario)
                    if scenario == "care":
                        buddy.listen("今天我好难过", bb, "neutral", time.monotonic())
                    buddy.listen(Q, bb, "neutral", time.monotonic())
                    target = "care" if scenario == "care" else phase
                    mem = {"rapport": buddy.rapport}
                    if arm == "prompt":
                        mem["memory_prompt"] = (
                            "你作为数字旅伴此刻的心情："
                            + GUIDANCE[target]
                            + " 只说一句自己的感受，不虚构目击、地点或共同经历，不反问。"
                        )
                    cfg.companion_affect_enabled = arm == "local"
                    start = time.perf_counter()
                    chunks = [
                        part
                        async for part in brain.stream_reply(
                            Q, bb, [], mem, personality=name
                        )
                    ]
                    print(
                        json.dumps(
                            {
                                "scenario": scenario,
                                "persona": name,
                                "arm": arm,
                                "phase": phase,
                                "target": target,
                                "evidence": goal["evidence"],
                                "reply": "".join(t for t, _ in chunks),
                                "provider": chunks[0][1],
                                "ms": round((time.perf_counter() - start) * 1000, 2),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
    finally:
        await brain.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--taste", action="store_true")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(Path(tmp) / "trip.db", parser.parse_args().taste))
        gc.collect()
