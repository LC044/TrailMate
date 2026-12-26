"""
多级超拟真语音合成路由器 (TTSRouter)：
- L1 (4G/5G 良好):
  1. 若配置了火山引擎豆包流式大模型 TTS -> WebSocket 二进制流式协议 (首包 <200ms)
  2. 免 Key 开箱默认 -> Edge Neural 超拟真对话真人女声 (强制 IPv4 长连接池防国内 IPv6 超时，支持「灵动少女·晓伊 / 温柔真人·晓晓 / 陕味俏皮·晓妮」秒切)
- L2 / L3 (弱网 / 无人区完全断网):
  1. 自动优先加载本地 Kokoro-multi-lang-v1.0 82M 拟真多音色离线神经语音 (zf_xiaoyi sid=48 / zf_xiaoxiao sid=47 / zf_xiaoni sid=46)，彻底淘汰生硬朗读腔 MeloTTS！
  2. 兼容 MeloTTS 与 Windows SAPI5 终极保底，确保 100% 离线发声驱动 Live2D 口型。
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import os
import re
import socket
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from ..model_process import stop_process
from .pronunciation_lexicon import TTSPronunciationLexicon

VOICE_PRESET_MAP: dict[str, dict[str, Any]] = {
    "xiaoyi": {
        "label": "灵动少女·晓伊",
        "edge_voice": "zh-CN-XiaoyiNeural",
        "edge_rate": "+5%",
        "edge_pitch": "+2Hz",
        "kokoro_sid": 48,  # zf_xiaoyi
    },
    "xiaoxiao": {
        "label": "温柔真人·晓晓",
        "edge_voice": "zh-CN-XiaoxiaoNeural",
        "edge_rate": "+3%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 47,  # zf_xiaoxiao
    },
    "xiaoni": {
        "label": "西安乡党·晓妮",
        "edge_voice": "zh-CN-shaanxi-XiaoniNeural",
        "edge_rate": "+4%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 46,  # zf_xiaoni
        "kokoro_speed": 1.04,
    },
    "yunxi": {
        "label": "阳光少年·云希",
        "edge_voice": "zh-CN-YunxiNeural",
        "edge_rate": "+4%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 50,  # zm_yunxi 爽朗少年男声
        "kokoro_speed": 1.03,
    },
    "yunjian": {
        "label": "沉稳先生·云健",
        "edge_voice": "zh-CN-YunjianNeural",
        "edge_rate": "+0%",
        "edge_pitch": "-2Hz",
        "kokoro_sid": 49,  # zm_yunjian 沉稳磁性男声
        "kokoro_speed": 1.0,
    },
    "moss": {
        "label": "MOSS·科幻领航",
        "edge_voice": "zh-CN-YunyangNeural",
        "edge_rate": "-3%",
        "edge_pitch": "-3Hz",
        "kokoro_sid": 52,  # zm_yunyang 沉稳冷峻男低音
        "kokoro_speed": 0.97,
    },
}


def prosody(tone: str) -> tuple[float, int]:
    """Relative duration control and Edge pitch adjustment (Hz)."""
    return {"care": (0.95, -3), "excited": (1.035, 4), "happy": (1.015, 2)}.get(tone, (1.0, 0))


class TTSRouter:
    def __init__(
        self,
        volc_appid: str = "",
        volc_access_token: str = "",
        volc_cluster: str = "volcano_tts",
        volc_voice_type: str = "zh_female_vv_uranus_bigtts",
        custom_remote_tts_url: str = "",
        local_cosyvoice_url: str = "http://127.0.0.1:9880/tts",
        sherpa_tts_dir: str = "",
        voice_preset: str = "xiaoyi",
        lexicon_path: Path | None = None,
    ) -> None:
        self.volc_appid = volc_appid
        self.volc_access_token = volc_access_token
        self.volc_cluster = volc_cluster
        self.volc_voice_type = volc_voice_type
        self.custom_remote_tts_url = custom_remote_tts_url
        self.local_cosyvoice_url = local_cosyvoice_url
        self.sherpa_tts_dir = Path(sherpa_tts_dir) if sherpa_tts_dir else None
        self.voice_preset = voice_preset if voice_preset in VOICE_PRESET_MAP else "xiaoyi"
        self.lexicon = TTSPronunciationLexicon(lexicon_path)

        self._offline_tts: Any = None
        self._is_kokoro: bool = False
        self.active_offline_model_dir: str = ""
        self.preferred_engine: str = "auto"  # auto | local_offline | edge_neural | volc_bigtts | remote_cosyvoice
        self.preferred_offline_model: str = "auto"  # auto | kokoro-multi-lang-v1_0 | vits-melo-tts-zh_en | ...
        self.edge_timeout_sec: float = 1.35
        self.sherpa_tts_ready = False
        self.cosyvoice_ready = False
        self.cosyvoice_engine = "CosyVoice"
        self._cosy_proc: subprocess.Popen[Any] | None = None
        self._cosy_http: httpx.AsyncClient | None = None
        self._cosy_loop: asyncio.AbstractEventLoop | None = None
        self._cosy_retry_after_mono: float = 0.0
        self._edge_connector: Any = None
        self._edge_loop: asyncio.AbstractEventLoop | None = None
        self._edge_cooldown_until: float = 0.0
        self._tts_lock = threading.Lock()
        # The offline engine is serial. Keep its inference thread independent
        # from the shared I/O pool used for reports, SQLite and media decoding.
        self._synthesis_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix="trailmate-tts")
        self._init_sherpa_tts()

    def set_voice_preset(self, preset: str) -> dict[str, Any]:
        if preset in VOICE_PRESET_MAP:
            self.voice_preset = preset
        meta = VOICE_PRESET_MAP[self.voice_preset]
        return {
            "preset": self.voice_preset,
            "label": meta["label"],
            "edge_voice": meta["edge_voice"],
            "kokoro_sid": meta["kokoro_sid"],
            "offline_engine": (
                ("cosyvoice3_gpu" if self.cosyvoice_engine.startswith("CosyVoice3") else "cosyvoice2_gpu")
                if self.cosyvoice_ready and not self._prefer_fast_voice(self.voice_preset)
                else ("kokoro_v1" if self._is_kokoro else "sherpa_vits")
            ),
        }

    @property
    def volc_configured(self) -> bool:
        return bool(
            self.volc_appid
            and self.volc_access_token
            and not self.volc_appid.startswith("your-")
            and not self.volc_access_token.startswith("your-")
        )

    def _resolve_best_offline_dir(self) -> Path | None:
        """支持按设置显式指定离线 TTS 模型目录，或自动优先升级至 Kokoro 模型！"""
        if not self.sherpa_tts_dir:
            return None
        parent = self.sherpa_tts_dir.parent
        if self.preferred_offline_model and self.preferred_offline_model != "auto":
            explicit = parent / self.preferred_offline_model
            if (explicit / "model.onnx").exists():
                return explicit
        for candidate_name in ("kokoro-multi-lang-v1_1", "kokoro-multi-lang-v1_0"):
            cand = parent / candidate_name
            if (cand / "model.onnx").exists() and (cand / "voices.bin").exists():
                return cand
        if self.sherpa_tts_dir.exists():
            return self.sherpa_tts_dir
        return None

    def list_installed_offline_models(self) -> list[dict[str, Any]]:
        if not self.sherpa_tts_dir or not self.sherpa_tts_dir.parent.exists():
            return []
        parent = self.sherpa_tts_dir.parent
        items: list[dict[str, Any]] = []
        for child in sorted(parent.iterdir()):
            if not child.is_dir():
                continue
            if not (child / "model.onnx").is_file() or not (child / "tokens.txt").is_file():
                continue
            # 排除 ASR / KWS 目录
            low = child.name.lower()
            if "sense-voice" in low or "kws" in low or "asr" in low or "whisper" in low:
                continue
            is_k = (child / "voices.bin").is_file()
            items.append(
                {
                    "id": child.name,
                    "label": f"{child.name} ({'Kokoro 多音色神经语音' if is_k else 'VITS/Melo 离线语音'})",
                    "kind": "kokoro" if is_k else "vits",
                }
            )
        return items

    def get_engine_config_dict(self) -> dict[str, Any]:
        def _mask(s: str) -> str:
            v = (s or "").strip()
            if not v or v.startswith("your-"):
                return ""
            return ("****" + v[-2:]) if len(v) <= 8 else f"{v[:4]}****{v[-4:]}"

        return {
            "preferred_engine": self.preferred_engine,
            "preferred_offline_model": self.preferred_offline_model,
            "active_offline_model": self.active_offline_model_dir,
            "installed_offline_models": self.list_installed_offline_models(),
            "sherpa_tts_ready": self.sherpa_tts_ready,
            "is_kokoro": self._is_kokoro,
            "cosyvoice_ready": self.cosyvoice_ready,
            "voice_preset": self.voice_preset,
            "voice_presets": [
                {"id": k, "label": v["label"], "edge_voice": v["edge_voice"]}
                for k, v in VOICE_PRESET_MAP.items()
            ],
            "edge_timeout_sec": self.edge_timeout_sec,
            "custom_remote_tts_url": self.custom_remote_tts_url,
            "volc_appid": self.volc_appid,
            "volc_has_token": self.volc_configured,
            "volc_token_masked": _mask(self.volc_access_token),
            "volc_cluster": self.volc_cluster,
            "volc_voice_type": self.volc_voice_type,
        }

    def apply_engine_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if "preferred_engine" in patch and patch["preferred_engine"] in (
            "auto",
            "local_offline",
            "edge_neural",
            "volc_bigtts",
            "remote_cosyvoice",
        ):
            self.preferred_engine = str(patch["preferred_engine"])
        if "voice_preset" in patch and patch["voice_preset"] in VOICE_PRESET_MAP:
            self.voice_preset = str(patch["voice_preset"])
        if "edge_timeout_sec" in patch and patch["edge_timeout_sec"] is not None:
            try:
                self.edge_timeout_sec = round(max(0.5, min(6.0, float(patch["edge_timeout_sec"]))), 2)
            except Exception:
                pass
        if "custom_remote_tts_url" in patch and patch["custom_remote_tts_url"] is not None:
            self.custom_remote_tts_url = str(patch["custom_remote_tts_url"]).strip()
        if "volc_appid" in patch and patch["volc_appid"] is not None:
            self.volc_appid = str(patch["volc_appid"]).strip()
        if "volc_cluster" in patch and patch["volc_cluster"] is not None:
            self.volc_cluster = str(patch["volc_cluster"]).strip() or "volcano_tts"
        if "volc_voice_type" in patch and patch["volc_voice_type"] is not None:
            self.volc_voice_type = str(patch["volc_voice_type"]).strip() or "zh_female_vv_uranus_bigtts"
        if patch.get("clear_volc_token") is True:
            self.volc_access_token = ""
        elif "volc_access_token" in patch:
            tok = str(patch.get("volc_access_token") or "").strip()
            if tok and "****" not in tok:
                self.volc_access_token = tok

        need_reload_offline = False
        if "preferred_offline_model" in patch and patch["preferred_offline_model"] is not None:
            new_m = str(patch["preferred_offline_model"]).strip() or "auto"
            if new_m != self.preferred_offline_model:
                self.preferred_offline_model = new_m
                need_reload_offline = True

        # 重置冷却计时，使新保存的网络/远程引擎立即尝试连接
        self._edge_cooldown_until = 0.0
        self._cosy_retry_after_mono = 0.0

        if need_reload_offline:
            with self._tts_lock:
                self._offline_tts = None
                self.sherpa_tts_ready = False
                self._is_kokoro = False
                self.active_offline_model_dir = ""
                self._init_sherpa_tts()
        return self.get_engine_config_dict()

    def _init_sherpa_tts(self) -> None:
        target_dir = self._resolve_best_offline_dir()
        if not target_dir or not target_dir.exists():
            return
        try:
            import sherpa_onnx  # type: ignore

            model_onnx = target_dir / "model.onnx"
            tokens_txt = target_dir / "tokens.txt"
            voices_bin = target_dir / "voices.bin"
            lexicon_txt = target_dir / "lexicon.txt"

            # 1. 优先加载 Kokoro 82M 超自然多音色中英离线神经 TTS (含中文数字/日期/电话 FST 规则)
            if model_onnx.exists() and voices_bin.exists() and tokens_txt.exists():
                lex_files = [
                    str(p)
                    for p in (target_dir / "lexicon-zh.txt", target_dir / "lexicon-us-en.txt")
                    if p.exists()
                ]
                fst_files = [
                    str(p)
                    for p in (
                        target_dir / "phone-zh.fst",
                        target_dir / "date-zh.fst",
                        target_dir / "number-zh.fst",
                    )
                    if p.exists()
                ]
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                            model=str(model_onnx),
                            voices=str(voices_bin),
                            tokens=str(tokens_txt),
                            data_dir=str(target_dir / "espeak-ng-data"),
                            dict_dir=str(target_dir / "dict") if (target_dir / "dict").exists() else "",
                            lexicon=",".join(lex_files),
                        ),
                        num_threads=min(6, max(4, (os.cpu_count() or 8) // 2)),
                    ),
                    rule_fsts=",".join(fst_files) if fst_files else "",
                )
                self._offline_tts = sherpa_onnx.OfflineTts(cfg)
                self._is_kokoro = True
                self.sherpa_tts_ready = True
                self.active_offline_model_dir = target_dir.name
                return

            # 2. 兼容旧版 MeloTTS 中英混合离线 VITS 模型 (vits-melo-tts-zh_en)
            if model_onnx.exists() and tokens_txt.exists() and lexicon_txt.exists():
                dict_dir = target_dir / "dict"
                vits_kwargs: dict[str, Any] = {
                    "model": str(model_onnx),
                    "lexicon": str(lexicon_txt),
                    "tokens": str(tokens_txt),
                }
                if dict_dir.exists():
                    vits_kwargs["dict_dir"] = str(dict_dir)
                date_fst = target_dir / "date.fst"
                number_fst = target_dir / "number.fst"
                phone_fst = target_dir / "phone.fst"
                fsts = [str(p) for p in (phone_fst, date_fst, number_fst) if p.exists()]
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        vits=sherpa_onnx.OfflineTtsVitsModelConfig(**vits_kwargs),
                        num_threads=4,
                    ),
                    rule_fsts=",".join(fsts) if fsts else "",
                )
                self._offline_tts = sherpa_onnx.OfflineTts(cfg)
                self._is_kokoro = False
                self.sherpa_tts_ready = True
                self.active_offline_model_dir = target_dir.name
        except Exception:
            self.sherpa_tts_ready = False

    def _get_local_cosy_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._cosy_http is None or self._cosy_http.is_closed or self._cosy_loop is not loop:
            self._cosy_http = httpx.AsyncClient(
                trust_env=False,
                timeout=httpx.Timeout(14.0, connect=0.35),
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            )
            self._cosy_loop = loop
        return self._cosy_http

    async def _stream_cosyvoice2_chunks(self, clean_text: str, active_preset: str) -> AsyncIterator[tuple[bytes, str]]:
        """优先连接本地 `/tts_stream` 长度帧协议分片流式下发，兼容旧版单包 `/tts`。"""
        base_target = (self.custom_remote_tts_url or self.local_cosyvoice_url or "").strip()
        if not base_target:
            return
        now = time.monotonic()
        if not self.custom_remote_tts_url and now < self._cosy_retry_after_mono:
            return

        client = self._get_local_cosy_client()
        target = httpx.URL(base_target)
        path = target.path.rstrip("/")
        if path.endswith(("/tts", "/tts_stream")):
            stream_url = target.copy_with(path=path.removesuffix("_stream") + "_stream")
            # Never replay a sentence if the connection breaks after its first frame.
            try:
                async with client.stream(
                    "POST", stream_url, json={"text": clean_text, "preset": active_preset},
                ) as resp:
                    if resp.status_code == 200:
                        buf = bytearray()
                        async for block in resp.aiter_bytes():
                            buf.extend(block)
                            while len(buf) >= 5:
                                last, size = struct.unpack_from(">BI", buf)
                                if last not in (0, 1) or not 128 < size <= 16 * 1024 * 1024:
                                    raise ValueError("Invalid CosyVoice frame header")
                                if len(buf) < 5 + size:
                                    break
                                frame = bytes(buf[5:5 + size])
                                del buf[:5 + size]
                                if not (frame.startswith(b"RIFF") and frame[8:12] == b"WAVE"):
                                    raise ValueError("Expected WAV frame")
                                self.cosyvoice_ready = True
                                self._cosy_retry_after_mono = 0.0
                                yield frame, "audio/wav" if last else "audio/wav;part=1"
                                if last:
                                    return
                        raise ValueError("Incomplete CosyVoice stream")
                    # Only older services without a streaming endpoint need a second POST.
                    if resp.status_code not in (404, 405, 501) or path.endswith("/tts_stream"):
                        self.cosyvoice_ready = False
                        self._cosy_retry_after_mono = now + 5.0
                        return
            except (httpx.HTTPError, ValueError, OSError):
                self.cosyvoice_ready = False
                self._cosy_retry_after_mono = now + 10.0
                return

        try:
            resp = await client.post(
                base_target,
                json={"text": clean_text, "preset": active_preset},
            )
            if resp.status_code == 200 and resp.content and len(resp.content) > 256:
                self.cosyvoice_ready = True
                self._cosy_retry_after_mono = 0.0
                mime = resp.headers.get("content-type", "audio/wav").split(";")[0]
                yield (resp.content, mime)
                return
            if resp.status_code == 503:
                self._cosy_retry_after_mono = now + 5.0
            else:
                self._cosy_retry_after_mono = now + 10.0
        except Exception:
            self.cosyvoice_ready = False
            self._cosy_retry_after_mono = now + 10.0

    def _prefer_fast_voice(self, preset: str) -> bool:
        return (
            self.preferred_engine == "auto"
            and not self.cosyvoice_ready
            and self._cosy_retry_after_mono <= 0
            and preset == "xiaoyi"
            and not self.custom_remote_tts_url
            and self.sherpa_tts_ready
            and self._is_kokoro
        )

    @staticmethod
    def _speech_phrases(text: str) -> list[str]:
        # Bound the synthesis time of follow-up phrases without splitting numbers.
        phrases = []
        start = 0
        for match in re.finditer(r"[，；：]|,(?!\d)", text):
            if match.end() - start >= 9 and len(text) - match.end() >= 6:
                phrases.append(text[start:match.end()])
                start = match.end()
        phrases.append(text[start:])
        return phrases

    async def synthesize_sentence_stream(
        self,
        text: str,
        network_tier: str = "L1",
        voice_override: str | None = None,
        tone: str = "",
    ) -> AsyncIterator[tuple[bytes, str, str]]:
        """
        合成单句语音并以流式块产出 (audio_bytes, mime_type, provider_name)。
        自动模式下默认晓伊优先本地 Kokoro，其他音色或显式配置保留原路由。
        """
        clean = text.strip()
        if not clean:
            return

        # 统一在声学合成前应用专有词与多音字发音词典（如 550W -> 五五零W, 川藏线 -> 川葬线, 新都桥 -> 新督桥），不影响屏幕字幕
        spoken_text = self.lexicon.apply(clean)
        active_preset = voice_override if (voice_override in VOICE_PRESET_MAP) else self.voice_preset
        pref = self.preferred_engine
        if active_preset == "moss":
            tone = ""
        options = {"tone": tone} if tone else {}

        # Keep one voice throughout a turn. Explicit remote and character voices
        # retain their routing. Only the final packet acknowledges the sentence.
        if self._prefer_fast_voice(active_preset):
            phrases = self._speech_phrases(spoken_text)
            for idx, phrase in enumerate(phrases):
                try:
                    wav = await self._synthesize_phrase(phrase, active_preset, **options)
                except Exception:
                    wav = b""
                if not wav:
                    if idx:
                        return
                    break
                last = idx == len(phrases) - 1
                yield wav, "audio/wav" if last else "audio/wav;part=1", "local_sherpa_onnx"
                if last:
                    return

        # 若用户在设置中显式锁定「纯本地离线直出 (local_offline)」，跳过一切远端/云端等待 0ms 直达本地 Kokoro
        if pref == "local_offline":
            wav_bytes, provider = await self._synthesize_local_offline(spoken_text, preset=active_preset, **options)
            if wav_bytes:
                yield (wav_bytes, "audio/wav", provider)
            return

        # 1. 本机/局域网独显 CosyVoice 超拟真流式引擎
        is_local_cosy = ("127.0.0.1" in (self.custom_remote_tts_url or self.local_cosyvoice_url)) or (
            "localhost" in (self.custom_remote_tts_url or self.local_cosyvoice_url)
        )
        if pref in ("auto", "remote_cosyvoice") and (
            pref == "remote_cosyvoice" or is_local_cosy or network_tier == "L1"
        ):
            got_cosy = False
            async for audio_b, mime in self._stream_cosyvoice2_chunks(spoken_text, active_preset):
                got_cosy = True
                # Keep the existing HUD streaming identifier for deployed clients.
                yield (audio_b, mime, "local_cosyvoice2_gpu")
            if got_cosy:
                return

        if network_tier == "L1":
            if pref in ("auto", "volc_bigtts") and self.volc_configured and (pref == "volc_bigtts" or active_preset != "moss"):
                got_chunk = False
                try:
                    async for chunk in self._volcano_doubao_ws_stream(spoken_text):
                        got_chunk = True
                        yield (chunk, "audio/mpeg", "volc_doubao_bigtts")
                    if got_chunk:
                        return
                except Exception:
                    pass

            # 免 Key 默认 L1 真人对话神经语音：按配置超时极速熔断 + 300s 自动冷却直走本地 Kokoro
            if pref in ("auto", "edge_neural") and time.monotonic() >= self._edge_cooldown_until:
                try:
                    mp3_bytes = await asyncio.wait_for(
                        self._synthesize_edge_neural(spoken_text, preset=active_preset, **options),
                        timeout=max(0.5, self.edge_timeout_sec),
                    )
                    if mp3_bytes:
                        yield (mp3_bytes, "audio/mpeg", f"edge_neural_{active_preset}")
                        return
                except Exception:
                    self._edge_cooldown_until = time.monotonic() + 300.0

        # L2 / L3 或云端降级 -> 本地 Kokoro / Sherpa 离线合成
        wav_bytes, provider = await self._synthesize_local_offline(spoken_text, preset=active_preset, **options)
        if wav_bytes:
            yield (wav_bytes, "audio/wav", provider)

    def _cosy_health_ready(self, response: httpx.Response) -> bool:
        if response.status_code != 200:
            return False
        data = response.json()
        if not data.get("ready"):
            return False
        self.cosyvoice_engine = data.get("engine") or "CosyVoice"
        return True

    async def ensure_local_cosyvoice_service(self, root_dir: Path) -> bool:
        """若本机已部署 CosyVoice GPU 环境但尚未启动 :9880 服务，由主控后台无头自动拉起并预热。"""
        target_url = (self.custom_remote_tts_url or self.local_cosyvoice_url or "").strip()
        if not target_url or ("127.0.0.1" not in target_url and "localhost" not in target_url):
            return False
        health_url = target_url.rsplit("/", 1)[0] + "/health"
        client = self._get_local_cosy_client()
        try:
            r = await client.get(health_url)
            if self._cosy_health_ready(r):
                self.cosyvoice_ready = True
                self._cosy_retry_after_mono = 0.0
                return True
        except Exception:
            pass

        cosy_py = root_dir / "data" / "models" / "cosyvoice_engine" / ".venv" / "Scripts" / "python.exe"
        cosy_yaml = root_dir / "data" / "models" / "CosyVoice2-0.5B" / "cosyvoice2.yaml"
        default_v3 = root_dir / "data" / "models" / "Fun-CosyVoice3-0.5B"
        if (default_v3 / "llm.rl.pt").is_file() and (default_v3 / "cosyvoice3.yaml").is_file():
            cosy_yaml = default_v3 / "cosyvoice3.yaml"
        if v3_dir := os.getenv("COSY_V3_RL_DIR"):
            cosy_yaml = root_dir / v3_dir / "cosyvoice3.yaml"
            if not cosy_yaml.with_name("llm.rl.pt").is_file():
                return False
        cosy_script = root_dir / "scripts" / "cosyvoice_server.py"
        if not (cosy_py.is_file() and cosy_yaml.is_file() and cosy_script.is_file()):
            return False

        if self._cosy_proc is None or self._cosy_proc.poll() is not None:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self._cosy_proc = subprocess.Popen(
                    [str(cosy_py), "-u", str(cosy_script), "--port", "9880"],
                    cwd=str(root_dir),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except Exception:
                return False

        for _ in range(60):
            await asyncio.sleep(1.0)
            try:
                r = await client.get(health_url)
                if self._cosy_health_ready(r):
                    self.cosyvoice_ready = True
                    self._cosy_retry_after_mono = 0.0
                    return True
            except Exception:
                continue
        return False

    def stop_managed_cosyvoice(self) -> None:
        stop_process(self._cosy_proc)
        self._cosy_proc = None
        self.cosyvoice_ready = False

    async def probe_edge_availability(self) -> bool:
        """开机后台无感预探测本地 CosyVoice GPU 引擎与微软 Edge-TTS 链路状态。"""
        target_url = (self.custom_remote_tts_url or self.local_cosyvoice_url or "").strip()
        if target_url:
            health_url = target_url.rsplit("/", 1)[0] + "/health"
            try:
                client = self._get_local_cosy_client()
                r = await client.get(health_url)
                if self._cosy_health_ready(r):
                    self.cosyvoice_ready = True
                    self._cosy_retry_after_mono = 0.0
            except Exception:
                pass
        if self.volc_configured:
            return True
        try:
            mp3 = await asyncio.wait_for(self._synthesize_edge_neural("好", preset=self.voice_preset), timeout=1.2)
            if mp3:
                self._edge_cooldown_until = 0.0
                return True
        except Exception:
            pass
        self._edge_cooldown_until = time.monotonic() + 300.0
        return False

    async def _get_edge_connector(self) -> Any:
        import aiohttp

        loop = asyncio.get_running_loop()
        if self._edge_connector is None or self._edge_connector.closed or self._edge_loop is not loop:
            self._edge_connector = aiohttp.TCPConnector(
                family=socket.AF_INET,
                limit=4,
                ttl_dns_cache=300,
                force_close=False,
            )
            self._edge_loop = loop
        return self._edge_connector

    async def _synthesize_edge_neural(self, text: str, preset: str | None = None, *, tone: str = "") -> bytes:
        import edge_tts

        use_key = preset if (preset in VOICE_PRESET_MAP) else self.voice_preset
        meta = VOICE_PRESET_MAP.get(use_key, VOICE_PRESET_MAP["xiaoyi"])
        connector = await self._get_edge_connector()
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or None
        speed, pitch = prosody(tone)
        rate_pct = int(meta["edge_rate"].rstrip("%")) + round(100 * (speed - 1))
        pitch_hz = int(meta["edge_pitch"].removesuffix("Hz")) + pitch
        comm = edge_tts.Communicate(
            text=text,
            voice=meta["edge_voice"],
            rate=f"{rate_pct:+d}%",
            pitch=f"{pitch_hz:+d}Hz",
            connector=connector,
            proxy=proxy,
        )
        buf = bytearray()
        ait = comm.stream().__aiter__()
        got_first_audio = False
        while True:
            try:
                chunk = await asyncio.wait_for(ait.__anext__(), timeout=1.35 if not got_first_audio else 1.5)
            except StopAsyncIteration:
                break
            if chunk["type"] == "audio":
                got_first_audio = True
                buf.extend(chunk["data"])
        return bytes(buf)

    async def _volcano_doubao_ws_stream(self, text: str) -> AsyncIterator[bytes]:
        """
        火山引擎豆包语音合成官方 WebSocket 二进制流式协议 (wss://openspeech.bytedance.com/api/v1/tts/ws_binary)。
        """
        import websockets

        url = "wss://openspeech.bytedance.com/api/v1/tts/ws_binary"
        headers = {"Authorization": f"Bearer;{self.volc_access_token}"}
        payload = {
            "app": {
                "appid": self.volc_appid,
                "token": self.volc_access_token,
                "cluster": self.volc_cluster,
            },
            "user": {"uid": "trailmate_g318"},
            "audio": {
                "voice_type": self.volc_voice_type,
                "encoding": "mp3",
                "speed_ratio": 1.03,
                "volume_ratio": 1.0,
                "pitch_ratio": 1.0,
            },
            "request": {
                "reqid": str(uuid.uuid4()),
                "text": text,
                "text_type": "plain",
                "operation": "submit",
            },
        }

        payload_gz = gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        header = bytearray([0x11, 0x10, 0x11, 0x00])
        frame = bytes(header) + struct.pack(">I", len(payload_gz)) + payload_gz

        async with websockets.connect(url, additional_headers=headers, open_timeout=1.8, close_timeout=1.0) as ws:
            await ws.send(frame)
            while True:
                res = await asyncio.wait_for(ws.recv(), timeout=2.5)
                if isinstance(res, str):
                    break
                header_size = res[0] & 0x0F
                msg_type = res[1] >> 4
                msg_flags = res[1] & 0x0F
                body = res[header_size * 4 :]

                if msg_type == 0x0B:
                    if msg_flags == 0:
                        continue
                    seq = struct.unpack(">i", body[:4])[0]
                    audio_size = struct.unpack(">I", body[4:8])[0]
                    audio_chunk = body[8 : 8 + audio_size]
                    if audio_chunk:
                        yield audio_chunk
                    if seq < 0:
                        break
                elif msg_type == 0x0F:
                    raise RuntimeError("Volcano TTS error frame received")
                else:
                    break

    async def _synthesize_local_offline(self, text: str, preset: str | None = None, *, tone: str = "") -> tuple[bytes, str]:
        if self.sherpa_tts_ready and self._offline_tts is not None:
            wav = await self._synthesize_phrase(text, preset, tone=tone)
            if wav:
                return (wav, "local_sherpa_onnx")

        wav = await asyncio.to_thread(self._run_windows_sapi_offline, text)
        return (wav, "local_windows_offline_tts")

    async def _synthesize_phrase(self, text, preset, **options):
        return await asyncio.get_running_loop().run_in_executor(
            self._synthesis_executor, partial(self._run_sherpa_tts, text, preset, **options)
        )

    def _run_sherpa_tts(self, text: str, preset: str | None = None, *, tone: str = "") -> bytes:
        use_key = preset if (preset in VOICE_PRESET_MAP) else self.voice_preset
        meta = VOICE_PRESET_MAP.get(use_key, VOICE_PRESET_MAP["xiaoyi"])
        sid = int(meta["kokoro_sid"]) if self._is_kokoro else 0
        spd = float(meta.get("kokoro_speed", 1.04)) * prosody(tone)[0]
        with self._tts_lock:
            audio = self._offline_tts.generate(text, sid=sid, speed=spd)
        samples = (np.clip(np.array(audio.samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(audio.sample_rate)
            wf.writeframes(samples.tobytes())
        return buf.getvalue()

    def _run_windows_sapi_offline(self, text: str) -> bytes:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            text_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh-*' } | Select-Object -First 1; "
                "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
                "$s.Rate = 1; "
                f"$t = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{text_b64}')); "
                f"$s.SetOutputToWaveFile('{str(tmp_path)}'); "
                "$s.Speak($t); "
                "$s.Dispose();"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                check=True,
                timeout=8,
                capture_output=True,
            )
            return tmp_path.read_bytes() if tmp_path.exists() else b""
        except Exception:
            return b""
        finally:
            tmp_path.unlink(missing_ok=True)
