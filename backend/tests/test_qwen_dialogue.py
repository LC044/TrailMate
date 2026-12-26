import asyncio
from unittest.mock import AsyncMock

import pytest

from app.blackboard import WorldStateBlackboard
from app.brain.persona import QWEN_CHAT_STYLE, build_system_prompt
from app.brain.vision_scout import ManeuverAndVisionScout


def test_compact_chat_preserves_memory_and_custom_identity():
    bb = WorldStateBlackboard()
    prompt = build_system_prompt(
        bb,
        "昨日记忆",
        assistant_name="小艺",
        compact_chat=True,
        guide_snippets="自定义路书",
        trip_profile={"custom_persona_prompt": "轻声细语"},
    )
    assert prompt.startswith(QWEN_CHAT_STYLE)
    assert all(word in prompt for word in ("小艺", "昨日记忆", "自定义路书", "轻声细语"))
    for options in (
        {},
        {"compact_chat": True, "moss_mode": True},
        {"compact_chat": True, "male_buddy_mode": True},
    ):
        assert QWEN_CHAT_STYLE not in build_system_prompt(bb, "", **options)
    bb.persona_stance = "focused_buddy"
    assert QWEN_CHAT_STYLE not in build_system_prompt(bb, "", compact_chat=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("shutdown", [True, False])
async def test_scout_yields_only_child_request(shutdown):
    scout = ManeuverAndVisionScout(None, WorldStateBlackboard(), None, None, None, AsyncMock(), AsyncMock())
    started = asyncio.Event()

    async def wait_for_cancel(url):
        started.set()
        await asyncio.Event().wait()

    client = AsyncMock()
    client.post.side_effect = wait_for_cancel
    parent = asyncio.create_task(scout._periodic_post(client, "http://localhost"))
    await asyncio.wait_for(started.wait(), 1)
    if shutdown:
        parent.cancel()
        with pytest.raises(asyncio.CancelledError):
            await parent
    else:
        scout.yield_to_dialogue()
        assert await asyncio.wait_for(parent, 1) is None
    assert scout._periodic_request is None
    scout._is_busy_fn = lambda: True
    assert await scout._periodic_post(client, "http://localhost") is None
    client.post.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "local,utterance,tuned",
    [
        (True, "我好想念海边。", True),
        (False, "我好想念海边。", False),
        (True, "帮我换个声音", False),
    ],
)
async def test_profile_is_scoped_to_local_casual_chat(monkeypatch, local, utterance, tuned):
    from unittest.mock import Mock, patch
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint

    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "http://127.0.0.1:11434/v1", "ollama", "qwen3.5:9b", "test", local, True, True, 8
    )
    brain = FastBrain(None, None, None, llm_router=router)
    monkeypatch.setattr(brain, "_get_http_client", Mock())

    async def chunks():
        yield Mock(choices=[Mock(delta=Mock(tool_calls=None, content="[calm]好呀。"))])

    with patch("app.brain.fast_brain.AsyncOpenAI") as sdk:
        create = AsyncMock(return_value=chunks())
        sdk.return_value.chat.completions.create = create
        replies = [item async for item in brain.stream_reply(utterance, WorldStateBlackboard(), [], {})]
        assert replies[0][0] == "好呀。"
        params = create.await_args.kwargs
        assert (params["messages"][0]["content"].startswith(QWEN_CHAT_STYLE)) == tuned
        assert ("presence_penalty" in params) == tuned
        if tuned:
            assert (params["temperature"], params["top_p"], params["max_tokens"]) == (0.55, 0.85, 192)


@pytest.mark.parametrize("self_ref", ["auto", "first_person"])
def test_small_talk_keeps_avatar_and_vocative_out_of_the_scene(self_ref):
    def prompt(text):
        return build_system_prompt(
            WorldStateBlackboard(cognitive_load="medium"), "", compact_chat=True,
            assistant_name="小周", driver_address="老周", driver_address_mode="often",
            character_name="星瞳", conversation_text=text, assistant_self_ref=self_ref,
        )

    casual = prompt("终于下班了")
    assert "星瞳" not in casual and "老周" not in casual and "小周" in casual
    assert "老周" in prompt("我叫什么")


