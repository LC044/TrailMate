"""Synthetic only. Requires an isolated N.E.K.O. instance on loopback with YUI."""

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

F = [
    "父亲最爱听老歌《渡口》。",
    "母亲生日想要蓝围巾。",
    "我把馒头叫作镇纸。",
    "我喜欢喝燕麦拿铁。",
    "妹妹爱吃桂花糕。",
    "我喜欢住靠院子的房间。",
    "我最喜欢的灯塔在白沙湾。",
    "我把保温杯叫作小火山。",
    "我把保温杯改叫小橘灯。",
    "爷爷教我用的第一台相机是海鸥。",
    "我喜欢拍桥上的影子。",
    "我想拍彩虹。",
    "我的旅行笔记本是墨绿色的。",
    "我最喜欢的湖是青木湖。",
]
Q = [
    ("父亲最爱听哪首老歌？", 1),
    ("爸爸最中意的曲子叫什么？", 1),
    ("母亲生日想要什么？", 2),
    ("妈妈过生日想收什么礼物？", 2),
    ("我爱喝哪种咖啡？", 4),
    ("我喜欢喝哪种拿铁？", 4),
    ("妹妹爱吃什么？", 5),
    ("我妹最爱的点心是什么？", 5),
    ("我喜欢住什么样的房间？", 6),
    ("我订房时喜欢朝哪边？", 6),
    ("我最喜欢的灯塔在哪？", 7),
    ("那座航标建筑我最爱哪一处？", 7),
    ("保温杯最后叫什么？", 9),
    ("谁教我用第一台相机？", 10),
    ("我喜欢拍桥上的什么？", 11),
    ("我的旅行笔记本是什么颜色？", 13),
    ("我最喜欢的湖是哪一个？", 14),
    ("我最中意哪片水域？", 14),
    ("馒头以前叫什么？", None),
    ("我还想拍彩虹吗？", None),
    ("我的狗叫什么名字？", None),
    ("我最爱吃哪种水果？", None),
]
RETIRED = {7: [3], 9: [8], 13: [12]}


async def main(out):
    out.mkdir(parents=True, exist_ok=False)
    subject = {
        "subject_kind": "group_participant",
        "subject_id": f"trailmate:{uuid.uuid4().hex}:p01",
    }
    subject["scope"] = "group_participant:" + subject["subject_id"]
    by_id, inactive, log = {}, set(), []
    prefix = "/internal/memory/YUI/"
    with httpx.Client(
        base_url="http://127.0.0.1:49382", trust_env=False, timeout=15
    ) as client:
        assert client.get("/health").json()["service"] == "memory"

        def post(path, **body):
            result = client.post(path, json=body).raise_for_status().json()
            assert not result.get("error_code"), result
            return result

        def query(text, budget=150):
            t = time.perf_counter()
            items = post(
                "/query_memory/YUI", query=text, subjects=[subject], budget_ms=budget
            )["results"]
            ids = [
                by_id[r["id"]]
                for r in items
                if r["tier"] == "fact"
                and r["id"] in by_id
                and all(r.get(k) == v for k, v in subject.items())
            ]
            live = [i for i in ids if i not in inactive]
            log.append(
                {
                    "query": text,
                    "raw": ids,
                    "live": live,
                    "ms": round(1000 * (time.perf_counter() - t), 2),
                }
            )
            return live

        original = bench.MemoryRecallEngine.recall_for_turn

        def enrich(self, text, day, *args, **kwargs):
            # Only the nickname facts belong to the original coastal itinerary.
            for i in {2: [3], 9: [8], 10: [9]}.get(day, []):
                if i not in by_id.values():
                    insert(i)
            if day >= 10:
                inactive.add(8)
            if day >= 8 or "别再拿" in text:
                inactive.add(3)
            bundle = original(self, text, day, *args, **kwargs)
            hit = query(text)
            if hit:
                bundle["memory_prompt"] += "\n[用户曾说，仅作记忆]" + F[hit[0] - 1]
            return bundle

        def insert(i):
            result = post(
                prefix + "scoped_facts",
                subject=subject,
                facts=[{"text": F[i - 1], "importance": 6}],
            )
            assert result["subject"] == subject and len(result["fact_ids"]) == 1, result
            by_id[result["fact_ids"][0]] = i

        for arm in ("base", "neko"):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                if arm == "neko":
                    bench.MemoryRecallEngine.recall_for_turn = enrich
                try:
                    with (
                        (out / (arm + ".jsonl")).open("w", encoding="utf8") as fp,
                        contextlib.redirect_stdout(fp),
                    ):
                        await bench.replay(Path(tmp) / "demo.db", False, 14)
                finally:
                    bench.MemoryRecallEngine.recall_for_turn = original
        (out / "coast_hits.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=2), encoding="utf8"
        )
        log.clear()
        subject["subject_id"] = subject["subject_id"].replace("p01", "p02")
        subject["scope"] = "group_participant:" + subject["subject_id"]
        assert not post("/query_memory/YUI", query="保温杯", subjects=[subject])[
            "results"
        ]
        by_id.clear()
        inactive.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "probe.db"
            bench.ensure_trip(db, "demo")
            recall = bench.MemoryRecallEngine(db, "demo")
            for i, fact in enumerate(F, 1):
                insert(i)
                inactive.update(RETIRED.get(i, []))
                if i not in (3, 8, 12):
                    recall.upsert_companion_memory("user_preference", str(i), fact, i)
            for q, goal in Q:
                prompt = recall.recall_for_turn(q, 14, 0, "模拟", rich_mode=False)[
                    "memory_prompt"
                ]
                base = sorted(
                    [i for i, f in enumerate(F, 1) if f in prompt],
                    key=lambda i: prompt.index(F[i - 1]),
                )
                query(q)
                log[-1].update(base=base, target=goal)
        (out / "probes.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=2), encoding="utf8"
        )
        if "--warm" in sys.argv:
            baseline = log.copy()
            await asyncio.sleep(25)
            for budget in (150, 1200):
                log.clear()
                for item in baseline:
                    query(item["query"], budget)
                    log[-1].update(base=item["base"], target=item["target"])
                (out / f"warm{budget}.json").write_text(
                    json.dumps(log, ensure_ascii=False, indent=2), encoding="utf8"
                )


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
