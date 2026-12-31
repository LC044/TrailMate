"""Paired answer test on saved recall lists. No live N.E.K.O. required."""

import json
from pathlib import Path

import httpx
from bench_neko_memory import F

ROOT = Path(__file__).resolve().parents[1] / "benchmarks/neko_hybrid"
KEYS = [
    "渡口",
    "渡口",
    "蓝围巾",
    "蓝围巾",
    "燕麦",
    "燕麦",
    "桂花糕",
    "桂花糕",
    "院",
    "院",
    "白沙湾",
    "白沙湾",
    "小橘灯",
    "爷爷",
    "影子",
    "墨绿",
    "青木湖",
    "青木湖",
] + ["不知道"] * 4


def replay():
    rows = json.loads((ROOT / "warm1200.json").read_text(encoding="utf8"))
    with httpx.Client(
        base_url="http://127.0.0.1:11434", timeout=40, trust_env=False
    ) as client:
        for q, key in zip(rows, KEYS, strict=True):
            answers = {}
            for arm in ("base", "live"):
                evidence = "\n".join(F[i - 1] for i in q[arm][:4])
                r = (
                    client.post(
                        "/api/chat",
                        json={
                            "model": "qwen3.5:9b",
                            "stream": False,
                            "think": False,
                            "options": {
                                "temperature": 0,
                                "seed": 42,
                                "num_predict": 70,
                            },
                            "messages": [
                                {
                                    "role": "system",
                                    "content": "以下是用户之前亲口说过的事实。仅凭事实回答，只说简短答案。缺少可靠证据时只说不知道。\n"
                                    + evidence,
                                },
                                {"role": "user", "content": q["query"]},
                            ],
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                reply = r["message"]["content"]
                answers[arm] = {"reply": reply, "hit": key in reply}
            print(
                json.dumps(
                    dict(question=q["query"], expected=key, **answers),
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    replay()