def test_trip_state_only_when_relevant():
    from app.brain.persona import DAILY_STYLE

    bb = WorldStateBlackboard()
    bb.current_section = "模拟路段甲"
    casual = build_system_prompt(bb, "喜欢热汤面", compact_chat=True, conversation_text="好想去海边吹吹风啊。")
    assert DAILY_STYLE in casual and "模拟路段甲" not in casual and "喜欢热汤面" in casual
    for utterance in ("这里叫什么", "前方有弯吗", "现在海拔多少", "前面是哪段路？\n接下来呢？"):
        context = build_system_prompt(bb, "", compact_chat=True, conversation_text=utterance)
        assert DAILY_STYLE not in context and "模拟路段甲" in context


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "你自己叫什么名字？",
    "九点半再过十五分钟是几点",
    "为什么高原上水开得快？",
    "今天什么都不想聊，陪我待一会儿就好。",
    "我今天还看见一只流浪猫。",
    "我没通过面试，先别安慰我。",
    "【旅伴闲聊】老照片。像忽然想到一样随口说一句，具体、有点趣味。只用陈述句，说完就停。",
])
async def test_deepseek_receives_original_dialogue(monkeypatch, text):
    from unittest.mock import Mock, patch
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint

    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "https://example.invalid/v1", "mock", "deepseek-v4-flash", "test", False, False, True, 8
    )
    brain = FastBrain(None, None, None, llm_router=router)
    monkeypatch.setattr(brain, "_get_http_client", Mock())
    history = [{"role": "user", "content": "给杯子取个名字。"}, {"role": "assistant", "content": "小火山。"}]

    async def chunks():
        yield Mock(choices=[Mock(delta=Mock(tool_calls=None, content="[calm]这句由云端生成。"))])

    with patch("app.brain.fast_brain.AsyncOpenAI") as sdk:
        create = AsyncMock(return_value=chunks())
        sdk.return_value.chat.completions.create = create
        replies = [item async for item in brain.stream_reply(
            text, WorldStateBlackboard(), history, {"memory_prompt": "昨天聊过茶杯"},
            prompt_state_getter=lambda: {"guide_snippets": "海边小路"},
        )]
        assert replies == [("这句由云端生成。", "chat_deepseek-v4-flash_l1")]
        params = create.await_args.kwargs
        assert not {"max_tokens", "top_p", "presence_penalty", "reasoning_effort"} & params.keys()
        messages = params["messages"]
        assert messages[1:-1] == history
        assert messages[-1]["content"] == ("老照片。" if text.startswith("【旅伴闲聊】") else text)
        prompt = messages[0]["content"]
        assert "昨天聊过茶杯" in prompt and "海边小路" in prompt
        assert all(term not in prompt for term in (QWEN_CHAT_STYLE, "六到十二", "110~190", "最多四十字"))
        if "九点半" in text:
            # Pure arithmetic needs no reminder tools or other side effects.
            assert "tools" not in params


@pytest.mark.asyncio
async def test_cloud_timeout_reselects_local_policy(monkeypatch):
    from unittest.mock import Mock
    from app.brain.fast_brain import FastBrain

    router = Mock()
    router.resolve_cloud_endpoint.return_value = Mock(is_local=False, model="deepseek-chat")
    router.resolve_local_endpoint.return_value = Mock(is_local=True, model="qwen3.5:9b")
    brain = FastBrain(None, None, None, llm_router=router)
    brain._resolved_local_model = "qwen3.5:9b"
    calls = []

    async def fail(**kwargs):
        calls.append(kwargs["model"])
        raise TimeoutError
        yield

    monkeypatch.setattr(brain, "_stream_openai_compatible", fail)
    replies = [item async for item in brain.stream_reply("你自己叫什么名字？", WorldStateBlackboard(), [], {}, assistant_name="阿梨")]
    assert calls == ["deepseek-chat"]
    assert replies == [("阿梨", "local_identity")]
