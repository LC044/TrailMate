"""Streaming dialogue tests without microphones, model downloads or network calls."""
from types import SimpleNamespace

import pytest

from app.brain.fast_brain import FastBrain, split_speech_buffer
from app.tts.tts_router import TTSRouter


@pytest.mark.parametrize("stream", [
    ["好呀，", "今天路上很凉快，", "带件外套。", "继续走吧！"],
    ["好呀，今天路上很凉快，带件外套。继续走吧！"],
])
def test_first_phrase_survives_token_boundaries(stream):
    tail, spoken = "", []
    for delta in stream:
        ready, tail = split_speech_buffer(tail + delta, first=not spoken)
        spoken.extend(ready)
    assert spoken == ["好呀，今天路上很凉快，", "带件外套。", "继续走吧！"]
    assert not tail


def test_numbers_and_later_clauses_stay_intact():
    text = "当前路段海拔是3,500米"
    assert split_speech_buffer(text, True) == ([], text)
    assert split_speech_buffer("路上有点冷了，带件外套。", False) == (["路上有点冷了，带件外套。"], "")


@pytest.mark.parametrize("opening", ["嘿！", "嗯。", "好呀！", "哇！嘿！"])
def test_short_greeting_waits_for_content_across_chunks(opening):
    assert split_speech_buffer(opening, True) == ([], opening)
    clause = opening + "前面就是新都桥，"
    assert split_speech_buffer(clause, True) == ([clause], "")
    assert split_speech_buffer(clause + "真漂亮！", True) == ([clause, "真漂亮！"], "")
    assert split_speech_buffer(opening + "到了。", True) == ([opening + "到了。"], "")


def test_short_warnings_do_not_wait():
    assert split_speech_buffer("停车！", True) == (["停车！"], "")
    assert split_speech_buffer("好呀！", False) == (["好呀！"], "")


async def test_fast_voice_preserves_sentence_tail(monkeypatch):
    monkeypatch.setattr(TTSRouter, "_init_sherpa_tts", lambda self: None)
    tts = TTSRouter()
    tts.sherpa_tts_ready = tts._is_kokoro = True
    monkeypatch.setattr(tts, "_run_sherpa_tts", lambda text, preset: text.encode())
    text = "我们快到下一个服务区了，可以先去那里休息一下。"
    packets = [item async for item in tts.synthesize_sentence_stream(text)]
    assert b"".join(item[0] for item in packets).decode() == text
    assert [item[1] for item in packets] == ["audio/wav;part=1", "audio/wav"]
    tts.cosyvoice_ready = True
    assert not tts._prefer_fast_voice("xiaoyi")
    tts.cosyvoice_ready = False
    assert not tts._prefer_fast_voice("moss")
    tts.preferred_engine = "remote_cosyvoice"
    assert not tts._prefer_fast_voice("xiaoyi")
    tts.preferred_engine = "auto"
    tts.custom_remote_tts_url = "http://localhost:9880/tts"
    assert not tts._prefer_fast_voice("xiaoyi")


@pytest.mark.parametrize("available", [True, False])
async def test_dialogue_falls_back_only_after_both_models_fail(monkeypatch, available):
    monkeypatch.setattr("app.brain.fast_brain.build_system_prompt", lambda **kw: "test")
    calls = []
    async def stream(**kw):
        calls.append(kw["model"])
        if kw["model"] == "cloud" or not available:
            raise TimeoutError
        yield "模型生成的回复。"

    def endpoint(model):
        return SimpleNamespace(model=model, base_url="", api_key="", timeout_sec=1,
                               is_local=model == "local", enable_tools=True)

    router = SimpleNamespace(resolve_cloud_endpoint=lambda *a, **kw: endpoint("cloud"),
                             resolve_local_endpoint=lambda *a, **kw: endpoint("local"))
    brain = SimpleNamespace(llm_router=router, network_tier="L1", _resolved_local_model="local",
                            _build_deterministic_facts=lambda *args: "", _stream_openai_compatible=stream,
                            _build_resilient_companion_fallback=lambda **kw: ("happy", ["离线兜底"]))
    replies = [text async for text, _ in FastBrain.stream_reply(brain, "沿途有什么景色", None, [], {})]
    assert calls == ["cloud", "local"]
    assert replies == (["模型生成的回复。"] if available else ["离线兜底"])
