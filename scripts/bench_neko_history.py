"""Run after starting an isolated N.E.K.O. with a local non-thinking memory model."""

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

os.environ["RUN_MODE"] = "mock_g318"
import bench_rapport as bench


def run(out):
    out.mkdir(exist_ok=False, parents=True)
    s = {
        "subject_kind": "group_participant",
        "subject_id": f"trailmate:{uuid.uuid4().hex}:p01",
    }
    s["scope"] = "group_participant:" + s["subject_id"]
    original = bench.MemoryRecallEngine.recall_for_turn
    with httpx.Client(
        base_url="http://127.0.0.1:49382", timeout=60, trust_env=False
    ) as c:

        def post(path, **kw):
            r = c.post(path, json=kw).raise_for_status().json()
            assert not r.get("error_code")
            return r

        days = {}

        def settle(day):
            turns = [{"role": "user", "content": t} for t in bench.DAYS[day - 1][-2:]]
            t0 = time.monotonic()
            res = post(
                "/internal/memory/YUI/scoped_history",
                subject=s,
                language="zh-CN",
                speaker_label="阿林",
                input_history=json.dumps(turns, ensure_ascii=False),
            )
            assert res["subject"] == s
            days[day]["created"] = res["created"]
            days[day]["extract_ms"] = round(1000 * (time.monotonic() - t0))

        def enrich(self, text, day, *args, **kwargs):
            if day not in days:
                if day > 1:
                    settle(day - 1)
                days[day] = {"queries": []}
            bundle = original(self, text, day, *args, **kwargs)
            t0 = time.monotonic()
            hits = post("/query_memory/YUI", query=text, subjects=[s], budget_ms=400)[
                "results"
            ]
            facts = [
                r["text"]
                for r in hits
                if r["tier"] == "fact" and all(r.get(k) == v for k, v in s.items())
            ]
            allowed = [
                f
                for f in facts
                if not (day >= 8 and "镇纸" in f or day >= 10 and "小火山" in f)
            ]
            days[day]["queries"].append(
                {
                    "query": text,
                    "facts": facts,
                    "used": allowed[:1],
                    "ms": round(1000 * (time.monotonic() - t0)),
                }
            )
            if allowed:
                bundle["memory_prompt"] += (
                    "\n[历史提炼，仅作参考，阿林是用户]" + allowed[0]
                )
            return bundle

        bench.MemoryRecallEngine.recall_for_turn = enrich
        try:
            with (
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
                (out / "replies.jsonl").open("w", encoding="utf8") as f,
                contextlib.redirect_stdout(f),
            ):
                asyncio.run(bench.replay(Path(tmp) / "trip.db", False, 14))
            settle(14)
        finally:
            bench.MemoryRecallEngine.recall_for_turn = original
            (out / "history.json").write_text(
                json.dumps(days, ensure_ascii=False, indent=2), encoding="utf8"
            )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
