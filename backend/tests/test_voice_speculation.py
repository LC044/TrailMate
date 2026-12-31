import asyncio
from unittest.mock import AsyncMock

import pytest

from app.audio.speculation import casual, loopback
from app.brain.llm_router import ResolvedLLMEndpoint


@pytest.fixture
def cabin(tmp_path, monkeypatch):
    from app import main
    from app.config import Settings
    from app.database import migrate_database

    path = tmp_path / "preview.sqlite"
    monkeypatch.setattr(Settings, "db_path", property(lambda _: path))
    migrate_database(path)
    c = main.TrailMateOrchestrator()
    monkeypatch.setattr(main, "orchestrator", c)
    monkeypatch.setattr(c, "_sync_blackboard", dict)
    c.blackboard.cognitive_load = "low"
    c.asr_vad.voiceprint_enabled = False
    c.asr_vad.wakeword.enabled = False
    c.fast_brain.network_tier = "L1"
    c.broadcast = AsyncMock()
    ep = ResolvedLLMEndpoint("chat", "http://127.0.0.1:11434/v1", "ollama", "qwen3.5:9b", "local", True, True, True, 30)
    monkeypatch.setattr(c.llm_router, "resolve_cloud_endpoint", lambda *a, **k: ep)
    c.tts.preferred_engine = "remote_cosyvoice"
    c.tts.custom_remote_tts_url = "http://127.0.0.1:19880/tts"
    return c


async def test_commit(cabin, monkeypatch):
    from app import main
    text = "我家猫在沙发上睡着了。"
    calls = []

    async def model(**kw):
        assert not kw["enable_tools"]
        calls.append(kw["sys_prompt"])
        await kw["on_emotion"]("happy", "local")
        yield "它一定很舒服。"

    async def audio(*args):
        calls.append("tts")
        yield b"sound", "audio/wav"

    monkeypatch.setattr(cabin.fast_brain, "_stream_openai_compatible", model)
    monkeypatch.setattr(cabin.tts, "_stream_cosyvoice2_chunks", audio)
    assert await main.post_prepare("mic", 1, text, False) == {"ok": True}
    draft = cabin._draft
    await asyncio.sleep(0.01)
    assert len(calls) == 2
    cabin.broadcast.assert_not_called()
    request = AsyncMock()
    request.is_disconnected.return_value = False
    await main.post_transcribe_wav(request, "mic", 1, "solo", None, "handsfree", text, prepared=True)
    await cabin._speak_task
    assert draft.used
    assert len(calls) == 2
    assert cabin._draft is None


@pytest.mark.parametrize("text", ["提醒我讲个笑话", "我喜欢这条路线", "改去好玩的地方", "我想聊天但是", "超车好玩吗"])
def test_unsafe_partial(text):
    assert not casual(text)


async def test_cancel_before_and_during_inference(cabin, monkeypatch):
    from app import main
    text = "陪我聊聊吧。"
    stopped = asyncio.Event()
    started = asyncio.Event()

    async def slow(**kw):
        try:
            started.set()
            await asyncio.sleep(10)
            yield "迟到的回答"
        finally:
            stopped.set()

    monkeypatch.setattr(cabin.fast_brain, "_stream_openai_compatible", slow)
    await main.post_prepare("a", 1, "", True)
    assert not (await main.post_prepare("a", 1, text, False))["ok"]
    assert (await main.post_prepare("a", 2, text, False))["ok"]
    await asyncio.wait_for(started.wait(), 1)
    await main.post_prepare("a", 1, "", True)
    assert cabin._draft.voice_id == "a:2"
    await main.post_prepare("a", 2, "", True)
    await asyncio.wait_for(stopped.wait(), 1)
    assert cabin._draft is None
    cabin.broadcast.assert_not_called()


async def test_no_cloud_or_busy(cabin, monkeypatch):
    from app import main
    assert not loopback("http://localhost.example.com/v1")
    assert not loopback("http://127.0.0.1@external.example/v1")
    cabin.blackboard.cognitive_load = "high"
    assert not (await main.post_prepare("a", 1, "陪我聊聊吧。", False))["ok"]
    cabin.blackboard.cognitive_load = "low"
    ep = ResolvedLLMEndpoint("chat", "https://example.com/v1", "", "model", "cloud", False, True, True, 30)
    monkeypatch.setattr(cabin.llm_router, "resolve_cloud_endpoint", lambda *a, **k: ep)
    assert not (await main.post_prepare("a", 2, "陪我聊聊吧。", False))["ok"]
    assert cabin._draft is None


async def test_final_changes(cabin, monkeypatch):
    from app import main
    submit = AsyncMock()
    monkeypatch.setattr(cabin, "submit_dialogue", submit)
    request = AsyncMock()
    request.is_disconnected.return_value = False
    await main.post_prepare("a", 1, "陪我聊聊吧。", False)
    draft = cabin._draft
    await main.post_transcribe_wav(request, "a", 1, "solo", None, "handsfree", "讲个笑话吧。", prepared=True)
    assert draft.closed and not draft.used
    assert "preview" not in submit.await_args.kwargs


@pytest.mark.parametrize("changed", [True, False])
async def test_prompt_changed_or_draft_failed(cabin, changed):
    from app.audio.speculation import ReplyDraft
    draft = ReplyDraft("a:1", 1, "聊天", cabin.tts)
    params = dict(base_url="http://localhost/v1", model="m", provider_tag="local",
                  sys_prompt="before", user_text="聊天", working_context=[],
                  enable_tools=False, image_data_url=None, on_emotion=None)

    async def preview(**kwargs):
        if not changed:
            raise TimeoutError()
        yield "old"

    async def normal(**kwargs):
        yield "new"

    draft.prime(preview, params)
    if changed:
        params["sys_prompt"] = "after"
    assert [s async for s in draft.stream(normal, params)] == ["new"]
    draft.close()


@pytest.mark.parametrize("mode", ["ready", "failed", "voice_changed"])
async def test_first_audio_and_tail(cabin, monkeypatch, mode):
    from app import main
    ready = asyncio.Event()
    emitted = []

    async def model(**kw):
        yield "窗外真美。"

    async def audio(*args):
        ready.set()
        if mode == "failed":
            raise TimeoutError()
        emitted.append("first")
        yield b"one", "audio/wav;part=1"
        emitted.append("tail")
        yield b"two", "audio/wav"

    async def normal():
        yield b"normal", "audio/wav", "fallback"

    monkeypatch.setattr(cabin.fast_brain, "_stream_openai_compatible", model)
    monkeypatch.setattr(cabin.tts, "_stream_cosyvoice2_chunks", audio)
    await main.post_prepare("a", 1, "陪我聊聊吧。", False)
    draft = cabin._draft
    await asyncio.wait_for(ready.wait(), 1)
    assert "tail" not in emitted
    cabin.broadcast.assert_not_called()
    if mode == "voice_changed":
        cabin.tts.voice_preset = "moss"
    draft.used = True
    chunks = [data async for data, _, _ in draft.packets("窗外真美。", normal)]
    assert chunks == ([b"one", b"two"] if mode == "ready" else [b"normal"])
    cabin.discard_draft()


async def test_expire(cabin, monkeypatch):
    from app import main

    async def slow(**kw):
        await asyncio.sleep(10)
        yield "不应播报"

    monkeypatch.setattr(cabin.fast_brain, "_stream_openai_compatible", slow)
    await main.post_prepare("a", 1, "陪我聊聊吧。", False)
    draft = cabin._draft
    await asyncio.sleep(2.1)
    assert cabin._draft is None and draft.reply.task.cancelled()
    cabin.broadcast.assert_not_called()
