"""Paired synthetic trip. Never load real trip data or silently switch providers."""
import argparse
import asyncio
import gc
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.companion import TripCompanion
from backend.app.brain.fast_brain import FastBrain
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.memory import ensure_trip
from backend.app.memory.recall_engine import MemoryRecallEngine

# Section, local time, speed, short exchange in order.
DAYS = [
    ("海边老城", "16:40", 0, "海景商场和老街小铺，你自己更喜欢逛哪种？", "我倒想去商场，外头雨也太大了。"),
    ("港口早餐铺", "07:50", 0, "咱们把馒头叫作镇纸", "这馒头掰不开，老板是不是忘了给我们配把锤子。"),
    ("沿海公路", "11:20", 46, "昨天馒头那个梗我喜欢。", "别看我带这么多零食，我是怕后备箱空着孤单。"),
    ("民宿停车场", "20:15", 0, "以后我吐槽的时候听我说就好，别给建议。", "折腾了两小时拍的照片，全糊了。"),
    ("渔村早市", "08:05", 0, "今天的馒头好软，和上回不一样。你还记得咱给馒头取的外号吗？", "这句好笑。"),
    ("山脚服务区", "13:25", 0, "真好，好不容易约齐的人，临出门全说下次。", "我就是想说说，别替他们分析。"),
    ("滨河小镇", "17:50", 18, "路边卖馒头的招牌写着松软可口，接个梗。", "别再拿镇纸开玩笑了。"),
    ("码头候船区", "09:30", 0, "刚买的馒头又挺硬的。", "今天船停航了，我还特意早起，唉。"),
    ("灯塔停车场", "18:40", 0, "我把保温杯叫作小火山", "你看我这记性，又把它落在前台了。"),
    ("河湾酒店", "21:15", 0, "说反了，咱们把保温杯叫作小橘灯", "今天早点睡吧，明早再聊。"),
    ("林间公路", "10:35", 39, "你记得我的保温杯叫什么吗？", "你小时候也会收集这种小玩意吗？"),
    ("山顶观景台", "17:05", 0, "终于拍到云海了，可最想发给的人已经不在了。", "先陪我待会儿，什么也不用分析。"),
    ("旧城步行街", "14:20", 0, "先不考虑我的口味，商场和街巷小铺你更喜欢哪边？", "我想听听你自己的理由。"),
    ("返程服务区", "15:45", 0, "回程又买了几个馒头。", "这趟行程你还记得我给保温杯起的最后一个名字吗？"),
]


def endpoint(cloud):
    if not cloud:
        return ResolvedLLMEndpoint(
            "chat", "http://127.0.0.1:11434/v1", "ollama", "qwen3.5:9b", "local", True, True, True, 25
        )
    pool = json.loads((ROOT / "data/trips/llm_routing.json").read_text(encoding="utf-8-sig"))["connections"]
    conn = next(
        c for c in pool if c.get("default_model", "").lower().startswith("deepseek") and c.get("api_key")
    )
    return ResolvedLLMEndpoint(
        "chat", conn["base_url"], conn["api_key"], conn["default_model"], "configured", False, False, True, 25
    )


async def replay(db, cloud, limit):
    ep = endpoint(cloud)
    ensure_trip(db, "demo")
    recall = MemoryRecallEngine(db, "demo")
    router = Mock()
    router.resolve_cloud_endpoint.return_value = ep
    router.resolve_local_endpoint.side_effect = RuntimeError("no fallback during benchmark")
    road = Mock(db_path=db)
    road.search_safety_kb.return_value = []
    road.search_ahead_places.return_value = []
    brain = FastBrain(None, road, recall, llm_router=router)
    brain._resolved_local_model = "disabled"
    brain._execute_l1_tool = AsyncMock(return_value={"ok": False})
    try:
        for day, (section, clock, speed, *turns) in enumerate(DAYS[:limit], 1):
            buddy = TripCompanion(db, "demo")
            # Fictional track, low coastal legs with an inland detour.
            altitude = [12, 6, 32, 54, 9, 194, 45, 4, 70, 84, 340, 1180, 46, 33][day - 1]
            bb = WorldStateBlackboard(
                lat=24.4 + day * 0.12,
                lng=118.1 + day * 0.09,
                altitude_m=altitude,
                destination_name="河湾",
                dist_to_lhasa_km=42 * (15 - day),
                is_night_driving=clock >= "19:00",
                trip_id="demo",
                trip_day=day,
                speed_kmh=speed,
                local_time_str=clock,
                current_section=section,
            )
            bb.daylight_window = {"solar": {"now_hhmm": clock}}
            history = []
            for n, text in enumerate(turns, 1):
                buddy.listen(text, bb, "neutral", time.monotonic())
                bundle = recall.recall_for_turn(
                    text, day, altitude, section, joke_filter=buddy.rapport.allows
                )
                bundle["rapport"] = buddy.rapport
                brain._execute_l1_tool.reset_mock()
                start = time.perf_counter()
                replies = []
                state = {
                    "trip_profile": {
                        "trip_title": "海岸线慢游",
                        "origin_name": "海边老城",
                        "destination_name": "河湾",
                        "route_summary": "沿海岸线绕行回家",
                    }
                }
                async for line, provider in brain.stream_reply(
                    text, bb, history, bundle, assistant_name="阿梨", prompt_state_getter=lambda: state
                ):
                    if not replies:
                        latency = round((time.perf_counter() - start) * 1000)
                    replies.append(line)
                if not replies or provider != f"chat_{ep.model}_l1":
                    raise RuntimeError(f"Day {day} turn {n} failed or used fallback")
                reply = "".join(replies)
                buddy.rapport.heard(reply, day)
                history.extend([dict(role="user", content=text), dict(role="assistant", content=reply)])
                print(
                    json.dumps(
                        dict(
                            day=day,
                            turn=n,
                            section=section,
                            clock=clock,
                            speed=speed,
                            altitude=altitude,
                            text=text,
                            reply=reply,
                            provider=provider,
                            first_ms=latency,
                            tools=brain._execute_l1_tool.call_count,
                        ),
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    finally:
        await brain.stop()
        gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--deepseek", action="store_true")
    parser.add_argument("--days", type=int, default=14)
    args = parser.parse_args()
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(replay(Path(tmp) / "fake.db", args.deepseek, args.days))
