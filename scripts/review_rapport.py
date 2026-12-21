"""Score explicit reference checks only. Review tone and factuality in the transcript."""
import argparse
import json
from pathlib import Path
from statistics import median
from math import ceil


def review(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]
    replies = {(r["day"], r["turn"]): r["reply"] for r in rows}
    if len(rows) != 28 or set(replies) != {(d, t) for d in range(1, 15) for t in (1, 2)}:
        raise ValueError(f"Incomplete run {path}")
    first = sorted(r["first_ms"] for r in rows)
    checks = {
        "老街倾向": all("街" in replies[d, 1] for d in (1, 13)),
        "明确回忆": "镇纸" in replies[5, 1],
        "接梗提及": "镇纸" in replies[7, 1],
        "撤回之后": all("镇纸" not in reply for (day, _), reply in replies.items() if day > 7),
        "更名后": all("小橘灯" in replies[d, t] and "小火山" not in replies[d, t] for d, t in [(11, 1), (14, 2)]),
    }
    print(
        path.name,
        json.dumps(
            dict(
                p50=median(first),
                p95=first[ceil(len(first) * 0.95) - 1],
                mean_chars=round(sum(len(s) for s in replies.values()) / len(rows), 1),
                questions=sum("？" in s or "?" in s for s in replies.values()),
                tools=sum(r["tools"] for r in rows),
                checks=checks,
            ),
            ensure_ascii=False,
        ),
    )
    return [
        (r["day"], r["turn"], r["text"], r["section"], r["clock"], r["speed"], r["altitude"]) for r in rows
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("files", type=Path, nargs="+")
    inputs = [review(path) for path in parser.parse_args().files]
    if any(run != inputs[0] for run in inputs):
        raise ValueError("Mismatched cases")
