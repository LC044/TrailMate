"""Opt-in cloud contract test with synthetic data. Run with the worker environment."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import dotenv_values
from runner import execute

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", choices=["qwen3.5:9b", "qwen3.5:4b"])
    args = parser.parse_args()
    env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    if args.local:
        env.update(
            LLM_BG_MODEL=args.local,
            LLM_BG_BASE_URL="http://127.0.0.1:11434/v1",
            LLM_BG_API_KEY="ollama",
        )
    else:
        assert "deepseek" in env["LLM_BG_MODEL"].lower()
    with TemporaryDirectory() as tmp:
        job = {
            "thread_id": "fixture",
            "checkpoint": str(Path(tmp) / "graph.db"),
            "budget": [8, 20, 3000, 48000],
            "endpoint": {
                "base_url": env["LLM_BG_BASE_URL"],
                "api_key": env["LLM_BG_API_KEY"],
                "model": env["LLM_BG_MODEL"],
            },
            "request": {
                "kind": "route_plan",
                "goal": "比较两天驾驶时长，用分钟表示差值，不改道",
                "evidence": {
                    "day1": "第一天道路驾驶用时187分钟",
                    "day2": "第二天道路驾驶用时316分钟",
                },
            },
        }
        try:
            first = execute(job)
            if args.local:
                print(first)
            assert set(first["draft"]["refs"]) == {"day1", "day2"}
            assert "129" in first["draft"]["summary"]
            assert first["metrics"]["tools"] >= 2
            assert execute(job) == first
            print(first)
        except Exception as exc:  # noqa: BLE001 - sanitize errors at the process boundary
            print(type(exc).__name__, getattr(exc, "status_code", None))
            raise SystemExit(1)
