from unittest.mock import Mock, AsyncMock
import pytest

from app.brain.trip_math import calculate_trip_answer
from app.brain.fast_brain import FastBrain
from app.blackboard import WorldStateBlackboard


@pytest.mark.parametrize(
    ("query", "answer"),
    [
        ("九点一刻再过二十五分钟是几点？只说时间。", "9点40分"),
        ("十点四十八再过十七分钟是几点？只报时。", "11点05分"),
        ("23:58加5分钟是几点", "次日0点03分"),
        ("下午三点半提前两小时是几点？", "13点30分"),
        ("凌晨一点减去二小时是几点？", "前一天23点00分"),
        ("9点45分再过1小时20分钟是几点？", "11点05分"),
        ("三个人平摊一百零八，每人多少？只说结果。", "36元"),
        ("3人平摊100元每人多少元？", "约33.33元"),
        ("总共一百，早饭十八，晚饭四十，余额是多少？", "42元"),
        ("预算500元，油费238.75元，过路费20元，还剩多少钱？", "241.25元"),
        ("时速八十公里开两小时能跑多少公里", "160公里"),
        ("跑280公里，百公里油耗10升，需要多少油？", "28升"),
        ("行驶一百二十公里，百公里油耗八点五升，油价每升七点二元，油费多少元？", "73.44元"),
        ("时速60公里，开1.5小时能走多少公里", "90公里"),
    ],
)
def test_trip_math(query, answer):
    assert calculate_trip_answer(query) == answer


@pytest.mark.parametrize(
    "query",
    [
        "十点四十八再过十七分钟提醒我",
        "算一下我今天的油费",
        "9:75加3分钟是几点",
        "25点加1分钟是几点",
        "0人平摊50元每人多少",
        "3人平摊一百二每人多少",
        "跑280公里百公里油耗10升多少钱",
        "记账：三个人平摊一百零八每人多少",
        "9:加2分钟是几点",
        "时速90公里开2小时能跑多少公里，顺便帮我改道",
    ],
)
def test_decline_ambiguous_or_action(query):
    assert calculate_trip_answer(query) is None


@pytest.mark.asyncio
async def test_no_model_or_ledger_for_pure_calculation():
    router = Mock()
    router.resolve_cloud_endpoint.return_value = Mock(is_local=True, model="qwen3.5:9b")
    emotion = AsyncMock()
    brain = FastBrain(None, None, None, llm_router=router)
    assert [
        r
        async for r in brain.stream_reply("九点半再过十五分钟是几点", WorldStateBlackboard(), [], {}, on_emotion=emotion)
    ] == [("9点45分", "local_trip_math")]
    router.resolve_cloud_endpoint.assert_called_once()
    emotion.assert_awaited_once_with("calm", "local_trip_math")


@pytest.mark.parametrize(
    ("query", "answer"),
    [
        ("百公里油耗8升跑300公里需要多少油？", "24升"),
        ("一百公里，百公里油耗十升，需要多少升油？", "10升"),
        ("全程三百公里，开了一百二十公里，还剩多少公里？", "180公里"),
        ("200元四个人平摊，每人多少钱？", "50元"),
        ("跑了250公里，用了20升，百公里油耗是多少？", "8升"),
        ("跑了0公里，用了20升，百公里油耗是多少？", None),
    ],
)
def test_unit_order(query, answer):
    assert calculate_trip_answer(query) == answer
