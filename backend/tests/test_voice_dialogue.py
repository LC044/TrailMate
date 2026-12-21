import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.audio import LocalASRVADService
from app.audio.dialogue import addressed, repair, resume_requested
from app.main import TrailMateOrchestrator, orchestrator, post_transcribe_wav
from app.memory import WorkingMemory, ensure_trip
from app.tts.tts_router import prosody


def test_cabin_modes():
    def accepts(text, mode="group", explicit=False, follow_up=False):
        return addressed(text, ["小豆"], mode, explicit=explicit, follow_up=follow_up)

    assert accepts("你好，小豆，前面有加油站吗？")
    assert not accepts("老婆你看看前面的饭店", follow_up=True)
    assert not accepts("今天天气怎么样")
    assert accepts("第二个", follow_up=True)
    assert not accepts("第二个", "quiet", follow_up=True)
    assert accepts("继续说", "quiet", explicit=True)
    assert accepts("你觉得呢", "solo")


def test_corrections_and_continuation_are_narrow():
    assert repair("我们去康定……不对，去新都桥。") == "我们去新都桥。"
    assert repair("今天不去康定，改去新都桥") == "今天不去康定，改去新都桥"
    assert repair("这个方案不对，去问问他") == "这个方案不对，去问问他"
    assert resume_requested("接着刚才的讲")
    assert not resume_requested("继续说一下明天的行程")
    assert prosody("care")[0] < prosody("warn")[0] == 1 < prosody("excited")[0]


def test_preview_is_read_only_and_fails_closed(tmp_path, monkeypatch):
    service = LocalASRVADService(model_dir=str(tmp_path))
    service.sherpa_ready = True
    decode = Mock(return_value=("我想想", "neutral"))
    monkeypatch.setattr(service, "_decode", decode)
    pcm = bytes(24000)
    assert service.preview(pcm) == {"text": "我想想"}
    assert service._last_pcm16_wav is None
    service.voiceprint_enabled = True
    assert not service.preview(pcm)
    assert not service.preview(bytes(192002))
    assert decode.call_count == 1


def test_ordinary_turn_waits_for_playback(tmp_path):
    db = tmp_path / "dialog.db"
    ensure_trip(db, "demo")
    wm = WorkingMemory(db, "demo")
    uid = wm.begin_assistant_turn(1, require_ack=True)
    wm.add_planned_sentence(uid, "第一句。")
    wm.add_planned_sentence(uid, "第二句。")
    wm.finish_generation()
    assert not wm.get_context_messages()
    assert not wm.ack_sentence(uid, 9)
    assert wm.ack_sentence(uid, 0)
    assert not wm.ack_sentence(uid, 0)
    assert wm.unplayed() == ["第二句。"]
    assert wm.interrupt_active_turn()["spoken_text"] == "第一句。"
    wm.append_user_turn("继续说", 1)
    uid = wm.begin_assistant_turn(1, require_ack=True)
    wm.add_planned_sentence(uid, "第二句。")
    wm.finish_generation()
    wm.ack_sentence(uid, 0)
    assert wm.get_context_messages()[-1]["content"] == "第二句。"
    assert not wm.unplayed()


@pytest.mark.asyncio
async def test_stale_uploads_do_not_submit(monkeypatch):
    monkeypatch.setattr(orchestrator, "voice_requests", type(orchestrator.voice_requests)())
    started = asyncio.Event()
    allow = asyncio.Event()

    async def decode(audio, **kw):
        if audio == b"old":
            started.set()
            await allow.wait()
        return {"ok": True, "text": audio.decode()}

    monkeypatch.setattr(orchestrator.asr_vad, "transcribe_wav_bytes_detailed", decode)
    submit = AsyncMock()
    monkeypatch.setattr(orchestrator, "submit_dialogue", submit)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))

    async def send(seq, audio, mode="solo"):
        return await post_transcribe_wav(request, client="test", seq=seq, mode=mode,
                                         file=SimpleNamespace(read=AsyncMock(return_value=audio)), source="handsfree")

    first = asyncio.create_task(send(1, b"old"))
    await started.wait()
    assert (await send(2, b"new"))["ok"]
    allow.set()
    assert (await first)["rejected_reason"] == "superseded"
    assert (await send(2, b"duplicate"))["rejected_reason"] == "superseded"
    assert (await send(3, b"chatter", "quiet"))["rejected_reason"] == "not_addressed"
    assert submit.await_count == 1 and submit.await_args.args == ("new",)


