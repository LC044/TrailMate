"""Run the installed N.E.K.O. bridge on synthetic dialogue in a disposable trip."""

import argparse
import asyncio
import gc
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.llm_router import ResolvedLLMEndpoint
from app.brain.slow_brain import SlowBrain
from app.config import settings
from app.memory import WorkingMemory, ensure_trip


def build_brain(args, folder, *, continuity=False):
    db = folder / "trip.db"
    ensure_trip(db, "synthetic")
    wm = WorkingMemory(db, "synthetic")
    router = Mock()
    if args.deepseek:
        pool = json.loads(
            (ROOT / "data/trips/llm_routing.json").read_text(encoding="utf-8-sig")
        )["connections"]
        c = next(
            c
            for c in pool
            if c["base_url"].rstrip("/") == "https://api.gpt.ge/v1"
            and c["default_model"] == "deepseek-v4.1-flash"
        )
        router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
            "background",
            c["base_url"],
            c["api_key"],
            c["default_model"],
            "DeepSeek",
            False,
            False,
            False,
            28,
        )
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "background",
        "http://127.0.0.1:11434/v1",
        "ollama",
        "qwen3.5:9b",
        "local",
        True,
        False,
        False,
        10,
    )
    cfg = settings.model_copy(
        update={
            "neko_shadow_enabled": True,
            "neko_continuity_enabled": continuity,
            "neko_allow_cloud": args.deepseek,
            "neko_source": args.source,
            "neko_python": args.python,
            "slow_agent_mode": "off",
            "run_mode": "mock_g318",
        }
    )
    bb = WorldStateBlackboard(
        trip_id="synthetic", network_tier="L1", cognitive_load="low"
    )
    brain = SlowBrain(
        cfg,
        bb,
        Mock(),
        wm,
        Mock(),
        Mock(),
        AsyncMock(return_value="qwen3.5:9b"),
        router,
    )
    brain.bind_companion(TripCompanion(db, "synthetic"))
    return brain, wm


async def run(args, folder):
    brain, wm = build_brain(args, folder)
    for t in (
        "我喜欢喝燕麦拿铁。",
        "我吐槽的时候，听着就好，别给建议。",
        "明天到白沙湾停车后，问问我有没有给妈妈挑到蓝围巾。",
        "今天我把保温杯落在前台了。",
        "不要记我喜欢吃花生。",
    ):
        wm.append_user_turn(t, 1)
    original = brain._complete_background_task

    async def trace(text, **kwargs):
        assert "花生" not in text
        raw, cloud = await original(text, **kwargs)
        print(json.dumps({"cloud": cloud, "output": raw}, ensure_ascii=False))
        return raw, cloud

    brain._complete_background_task = trace
    await brain.shadow.run(brain)
    print(
        json.dumps({"status": brain.shadow.status, "state": brain.shadow.snapshot()[0]})
    )
    if brain.shadow.status != "saved":
        raise RuntimeError("No grounded candidates")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("python")
    parser.add_argument("--deepseek", action="store_true")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(parser.parse_args(), Path(tmp)))
        gc.collect()
