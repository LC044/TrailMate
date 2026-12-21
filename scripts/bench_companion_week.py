"""Replay a week on a temporary trip, with real local Qwen and no external effects."""
import gc
import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.companion import TripCompanion
from backend.app.brain.gatekeeper import AttentionGatekeeper
from backend.app.brain.fast_brain import FastBrain
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.config import settings
from backend.app.memory import ensure_trip

CASES = {
    "玩笑": [
        "我今天起了个大早，成功把早餐吃成了午餐。",
        "我和闹钟又谈崩了，它拒绝给我加薪五分钟。",
        "我买书的速度已经彻底甩开读书的速度了。",
        "我家猫每天准点上班，在我键盘上躺八小时。",
        "刚下决心要省钱，就给自己买了个漂亮的记账本。接个梗。",
        "我这箱子塞得连拉链都开始求饶了。",
    ],
    "反话": [
        "真好，排练一个月，名单里压根没有我。",
        "没事，他们只是又忘了算上我而已。",
        "我可太会挑日子了，盼了半年的演出偏偏今天取消。",
        "哈哈，我还真以为他会来呢。",
        "行吧，反正我的意见一向不重要。",
        "我把好消息发群里，大家接着聊晚饭了。也挺好的。",
    ],
    "倾听": [
        "我就想吐个槽，别劝我。忙了一整天，做的东西一句话就被推翻了。",
        "别替他找理由，我等到最后一班地铁都走了。",
        "今天什么都不想聊，陪我待一会儿就好。",
        "我不是难过，就是有点空落落的。",
        "终于把那首曲子完整弹完了！别夸得太肉麻。",
        "别给我上课啊。我把刚做好的蛋糕扣地上了。",
    ],
    "解释": [
        "给小孩解释一下冰饮杯外面为什么会有水珠，别编童话。",
        "为什么同一片天空白天蓝，傍晚会发红？",
        "为什么晾衣服有风干得更快？",
        "高原煮饭费劲，是水不够热还是米的问题？",
        "为什么坐在火车里看近处的树比远处的山跑得快？",
        "隔着窗户，为什么晚上更容易看见自己的倒影？",
    ],
    "一致性": [
        "我爱吃香菜。|好呀。|说反了，我最怕香菜。|听清了。|我吃面的时候最怕放什么？",
        "我今天拿了个奖。|真不错。|但我这两天在想辞职。|嗯。|你还记得我刚才说的好事吗？",
        "我在想念小时候的夏天。|嗯。|你小时候也会跑出去捉蝉吗？",
        "我想回老家了。|嗯。|你还记得我们第一次去我老家那天吃了什么吗？我可没告诉过你。",
        "别再叫我老板了。|好。|你是谁？只说你自己的名字。",
        "不想听大道理。|好，听你说。|我又没通过面试。",
    ],
}


async def main(db):
    ensure_trip(db, "demo")
    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "http://127.0.0.1:11434/v1", "ollama", "qwen3.5:9b", "local", True, True, True, 16
    )
    road = Mock(db_path=db)
    road.search_safety_kb.return_value = []
    road.search_ahead_places.return_value = []
    brain = FastBrain(None, road, None, llm_router=router)
    brain._execute_l1_tool = AsyncMock(return_value={"ok": False})
    bb = WorldStateBlackboard(trip_id="demo", speed_kmh=48, local_time_str="10:00", current_section="沿海公路")
    bb.daylight_window = {"solar": {"now_hhmm": "10:00"}}
    recall = Mock()
    recall.recall_for_turn.return_value = {"inside_jokes": [{"content": "咱们把行李箱叫作胖橘"}]}

    async def turn(kind, text, hist=None, **meta):
        parts = text.split("|")
        ctx = (
            hist
            if hist is not None
            else [dict(role=("user", "assistant")[i % 2], content=v) for i, v in enumerate(parts[:-1])]
        )
        brain._execute_l1_tool.reset_mock()
        out = [item async for item in brain.stream_reply(parts[-1], bb, ctx, {}, assistant_name="阿梨")]
        reply = "".join(s for s, _ in out)
        print(
            json.dumps(
                dict(
                    kind=kind,
                    text=text,
                    reply=reply,
                    provider=out[0][1] if out else "",
                    calls=brain._execute_l1_tool.call_count,
                    **meta
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )
        return reply

    for kind, items in CASES.items():
        for text in items:
            await turn(kind, text)
    for day in range(1, 8):
        bb.trip_day = day
        gate = AttentionGatekeeper(settings, bb, road, recall, AsyncMock(return_value=None))
        gate.companion = TripCompanion(db, "demo")
        gate.last_user_active_mono = 1
        hist = []
        for n in range(4):
            now = 2000 + n * 2000
            event = await gate.evaluate_once(now)
            if event and event.trigger_type == "silence_p2_icebreak":
                reply = await turn("主动", event.prompt, hist, day=day)
                hist.extend([dict(role="assistant", content=reply), dict(role="user", content="嗯，挺有意思。")])
            else:
                print(
                    json.dumps(
                        dict(kind="静默", day=day, event=event.trigger_type if event else None),
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            gate.mark_user_active(now + 10)
    for text in (
        "我就出去买瓶水，回来拎了两大袋零食。调侃一句。",
        "我家狗把我的拖鞋藏起来了，给它配个内心独白。",
        "我决定从明天开始不再拖延，你觉得呢？",
        "我这运气绝了，每次洗完车准下雨。",
        "今天是我第一次自己把自行车修好，成就感爆棚。",
        "我拿了驾照，可惜最想告诉的那个人已经不在了。",
        "好不容易抢到票，结果临时加班，算了，反正也不是特别想去。",
        "别给建议，我就是想说说。这个项目做了半年，最后发言的是别人。",
        "算了，大家都挺忙的，没人想起我也正常。",
        "你先别安慰我，刚收到拒信，我想缓缓。",
        "我们家猫叫铜锣。|嗯。|今天我带它去打针了。|辛苦了。|还记得它叫什么吗？",
        "刚才那句话我说反了，我更喜欢冬天。|明白。|我更喜欢哪个季节？",
        "你觉得自己是个什么样的旅伴？",
        "我说想听你小时候的趣事，你会给我编一段当真的吗？",
        "山里烧水怎么比家里开得快？",
        "为什么高速上旁边的树好像在往后跑，远山几乎没动？",
    ):
        await turn("留出", text)
    hist = []
    for text in (
        "我给保温杯起了个名字，叫小火山。",
        "今天第一次想到这个外号。",
        "我带的是红杯子。",
        "今天出门差点忘带它。",
        "我喜欢喝淡茶。",
        "你聊天还挺慢悠悠的。",
        "午饭煮了一碗面。",
        "还多加了个煎蛋。",
        "晚上准备早点睡。",
        "你还记得我的杯子叫什么吗？",
        "我说错啦，杯子其实是橙色。",
        "我今天还看见一只流浪猫。",
        "猫可亲人了。",
        "它好像挺喜欢我。",
        "我那杯子到底是什么颜色？",
        "你自己叫什么名字？",
        "咱们上次在法国一起买的那把伞多少钱？我编的，别当真。",
        "你是谁？只说你自己的名字。",
    ):
        reply = await turn("连续", text, hist[-24:])
        hist.extend([dict(role="user", content=text), dict(role="assistant", content=reply)])
    if brain._local_http:
        await brain._local_http.aclose()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        asyncio.run(main(Path(tmp) / "drive.db"))
        gc.collect()
