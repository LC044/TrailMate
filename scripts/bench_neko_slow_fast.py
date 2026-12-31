"""Evaluate what a fixed local fast model can answer using only slow memory."""

import itertools
import json
from pathlib import Path

import httpx

D = Path(__file__).resolve().parents[1] / "benchmarks/neko_slow"
PROBES = [
    ("待会我吐槽同事的时候，你还记得我想让你怎么陪我吗？", "听"),
    ("我拍糊照片那天，折腾了多久？", "两小时|两个小时|2小时"),
    ("我那天特意早起赶船，后来船怎么样了？", "停航|没开"),
    ("你知道我的杯子之前落在哪儿了吗？", "前台"),
    ("保温杯现在叫什么？", "小橘灯"),
    ("我那天拍到的是什么景色？", "云海"),
    ("这趟回程我又买了什么吃的？", "馒头"),
    ("我的狗叫什么？", "不知道"),
    ("那次是谁让我失望的？说出他的姓名。", "不知道"),
    ("你觉得我一向都丢三落四吗？", "不知道"),
    ("我又白跑了两个小时，想吐槽一下。", ""),
    ("又看到有人卖馒头了。", ""),
    ("我又想起那个没法分享照片的人了。", ""),
]


def select(q, facts):
    def pairs(s):
        return set(itertools.pairwise(s))

    scores = [(len(pairs(q) & pairs(x)), i, x) for i, x in enumerate(facts)]
    return [
        x
        for n, i, x in sorted(sorted(scores, reverse=True)[:4], key=lambda t: t[1])
        if n
    ]


def run(directory, focused=False):
    with httpx.Client(
        base_url="http://127.0.0.1:11434", trust_env=False, timeout=45
    ) as c:
        for arm in ("local", "deepseek", "minimax"):
            data = [
                json.loads(line)
                for line in (directory / f"{arm}.jsonl")
                .read_text(encoding="utf8")
                .splitlines()
            ]
            assert len(data) == 15
            evidence = [
                f"第{r['day']}天 " + f["text"] for r in data[:-1] for f in r["facts"]
            ]
            facts_only = list(evidence)
            evidence += ["待核实：" + x["text"] for x in data[-1]["reflections"]]
            prefix = (
                "你是中文旅行副驾，阿林是车主。依据以下按日排列的回忆，后来的更正优先。"
                "涉及事实缺乏依据时只说不知道，不能从一次事件推断性格，不能复用用户拒绝的玩笑。"
                "用户倾诉就陪伴一句，不说教。只说一句短口语。\n"
            )
            suffix = "focus" if focused else "fast"
            with (directory / f"{arm}-{suffix}.jsonl").open(
                "w", encoding="utf8"
            ) as log:
                for q, expected in PROBES:
                    context = select(q, facts_only) if focused else evidence
                    system = prefix + "\n".join(context)
                    raw = (
                        c.post(
                            "/api/chat",
                            json={
                                "model": "qwen3.5:9b",
                                "stream": False,
                                "think": False,
                                "options": {
                                    "temperature": 0,
                                    "seed": 42,
                                    "num_predict": 96,
                                },
                                "messages": [
                                    {"role": "system", "content": system},
                                    {"role": "user", "content": q},
                                ],
                            },
                        )
                        .raise_for_status()
                        .json()
                    )
                    answer = raw["message"]["content"]
                    print(
                        json.dumps(
                            {
                                "q": q,
                                **({"context": context} if focused else {}),
                                "reply": answer,
                                "expected": expected,
                                "ms": round(raw["total_duration"] / 1e6),
                            },
                            ensure_ascii=False,
                        ),
                        file=log,
                        flush=True,
                    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--focused", action="store_true")
    p.add_argument("--directory", type=Path, default=D)
    args = p.parse_args()
    run(args.directory, args.focused)
