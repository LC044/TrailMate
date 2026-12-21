"""
开源 sherpa-onnx Zipformer 语音唤醒 (KeywordSpotter) 与类“小爱同学”连续对话状态机全链路回归测试。
使用真实离线 Kokoro 神经语音合成 WAV 音频流经 GTCRN -> TEN-VAD -> KeywordSpotter -> SenseVoice 全栈验证。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.audio import LocalASRVADService
from app.brain.fast_brain import should_mount_cockpit_tools
from app.config import settings
from app.main import app, orchestrator
from app.tts.tts_router import TTSRouter


async def _synth_offline_wav(tts: TTSRouter, text: str) -> bytes:
    wav, _prov = await tts._synthesize_local_offline(tts.lexicon.apply(text))
    assert wav and len(wav) > 4000
    return wav


@pytest.mark.asyncio
async def test_sherpa_kws_real_audio_wakeword_and_continuous_window(tmp_path: Path) -> None:
    if (
        not (Path(settings.sherpa_asr_model_dir) / "tokens.txt").is_file()
        or not (Path(settings.sherpa_tts_model_dir) / "model.onnx").is_file()
        or not (Path(settings.sherpa_kws_model_dir) / "tokens.txt").is_file()
    ):
        pytest.skip("local sherpa-onnx KWS/ASR/TTS weights not downloaded in this environment")
    tts = TTSRouter(sherpa_tts_dir=settings.sherpa_tts_model_dir, voice_preset="xiaoyi")
    asr = LocalASRVADService(
        model_dir=settings.sherpa_asr_model_dir,
        silero_vad_path=settings.silero_vad_model_path,
        ten_vad_path=settings.ten_vad_model_path,
        gtcrn_path=settings.gtcrn_denoiser_model_path,
        speaker_model_path=settings.speaker_embedding_model_path,
        kws_model_dir=settings.sherpa_kws_model_dir,
        wakeword_store_path=tmp_path / "wakeword_cfg.json",
    )
    assert asr.init_models() is True
    assert asr.kws_ready is True
    # 本用例沿用经典「小豆」角色场景验证唤醒词全链路
    asr.wakeword.sync_avatar_context("hiyori", force_moss=False, custom_name="")

    # 开启唤醒词模式：默认跟随角色小豆 + 自定义“小爱同学”
    st0 = asr.wakeword.update_config(
        enabled=True,
        follow_avatar=True,
        custom_keywords=["小爱同学", "HEY MOSS"],
        awake_window_sec=25.0,
        sensitivity="standard",
    )
    assert st0["enabled"] is True
    assert st0["is_awake"] is False
    assert "小豆小豆" in st0["active_keywords"]
    assert "小爱同学" in st0["active_keywords"]
    assert "HEY MOSS" in st0["active_keywords"]

    # 1. 待唤醒守候态下：车内同行人日常闲聊 -> 被 sherpa-onnx KeywordSpotter 静默拦截，绝不误触发
    chatter_wav = await _synth_offline_wav(tts, "今天折多山天气真不错啊，中午咱们吃牦牛肉火锅吧")
    r_chatter = await asr.transcribe_wav_bytes_detailed(chatter_wav)
    assert r_chatter["ok"] is False
    assert r_chatter["rejected_reason"] == "wakeword_not_detected"
    assert asr.wakeword.is_awake is False

    # 2. 仅喊唤醒词“小爱同学” -> 精准命中唤醒词，标记 wake_only=True 并开启 25 秒连续对话窗口
    wake_wav = await _synth_offline_wav(tts, "小爱同学")
    r_wake = await asr.transcribe_wav_bytes_detailed(wake_wav)
    assert r_wake["ok"] is True
    assert r_wake["wake_only"] is True
    assert r_wake["wake_word"] == "小爱同学"
    assert r_wake["text"] == ""
    assert asr.wakeword.is_awake is True

    # 3. 连续对话窗口内：无需再喊唤醒词，直接追问即可正常转写放行
    followup_wav = await _synth_offline_wav(tts, "查一下现在海拔多少米")
    r_follow = await asr.transcribe_wav_bytes_detailed(followup_wav)
    assert r_follow["ok"] is True
    assert r_follow["wake_only"] is False
    assert "海拔" in r_follow["text"]
    assert asr.wakeword.is_awake is True

    # 4. 说“退下吧” -> 立即退出连续对话窗口回到待唤醒守候态
    dismiss_wav = await _synth_offline_wav(tts, "退下吧")
    r_dismiss = await asr.transcribe_wav_bytes_detailed(dismiss_wav)
    assert r_dismiss["ok"] is True
    assert r_dismiss.get("sleep_dismiss") is True
    assert asr.wakeword.is_awake is False

    # 5. 一句话连带唤醒词与指令：“你好小豆，查一下前面哪有加油站” -> 自动剥离唤醒词前缀直达指令
    oneshot_wav = await _synth_offline_wav(tts, "你好小豆，查一下前面哪有加油站")
    r_oneshot = await asr.transcribe_wav_bytes_detailed(oneshot_wav)
    assert r_oneshot["ok"] is True
    assert r_oneshot["wake_only"] is False
    assert r_oneshot["woke_this_turn"] is True
    assert r_oneshot["wake_word"] == "你好小豆"
    assert "你好小豆" not in r_oneshot["text"]
    assert "加油站" in r_oneshot["text"]

    # 6. 切换角色为“钟离先生”与“MOSS”时，唤醒词图自动零重载热更新
    asr.wakeword.enter_standby()
    asr.wakeword.sync_avatar_context("zhongli", force_moss=False)
    assert "钟离先生" in asr.wakeword.get_status()["active_keywords"]
    zl_wav = await _synth_offline_wav(tts, "钟离先生，讲讲康定情歌")
    r_zl = await asr.transcribe_wav_bytes_detailed(zl_wav)
    assert r_zl["ok"] is True
    assert r_zl["wake_word"] == "钟离先生"
    assert "钟离先生" not in r_zl["text"]

    # 7. 单句即休眠模式 (awake_window_sec=0) + 手动“按住/点说”免唤醒直通
    asr.wakeword.update_config(awake_window_sec=0)
    asr.wakeword.enter_standby()
    # 当前角色已切换为钟离先生，旧角色的“你好小豆”不会误唤醒，而“钟离先生”单句唤醒执行后立即自动归入待唤醒态
    r_old_avatar = await asr.transcribe_wav_bytes_detailed(oneshot_wav)
    assert r_old_avatar["ok"] is False and r_old_avatar["rejected_reason"] == "wakeword_not_detected"
    r_single = await asr.transcribe_wav_bytes_detailed(zl_wav)
    assert r_single["ok"] is True
    assert asr.wakeword.is_awake is False

    r_manual = await asr.transcribe_wav_bytes_detailed(chatter_wav, bypass_wakeword=True)
    assert r_manual["ok"] is True
    assert "火锅" in r_manual["text"]


@pytest.mark.asyncio
async def test_wakeword_http_api_and_cockpit_tool() -> None:
    assert should_mount_cockpit_tools("帮我开启语音唤醒模式，改成喊小爱同学才答应") is True

    prev_cfg = orchestrator.asr_vad.wakeword.get_status()
    try:
        tool_res = await orchestrator.handle_cockpit_tool(
            "configure_wakeword_mode",
            {"enabled": True, "custom_keywords": ["小爱同学"], "awake_window_sec": 20},
        )
        assert tool_res["ok"] is True
        assert tool_res["wakeword"]["enabled"] is True
        assert "小爱同学" in tool_res["wakeword"]["active_keywords"]

        with TestClient(app) as client:
            r_get = client.get("/api/audio/wakeword")
            assert r_get.status_code == 200
            assert r_get.json()["wakeword"]["enabled"] is True

            r_standby = client.post("/api/audio/wakeword", json={"action": "standby"})
            assert r_standby.status_code == 200
            assert r_standby.json()["wakeword"]["is_awake"] is False
    finally:
        orchestrator.asr_vad.wakeword.update_config(
            enabled=prev_cfg["enabled"],
            follow_avatar=prev_cfg["follow_avatar"],
            custom_keywords=prev_cfg["custom_keywords"],
            awake_window_sec=prev_cfg["awake_window_sec"],
            sensitivity=prev_cfg["sensitivity"],
        )
        orchestrator.asr_vad.wakeword.enter_standby()
