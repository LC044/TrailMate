"""Build anonymized review sheets from saved responses only. No API or model calls."""
import argparse
import csv
import json
import math
import random
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "benchmarks/qwen9b"
ROUTE = re.compile("康定|新都桥|拉萨|G318|海拔|川藏|高原")
DATA = list(
    csv.DictReader(
        Path(__file__).with_name("bench_qwen_dialogue.tsv").read_text(encoding="utf-8-sig").splitlines(),
        delimiter="\t",
    )
)


def rows(name):
    return [
        json.loads(line) for line in (OUT / (name + ".jsonl")).read_text(encoding="utf-8-sig").splitlines()
    ]


def voice(name):
    config, *records = rows(name)
    print(name, config["device"], len(records), round(records[-1]["elapsed"], 1), "seconds")
    for mode in ("idle", "overlap", "yield"):
        batch = [r for r in records if r["mode"] == mode]
        print(
            mode,
            len(batch),
            "collision / completed / cancelled",
            *(sum(r[k] for r in batch) for k in ("collision", "valid", "preempted")),
        )
        if all(r.get("probe") for r in batch):
            print("non-silent frames", sum(r["probe"]["heard"] for r in batch))
            for key in ("ack", "decode_ms", "signal_ms"):
                values = [r["probe"][key] * (1000 if key == "ack" else 1) for r in batch]
                print(
                    key,
                    "median / P95 ms",
                    round(statistics.median(values), 1),
                    round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 1),
                )
        for key in ("asr", "clause", "first", "done", "gap"):
            a = sorted(r[key] * 1000 for r in batch)
            print(key, "median / P95 ms", round(statistics.median(a)), round(a[math.ceil(0.95 * len(a)) - 1]))
    print(
        "gaps >20ms",
        sum(r["gap"] > 0.02 for r in records),
        "max ms",
        round(max(r["gap"] for r in records) * 1000),
    )
    print("transcripts", sorted(set((r["question"], r["text"]) for r in records)))
    print("route mentions", sum(bool(ROUTE.search(r["reply"])) for r in records))


def review(save):
    rng = random.Random(492816)
    sheet = []
    mapping = []
    for split, other in (("daily", "natural"), ("test", "cloud"), ("fresh", "freshcloud")):
        prompts = [r for r in DATA if r["split"] == split]
        local = rows("v2_" + split)
        previous = (
            [r for r in local if r["group"] == "natural"] if other == "natural" else rows("q9_" + other)
        )
        daily = [r for r in local if r["group"] == "daily"]
        for group, answers in ((other, previous), ("daily", daily)):
            assert [r["n"] for r in answers] == list(range(len(prompts)))
            print(
                split,
                group,
                len(answers),
                "passed",
                sum(r["ok"] for r in answers),
                "route mentions",
                sum(bool(ROUTE.search(r["answer"])) for r in answers),
            )
        for i, (row, a, b) in enumerate(zip(prompts, previous, daily)):
            left, right = [(other, a["answer"]), ("daily", b["answer"])]
            if rng.getrandbits(1):
                left, right = right, left
            ident = f"{split}-{i+1:02}"
            sheet.append([ident, row["kind"], row["dialogue"], left[1], right[1], "", ""])
            mapping.append([ident, left[0], right[0]])
    if save:
        rng.shuffle(sheet)
        for name, header, data in [
            ("blind", ["题号", "类别", "上下文（竖线分隔轮次）", "A", "B", "偏好 A/B/平局/均不合格", "原因"], sheet),
            ("key", ["题号", "A", "B"], mapping),
        ]:
            with (OUT / (name + ".csv")).open("x", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                for line in data:
                    writer.writerow(
                        ["'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s for s in line]
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", help="Stem of saved JSONL")
    parser.add_argument("--blind", action="store_true")
    args = parser.parse_args()
    if args.voice:
        voice(args.voice)
    else:
        review(args.blind)
