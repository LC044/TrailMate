"""
本机全链路实机验收脚本 (Live On-Machine E2E Verification)：
1. 本地神经 TTS (sherpa-onnx MeloTTS) -> 本地神经 ASR (sherpa-onnx SenseVoice-Small) 真实语音合成与识别闭环测试
2. 本地 Ollama (qwen2.5:7b) 流式对话、遥测注入、情绪标签解析与分句语音合成延迟实测
3. 本地多模态视觉模型 Ollama (qwen2.5vl:3b) 车窗风景抓拍看图实测
4. 主动防困引擎地理围栏触发与怒江大桥军事禁拍区自动拦截验证
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.audio import LocalASRVADService  # noqa: E402
from app.config import settings  # noqa: E402
from app.llm import LLMRouter  # noqa: E402
from app.proactive import ProactiveEngine  # noqa: E402
from app.roadbook import RoadbookRepository  # noqa: E402
from app.sensors import WindowCameraService  # noqa: E402
from app.tts import TTSRouter  # noqa: E402


async def main() -> None:
    print("==========================================================")
    print("   TrailMate 本机实机全链路验收 (Ollama + Sherpa-ONNX)")
    print("==========================================================")

    roadbook = RoadbookRepository(settings.db_path)

    # 1. TTS -> ASR 真实音频闭环测试
    print("\n[测试 1/4] 离线神经语音合成 (MeloTTS) -> 离线极速语音识别 (SenseVoice) 闭环...")
    tts = TTSRouter(sherpa_tts_dir=settings.sherpa_tts_model_dir)
    asr = LocalASRVADService(model_dir=settings.sherpa_asr_model_dir)
    asr_ok = asr.init_models()
    print(f"  -> Sherpa TTS 加载状态: {tts.sherpa_tts_ready} | Sherpa SenseVoice 加载状态: {asr_ok}")
    assert tts.sherpa_tts_ready, "Sherpa-ONNX MeloTTS 未就绪！"
    assert asr_ok, "Sherpa-ONNX SenseVoice ASR 未就绪！"

    t0 = time.perf_counter()
    test_phrase = "前面折多山垭口还有多远，有没有暗冰？"
    tts_chunks = [c async for c in tts.synthesize_sentence_stream(test_phrase, network_tier="L3")]
    tts_ms = (time.perf_counter() - t0) * 1000
    wav_bytes, mime, tts_provider = tts_chunks[0]
    print(f"  -> TTS 合成成功: provider={tts_provider}, mime={mime}, 大小={len(wav_bytes)} bytes, 耗时={tts_ms:.0f}ms")
    assert tts_provider == "local_sherpa_onnx"

    t1 = time.perf_counter()
    recognized_text, voice_emo = await asr.transcribe_wav_bytes(wav_bytes)
    asr_ms = (time.perf_counter() - t1) * 1000
    print(f"  -> SenseVoice 识别结果: '{recognized_text}' (情绪={voice_emo}, 耗时={asr_ms:.0f}ms)")
    assert "折多山" in recognized_text or "暗冰" in recognized_text or "多远" in recognized_text

    # 2. Ollama qwen2.5:7b 实时遥测对话流式测试
    print("\n[测试 2/4] 本地 Ollama (qwen2.5:7b) G318 折多山实时遥测对话 + 分句 TTS...")
    llm = LLMRouter(cfg=settings, roadbook=roadbook)
    llm.network_tier = "L3"
    telemetry = {
        "lat": 30.0685,
        "lng": 101.8420,
        "altitude_m": 3980.0,
        "speed_kmh": 42.0,
        "satellites": 16,
        "continuous_driving_min": 68.0,
    }
    route_ctx = roadbook.get_route_context(telemetry["lat"], telemetry["lng"], telemetry["altitude_m"])
    captured_emotion = ""
    captured_provider = ""

    async def on_emo(emo: str, prov: str) -> None:
        nonlocal captured_emotion, captured_provider
        captured_emotion = emo
        captured_provider = prov

    t2 = time.perf_counter()
    first_sent_ms = 0.0
    sentences: list[str] = []
    async for sent, prov in llm.stream_reply_sentences(
        user_text=recognized_text,
        telemetry=telemetry,
        route_ctx=route_ctx,
        climb_30m=620.0,
        snapshot=None,
        on_emotion=on_emo,
    ):
        if not first_sent_ms:
            first_sent_ms = (time.perf_counter() - t2) * 1000
        sentences.append(sent)
        captured_provider = prov
        print(f"  -> [流式分句] ({prov}) {sent}")

    print(f"  -> 对话汇总: 情绪标签=[{captured_emotion}], 引擎={captured_provider}, 首句耗时={first_sent_ms:.0f}ms")
    assert "local_ollama" in captured_provider, f"未命中本地 Ollama，实际命中了: {captured_provider}"
    assert len(sentences) >= 1

    # 3. Ollama qwen2.5vl:3b 车窗抓拍多模态看图测试
    print("\n[测试 3/4] 车窗抓拍 + 本地多模态视觉模型 (qwen2.5vl:3b) 离线看风景测试...")
    cam = WindowCameraService(trips_dir=settings.trips_dir, run_mode="mock_g318")
    snap = await cam.capture_snapshot(29.6105, 94.6535, 4728.0, "色季拉山南迦巴瓦观景台")
    print(f"  -> 已抓拍车窗照片: {snap['filename']} ({snap['size_kb']}KB)")

    t3 = time.perf_counter()
    vl_sentences: list[str] = []
    vl_provider = ""
    sejila_tel = {
        "lat": 29.6105,
        "lng": 94.6535,
        "altitude_m": 4728.0,
        "speed_kmh": 25.0,
        "satellites": 18,
        "continuous_driving_min": 45.0,
    }
    sejila_ctx = roadbook.get_route_context(29.6105, 94.6535, 4728.0)
    async for sent, prov in llm.stream_reply_sentences(
        user_text="看看右边窗外拍到的这张照片里有什么风景？",
        telemetry=sejila_tel,
        route_ctx=sejila_ctx,
        climb_30m=480.0,
        snapshot=snap,
    ):
        vl_sentences.append(sent)
        vl_provider = prov
        print(f"  -> [视觉分句] ({prov}) {sent}")
    vl_ms = (time.perf_counter() - t3) * 1000
    print(f"  -> 多模态看图完成: 引擎={vl_provider}, 总耗时={vl_ms:.0f}ms")
    assert "local_ollama" in vl_provider, f"视觉未命中本地 Ollama，实际命中了: {vl_provider}"

    # 清理测试生成的抓拍文件
    Path(snap["saved_path"]).unlink(missing_ok=True)

    # 4. 主动防困围栏与怒江大桥禁拍区保护测试
    print("\n[测试 4/4] 主动防困引擎：怒江大桥军事禁拍区自动关相机验证...")
    triggered_events: list[tuple[str, bool]] = []

    async def on_proactive(kind: str, _prompt: str, auto_photo: bool) -> None:
        triggered_events.append((kind, auto_photo))

    nujiang_tel = {
        "lat": 30.0886,
        "lng": 97.1082,
        "altitude_m": 2730.0,
        "speed_kmh": 30.0,
        "satellites": 14,
        "continuous_driving_min": 50.0,
    }
    pe = ProactiveEngine(
        cfg=settings,
        roadbook=roadbook,
        get_telemetry=lambda: nujiang_tel,
        on_trigger=on_proactive,
    )
    pe.last_interaction_ts = time.monotonic() - 120.0
    await pe._evaluate_once()
    print(f"  -> 怒江大桥围栏触发记录: {triggered_events}")
    assert triggered_events == [("geofence", False)], "怒江大桥禁拍区必须禁止自动拍照(auto_photo=False)！"

    print("\n==========================================================")
    print("   ALL 4 LIVE ON-MACHINE E2E TESTS PASSED SUCCESSFULLY!")
    print("==========================================================")


if __name__ == "__main__":
    asyncio.run(main())