@pytest.mark.asyncio
async def test_resume_uses_audio_without_running_tools(monkeypatch, tmp_path):
    app = TrailMateOrchestrator()
    db = tmp_path / "dialog.db"
    ensure_trip(db, "demo")
    app.working_memory = WorkingMemory(db, "demo")
    app.clients = {Mock()}
    app.broadcast = AsyncMock()
    app._stream_sentence_to_hud = AsyncMock()
    monkeypatch.setattr(app, "_sync_blackboard", lambda: {})
    app.blackboard.cognitive_load = "low"
    uid = app.working_memory.begin_assistant_turn(1, require_ack=True)
    app.working_memory.add_planned_sentence(uid, "已播出。")
    app.working_memory.add_planned_sentence(uid, "尚未播放。")
    app.working_memory.ack_sentence(uid, 0)
    await app.interrupt_speaking()
    await app.submit_dialogue("继续说")
    await app._speak_task
    assert app._stream_sentence_to_hud.await_args.args[2:] == ("尚未播放。", "local_resume")

@pytest.mark.asyncio
async def test_real_local_preview_and_lock(tmp_path):
    import wave
    from pathlib import Path
    from app.config import settings

    sample = Path(settings.sherpa_asr_model_dir) / "test_wavs" / "zh.wav"
    if not sample.exists() or not Path(settings.speaker_embedding_model_path).exists():
        pytest.skip("Requires SenseVoice test audio and 3D-Speaker")
    service = LocalASRVADService(model_dir=settings.sherpa_asr_model_dir,
                                 speaker_model_path=settings.speaker_embedding_model_path,
                                 voiceprint_store_path=tmp_path / "test.json")
    assert service.init_models()
    assert (await service.enroll_voiceprint_wav_bytes(sample.read_bytes()))["ok"]
    with wave.open(str(sample)) as wav:
        assert wav.getframerate() == 16000
        pcm = wav.readframes(16000 * 3)
    before = service._last_pcm16_wav
    assert service.preview(pcm)["text"]
    assert service._last_pcm16_wav == before


@pytest.mark.asyncio
async def test_speech_tone_reaches_engine(monkeypatch):
    app = TrailMateOrchestrator()
    app.broadcast = AsyncMock()
    tones = []

    async def stream(*args, **kw):
        tones.append(kw["tone"])
        yield b"audio", "audio/wav", "mock"

    monkeypatch.setattr(app.tts, "synthesize_sentence_stream", stream)
    for load in ("low", "high"):
        app.blackboard.cognitive_load = load
        await app._stream_sentence_to_hud("test", 0, "我在听。", "test", tone="care")
    assert tones == ["care", ""]

def test_quiet_listener_preserves_alarms_and_hazards():
    app = TrailMateOrchestrator()
    gate = app.gatekeeper
    gate.blackboard.cognitive_load = "low"
    # Isolate listener muting from the previous test trip’s persisted speech cooldown.
    gate.last_proactive_mono = 0
    gate.quiet_listeners.update({"tablet", "desktop"})
    gate.quiet_listeners.discard("tablet")
    assert not gate.can_emit_proactive("P1", kind="chat")
    assert not gate.can_emit_proactive("P2", kind="travel_story")
    assert gate.can_emit_proactive("P0")
    assert gate.can_emit_proactive("P1", kind="parking_alarm")
    gate.quiet_listeners.clear()
    assert gate.can_emit_proactive("P1", kind="chat")

@pytest.mark.asyncio
async def test_browser_transcript_path(monkeypatch):
    import httpx
    from app.main import app
    from app.audio.dialogue import VoiceRequests

    monkeypatch.setattr(orchestrator, "voice_requests", VoiceRequests())
    submit = AsyncMock()
    decode = AsyncMock(return_value={"ok": False, "rejected_reason": "voiceprint_mismatch"})
    monkeypatch.setattr(orchestrator, "submit_dialogue", submit)
    asr = orchestrator.asr_vad
    monkeypatch.setattr(asr, "transcribe_wav_bytes_detailed", decode)
    monkeypatch.setattr(asr, "voiceprint_enabled", False)
    monkeypatch.setattr(asr.wakeword, "enabled", False)
    monkeypatch.setattr(asr, "_last_pcm16_wav", b"previous")
    url = "/api/audio/transcribe"
    data = {"client": "browser", "browser_text": "今天去哪儿", "browser_emotion": "happy"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post(url, data=dict(data, seq=1))
        assert r.json()["ok"] and not decode.called
        assert submit.await_args.kwargs["voice_emotion"] == "happy"
        assert asr._last_pcm16_wav is None
        asr.voiceprint_enabled = True
        r = await client.post(url, data=dict(data, seq=2))
        assert r.json()["rejected_reason"] == "audio_required"
        r = await client.post(url, data=dict(data, seq=3), files={"file": ("voice.wav", b"test")})
        assert r.json()["rejected_reason"] == "voiceprint_mismatch"
        assert decode.await_args.kwargs["browser_result"][1] == "happy"
        assert submit.await_count == 1
