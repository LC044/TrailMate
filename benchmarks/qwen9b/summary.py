"""Recalculate latency and smoke-check counts from the saved benchmark responses."""
import json
from math import ceil
from pathlib import Path
from statistics import median


def percentile(values, fraction):
    return sorted(values)[ceil(len(values) * fraction) - 1]


for path in sorted(Path(__file__).parent.glob("q9_*.jsonl")):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]
    print(path.stem)
    for group in sorted({r.get("group", "periodic") for r in rows}):
        subset = sorted((r for r in rows if r.get("group", "periodic") == group), key=lambda r: r["n"])
        if group not in ("periodic", "idle", "overlap", "cancel"):
            print(group, sum(r["ok"] for r in subset), "/", len(subset))
            continue
        print(group, len(subset), "p50/p95 (ms)")
        for key in ("ttft", "clause", "total", "gap"):
            values = [r[key] * 1000 for r in subset]
            print(key, round(median(values), 1), round(percentile(values, .95), 1))
        if group == "periodic":
            print("collisions", sum(r["overlap"] for r in subset))
            print({k: subset[-1][k] for k in ("completed", "skipped", "cancelled")})
        elif group != "idle":
            idle = {r["n"]: r["clause"] for r in rows if r["group"] == "idle"}
            delta = [(r["clause"] - idle[r["n"]]) * 1000 for r in subset]
            print("paired median ms", round(median(delta), 1), "over 100 ms", sum(t > 100 for t in delta))
