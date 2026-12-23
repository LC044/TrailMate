"""
车规级开源声学与主驾声纹护盾 (sherpa-onnx 2.0.4 原生 C++ 流水线)：
1. GTCRN 神经网络实时语音降噪 (gtcrn_simple.onnx)：剥离 G318 高速风噪、胎噪、2.0T 发动机轰鸣与鸣笛杂音；
2. TEN-VAD + Silero-VAD 双擎神经人声边界检测 (ten-vad.onnx / silero_vad.onnx)；
3. 3D-Speaker (ERes2Net 512维中文声纹模型) 主驾声纹锁：
   - 未录入声纹时：默认 100% 放行所有人声；
   - 录入 4 秒主驾声纹后：自动拦截原车 8155 车机放歌人声与高德导航女声播报（支持平板自带麦 + 无线领夹麦多样本质心融合）；
4. SenseVoice-Small 离线语音情绪与文字极速识别 + 原声 WAV 明信片归档。
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import threading
import time
import wave
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np

from .asr_vocabulary import ASRVocabularyLexicon
from .wakeword_kws import WakeWordKWSManager


class LocalASRVADService:
    def __init__(
        self,
        model_dir: str,
        silero_vad_path: str = "",
        ten_vad_path: str = "",
        gtcrn_path: str = "",
        speaker_model_path: str = "",
        voiceprint_store_path: Path | None = None,
        kws_model_dir: str = "",
        wakeword_store_path: Path | None = None,
        asr_vocab_path: Path | None = None,
        mic_device_name: str = "",
        run_mode: str = "mock_g318",
    ) -> None:
        self.model_dir = Path(model_dir)
        self.silero_vad_path = Path(silero_vad_path) if silero_vad_path else None
        self.ten_vad_path = Path(ten_vad_path) if ten_vad_path else None
        self.gtcrn_path = Path(gtcrn_path) if gtcrn_path else None
        self.speaker_model_path = Path(speaker_model_path) if speaker_model_path else None
        self.voiceprint_store_path = voiceprint_store_path
        self.mic_device_name = mic_device_name
        self.run_mode = run_mode

        self.wakeword = WakeWordKWSManager(
            kws_model_dir=kws_model_dir,
            config_store_path=wakeword_store_path,
        )
        self.vocab = ASRVocabularyLexicon(vocab_path=asr_vocab_path)

        self._recognizer: Any = None
        self._vad_config: Any = None
        self._vad_window_size: int = 512
        self._denoiser: Any = None
        self._speaker_extractor: Any = None
        self._onnx_lock = threading.Lock()

        self._running = False
        self._task: asyncio.Task[None] | None = None

        self.mic_active = False
        self.on_speech_onset: Callable[[], Awaitable[None]] | None = None
        self.on_barge_in: Callable[[], Awaitable[None]] | None = None
        self.on_utterance: Callable[[str, str], Awaitable[None]] | None = None
        self.on_wake_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None

        self.sherpa_ready = False
        self.asr_precision = "none"
        self.preferred_asr_precision = "auto"  # auto | fp32 | int8
        self.preferred_vad_engine = "auto"  # auto | ten_vad | silero_vad
        self.active_vad_engine = "none"
        self.enable_gtcrn_denoiser = True
        self.enable_echo_shield = True
        self.silero_vad_ready = False
        self.ten_vad_ready = False
        self.gtcrn_ready = False
        self.speaker_verify_ready = False

        # 舱内多人同行声纹白名单库 (支持主驾 driver + 副驾旅伴 copilot + 后排家人 passenger 多角色声纹同车识别，同时拦截车机音乐/导航串音)
        self._enrolled_embeddings: list[np.ndarray] = []
        self._speaker_profiles: dict[str, dict[str, Any]] = {}
        self.voiceprint_enabled: bool = False
        self.voiceprint_threshold: float = 0.38
        self._last_pcm16_wav: bytes | None = None

        # AI 自身 TTS 外放回声护盾 (无需用户预录声纹，开箱自动拦截平板扬声器自回声自问自答)：
        # 1) 缓存各 TTS 音色的 3D-Speaker 512 维声纹特征；
        # 2) 记录最近 35 秒已播报的 AI 文本与预计外放活跃时间窗。
        self._tts_voice_embeddings: dict[str, list[np.ndarray]] = {}
        self._recent_tts_texts: list[tuple[float, str]] = []
        self._tts_active_until_mono: float = 0.0
        self._tts_guard_lock = threading.Lock()

        self._load_persisted_voiceprint()

    @staticmethod
    def _default_role_label(role: str) -> str:
        return {
            "driver": "主驾车主",
            "copilot": "副驾旅伴",
            "passenger": "后排同行人",
        }.get(role, f"同行人({role})")

    def _rebuild_flat_embeddings(self) -> None:
        flat: list[np.ndarray] = []
        for info in self._speaker_profiles.values():
            flat.extend(info.get("embeddings") or [])
        self._enrolled_embeddings = flat

    def _load_persisted_voiceprint(self) -> None:
        if not self.voiceprint_store_path or not self.voiceprint_store_path.exists():
            return
        try:
            raw = json.loads(self.voiceprint_store_path.read_text(encoding="utf-8"))
            profiles_raw = raw.get("profiles")
            loaded_profiles: dict[str, dict[str, Any]] = {}
            if isinstance(profiles_raw, dict) and profiles_raw:
                for role_k, p_obj in profiles_raw.items():
                    vecs: list[np.ndarray] = []
                    for vec in (p_obj.get("embeddings") or []):
                        arr = np.asarray(vec, dtype=np.float32)
                        norm = float(np.linalg.norm(arr))
                        if arr.ndim == 1 and arr.size >= 128 and norm > 1e-6:
                            vecs.append(arr / norm)
                    if vecs:
                        loaded_profiles[str(role_k)] = {
                            "role": str(role_k),
                            "label": str(p_obj.get("label") or self._default_role_label(str(role_k))),
                            "embeddings": vecs[-5:],
                        }
            else:
                # 100% 向下兼容旧版单列表 embeddings JSON 格式
                embs = raw.get("embeddings") or []
                loaded: list[np.ndarray] = []
                for vec in embs:
                    arr = np.asarray(vec, dtype=np.float32)
                    norm = float(np.linalg.norm(arr))
                    if arr.ndim == 1 and arr.size >= 128 and norm > 1e-6:
                        loaded.append(arr / norm)
                if loaded:
                    loaded_profiles["driver"] = {
                        "role": "driver",
                        "label": "主驾车主",
                        "embeddings": loaded[-5:],
                    }
            self._speaker_profiles = loaded_profiles
            self._rebuild_flat_embeddings()
            self.voiceprint_enabled = bool(raw.get("enabled", bool(self._enrolled_embeddings))) and bool(
                self._enrolled_embeddings
            )
        except Exception:
            self._speaker_profiles = {}
            self._enrolled_embeddings = []
            self.voiceprint_enabled = False

    def _save_persisted_voiceprint(self) -> None:
        if not self.voiceprint_store_path:
            return
        try:
            self.voiceprint_store_path.parent.mkdir(parents=True, exist_ok=True)
            profiles_out: dict[str, Any] = {}
            for role_k, info in self._speaker_profiles.items():
                vecs = info.get("embeddings") or []
                if vecs:
                    profiles_out[role_k] = {
                        "role": role_k,
                        "label": info.get("label") or self._default_role_label(role_k),
                        "embeddings": [v.tolist() for v in vecs[-5:]],
                    }
            self._rebuild_flat_embeddings()
            payload = {
                "enabled": self.voiceprint_enabled,
                "threshold": self.voiceprint_threshold,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "embeddings": [v.tolist() for v in self._enrolled_embeddings[-12:]],
                "profiles": profiles_out,
            }
            self.voiceprint_store_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def get_voiceprint_status(self) -> dict[str, Any]:
        if self._enrolled_embeddings and not self._speaker_profiles:
            # 兼容单元测试直接向 _enrolled_embeddings 注入向量的场景
            enrolled = True
            speakers_list = [{"role": "driver", "label": "主驾车主", "sample_count": len(self._enrolled_embeddings)}]
        else:
            enrolled = len(self._enrolled_embeddings) > 0
            speakers_list = [
                {
                    "role": r_k,
                    "label": str(info.get("label") or self._default_role_label(r_k)),
                    "sample_count": len(info.get("embeddings") or []),
                }
                for r_k, info in self._speaker_profiles.items()
                if info.get("embeddings")
            ]
        return {
            "enrolled": enrolled,
            "enabled": bool(enrolled and self.voiceprint_enabled),
            "sample_count": len(self._enrolled_embeddings),
            "speaker_count": len(speakers_list),
            "speakers": speakers_list,
            "threshold": self.voiceprint_threshold,
            "engine_ready": self.speaker_verify_ready,
            "gtcrn_denoiser_ready": self.gtcrn_ready,
            "ten_vad_ready": self.ten_vad_ready,
            "asr_precision": self.asr_precision,
        }

    def set_voiceprint_enabled(self, enabled: bool) -> dict[str, Any]:
        if len(self._enrolled_embeddings) == 0:
            self.voiceprint_enabled = False
        else:
            self.voiceprint_enabled = bool(enabled)
        self._save_persisted_voiceprint()
        return self.get_voiceprint_status()

    def clear_voiceprint(self, role: str | None = None) -> dict[str, Any]:
        if role and role in self._speaker_profiles:
            self._speaker_profiles.pop(role, None)
            self._rebuild_flat_embeddings()
            if not self._enrolled_embeddings:
                self.voiceprint_enabled = False
            self._save_persisted_voiceprint()
            return self.get_voiceprint_status()

        self._speaker_profiles = {}
        self._enrolled_embeddings = []
        self.voiceprint_enabled = False
        if self.voiceprint_store_path and self.voiceprint_store_path.exists():
            try:
                self.voiceprint_store_path.unlink()
            except Exception:
                pass
        return self.get_voiceprint_status()

    def register_speaker_embedding(self, emb: np.ndarray, role: str = "driver", label: str = "") -> dict[str, Any]:
        """直接注册一条归一化 512 维声纹特征至指定舱内角色（主驾 / 副驾 / 同行人）。"""
        clean_role = (role or "driver").strip().lower()
        norm = float(np.linalg.norm(emb))
        unit_emb = (emb / norm).astype(np.float32) if norm > 1e-6 else emb.astype(np.float32)
        prof = self._speaker_profiles.get(clean_role)
        if not prof:
            prof = {
                "role": clean_role,
                "label": (label or "").strip() or self._default_role_label(clean_role),
                "embeddings": [],
            }
            self._speaker_profiles[clean_role] = prof
        elif label and label.strip():
            prof["label"] = label.strip()
        prof["embeddings"].append(unit_emb)
        if len(prof["embeddings"]) > 5:
            prof["embeddings"] = prof["embeddings"][-5:]
        self._rebuild_flat_embeddings()
        self.voiceprint_enabled = True
        self._save_persisted_voiceprint()
        return self.get_voiceprint_status()

    def init_models(self) -> bool:
        """加载 GTCRN 实时降噪、TEN-VAD / Silero-VAD、3D-Speaker 声纹提取器与 SenseVoice 识别引擎。"""
        try:
            import sherpa_onnx  # type: ignore
        except Exception:
            self.sherpa_ready = False
            return False

        # 1. 加载 TEN-VAD (优先) 与 Silero-VAD
        try:
            if self.silero_vad_path and self.silero_vad_path.exists():
                s_cfg = sherpa_onnx.VadModelConfig(
                    silero_vad=sherpa_onnx.SileroVadModelConfig(
                        model=str(self.silero_vad_path),
                        threshold=0.35,
                        min_silence_duration=0.48,
                        min_speech_duration=0.18,
                        window_size=512,
                    ),
                    sample_rate=16000,
                    num_threads=2,
                )
                _ = sherpa_onnx.VoiceActivityDetector(s_cfg, buffer_size_in_seconds=20)
                self._vad_config = s_cfg
                self._vad_window_size = 512
                self.silero_vad_ready = True
                self.active_vad_engine = "silero_vad"
        except Exception:
            self.silero_vad_ready = False

        try:
            if self.ten_vad_path and self.ten_vad_path.exists() and self.ten_vad_path.stat().st_size > 10000:
                t_cfg = sherpa_onnx.VadModelConfig(
                    ten_vad=sherpa_onnx.TenVadModelConfig(
                        model=str(self.ten_vad_path),
                        threshold=0.40,
                        min_silence_duration=0.45,
                        min_speech_duration=0.18,
                        window_size=256,
                    ),
                    sample_rate=16000,
                    num_threads=2,
                )
                _ = sherpa_onnx.VoiceActivityDetector(t_cfg, buffer_size_in_seconds=20)
                self.ten_vad_ready = True
                if self.preferred_vad_engine != "silero_vad" or not self.silero_vad_ready:
                    self._vad_config = t_cfg
                    self._vad_window_size = 256
                    self.active_vad_engine = "ten_vad"
        except Exception:
            self.ten_vad_ready = False

        # 2. 加载 GTCRN 车内风噪/胎噪/发动机轰鸣神经网络降噪器
        try:
            if self.gtcrn_path and self.gtcrn_path.exists():
                d_cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
                    model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                        gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(self.gtcrn_path)),
                        num_threads=2,
                    )
                )
                self._denoiser = sherpa_onnx.OfflineSpeechDenoiser(d_cfg)
                self.gtcrn_ready = True
        except Exception:
            self._denoiser = None
            self.gtcrn_ready = False

        # 3. 加载阿里 3D-Speaker (ERes2Net) 512 维主驾声纹提取器
        try:
            if self.speaker_model_path and self.speaker_model_path.exists():
                sp_cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(self.speaker_model_path),
                    num_threads=2,
                )
                self._speaker_extractor = sherpa_onnx.SpeakerEmbeddingExtractor(sp_cfg)
                self.speaker_verify_ready = True
        except Exception:
            self._speaker_extractor = None
            self.speaker_verify_ready = False

        # 4. 加载 sherpa-onnx Zipformer 开放词汇语音唤醒器 (KeywordSpotter)
        self.wakeword.init_model()

        # 5. 加载 SenseVoice-Small 离线多语种情绪语音识别 (支持按设置偏好热切换 fp32 / int8 / auto)
        fp32_onnx = self.model_dir / "model.onnx"
        int8_onnx = self.model_dir / "model.int8.onnx"
        if self.preferred_asr_precision == "int8" and int8_onnx.exists():
            model_onnx = int8_onnx
            precision = "int8"
        elif self.preferred_asr_precision == "fp32" and fp32_onnx.exists():
            model_onnx = fp32_onnx
            precision = "fp32"
        elif fp32_onnx.exists():
            model_onnx = fp32_onnx
            precision = "fp32"
        else:
            model_onnx = int8_onnx
            precision = "int8"
        tokens_txt = self.model_dir / "tokens.txt"

        if not (model_onnx.exists() and tokens_txt.exists()):
            self.sherpa_ready = False
            self.asr_precision = "none"
            return False

        try:
            threads = min(6, max(2, (os.cpu_count() or 4) // 2))
            new_rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_onnx),
                tokens=str(tokens_txt),
                num_threads=threads,
                use_itn=True,
                language="zh",
            )
            with self._onnx_lock:
                self._recognizer = new_rec
            self.sherpa_ready = True
            self.asr_precision = precision
            return True
        except Exception:
            self.sherpa_ready = False
            self.asr_precision = "none"
            return False

    def get_engine_config_dict(self) -> dict[str, Any]:
        fp32_ok = bool(self.model_dir and (self.model_dir / "model.onnx").is_file())
        int8_ok = bool(self.model_dir and (self.model_dir / "model.int8.onnx").is_file())
        avail_prec: list[str] = []
        if fp32_ok:
            avail_prec.append("fp32")
        if int8_ok:
            avail_prec.append("int8")
        return {
            "sherpa_ready": self.sherpa_ready,
            "active_precision": self.asr_precision,
            "preferred_precision": self.preferred_asr_precision,
            "available_precisions": avail_prec,
            "preferred_vad_engine": self.preferred_vad_engine,
            "active_vad_engine": self.active_vad_engine,
            "silero_vad_ready": self.silero_vad_ready,
            "ten_vad_ready": self.ten_vad_ready,
            "gtcrn_ready": self.gtcrn_ready,
            "enable_gtcrn_denoiser": self.enable_gtcrn_denoiser,
            "speaker_verify_ready": self.speaker_verify_ready,
            "enable_echo_shield": self.enable_echo_shield,
            "kws_ready": self.wakeword.kws_ready,
        }

    def apply_engine_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        need_reload = False
        if "preferred_precision" in patch and patch["preferred_precision"] in ("auto", "fp32", "int8"):
            new_p = str(patch["preferred_precision"])
            if new_p != self.preferred_asr_precision:
                self.preferred_asr_precision = new_p
                need_reload = True
        if "preferred_vad_engine" in patch and patch["preferred_vad_engine"] in ("auto", "ten_vad", "silero_vad"):
            new_v = str(patch["preferred_vad_engine"])
            if new_v != self.preferred_vad_engine:
                self.preferred_vad_engine = new_v
                need_reload = True
        if "enable_gtcrn_denoiser" in patch and patch["enable_gtcrn_denoiser"] is not None:
            self.enable_gtcrn_denoiser = bool(patch["enable_gtcrn_denoiser"])
        if "enable_echo_shield" in patch and patch["enable_echo_shield"] is not None:
            self.enable_echo_shield = bool(patch["enable_echo_shield"])
        if need_reload:
            self.init_models()
        return self.get_engine_config_dict()

    @staticmethod
    def _resample_to_16k(samples_f32: np.ndarray, sample_rate: int) -> np.ndarray:
        if sample_rate == 16000 or len(samples_f32) == 0:
            return samples_f32.astype(np.float32, copy=False)
        new_len = max(1, int(round(len(samples_f32) * 16000 / sample_rate)))
        return np.interp(
            np.linspace(0, len(samples_f32) - 1, new_len),
            np.arange(len(samples_f32)),
            samples_f32,
        ).astype(np.float32)

    def denoise_16k(self, samples_16k: np.ndarray) -> np.ndarray:
        """运行 GTCRN 神经网络剥离风噪/胎噪/发动机噪声。"""
        if not self.enable_gtcrn_denoiser or not self.gtcrn_ready or self._denoiser is None or len(samples_16k) < 1600:
            return samples_16k
        try:
            with self._onnx_lock:
                res = self._denoiser(samples_16k.tolist(), 16000)
            arr = np.asarray(res.samples, dtype=np.float32)
            return arr if len(arr) >= 800 else samples_16k
        except Exception:
            return samples_16k

    def extract_speaker_embedding(self, samples_16k: np.ndarray) -> np.ndarray | None:
        if not self.speaker_verify_ready or self._speaker_extractor is None or len(samples_16k) < 4800:
            return None
        try:
            with self._onnx_lock:
                stream = self._speaker_extractor.create_stream()
                stream.accept_waveform(16000, samples_16k.tolist())
                stream.input_finished()
                if not self._speaker_extractor.is_ready(stream):
                    return None
                emb = np.asarray(self._speaker_extractor.compute(stream), dtype=np.float32)
            norm = float(np.linalg.norm(emb))
            return (emb / norm) if norm > 1e-6 else None
        except Exception:
            return None

    @staticmethod
    def _normalize_echo_text(text: str) -> str:
        return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text.lower())

    def register_tts_spoken_text(self, text: str, est_duration_sec: float | None = None) -> None:
        """登记即将下发给平板外放的 AI 播报文本与预计外放时长，供回声护盾做声纹+文本双模态核对。"""
        norm = self._normalize_echo_text(text)
        if len(norm) < 2:
            return
        now = time.monotonic()
        dur = est_duration_sec if (est_duration_sec is not None and est_duration_sec > 0) else max(1.2, len(norm) * 0.24 + 0.9)
        with self._tts_guard_lock:
            base = max(self._tts_active_until_mono, now)
            self._tts_active_until_mono = min(now + 55.0, base + dur)
            self._recent_tts_texts.append((now, norm))
            cutoff = now - 65.0
            self._recent_tts_texts = [(ts, s) for ts, s in self._recent_tts_texts if ts >= cutoff][-18:]

    def clear_tts_playing_window(self) -> None:
        """当发生打断停止外放时，缩短外放活跃保护窗至 1.8 秒残响尾窗（仍保留近期文本防在途回声包）。"""
        now = time.monotonic()
        with self._tts_guard_lock:
            if self._tts_active_until_mono > now + 1.8:
                self._tts_active_until_mono = now + 1.8

    def register_tts_reference_wav(self, voice_style: str, wav_bytes: bytes) -> bool:
        """从下发的本地合成 WAV 中自动提取 AI 自身音色的 3D-Speaker 512 维声纹（每个音色最多缓存 3 条均值质心）。"""
        if not self.speaker_verify_ready or not wav_bytes:
            return False
        with self._tts_guard_lock:
            existing = self._tts_voice_embeddings.get(voice_style, [])
            if len(existing) >= 3:
                return False
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                if sr <= 0 or n_frames < int(sr * 0.75):
                    return False
                pcm = wf.readframes(n_frames)
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)
            arr16 = self._resample_to_16k(arr, sr)
            emb = self.extract_speaker_embedding(arr16)
            if emb is None:
                return False
            with self._tts_guard_lock:
                bucket = self._tts_voice_embeddings.setdefault(voice_style, [])
                if len(bucket) < 3:
                    bucket.append(emb)
            return True
        except Exception:
            return False

    def compute_tts_self_similarity(self, emb: np.ndarray | None) -> float:
        """计算当前麦克风语音声纹与 AI 自身 TTS 音色库的最大余弦相似度。"""
        if emb is None:
            return 0.0
        with self._tts_guard_lock:
            if not self._tts_voice_embeddings:
                return 0.0
            refs = [vec for bucket in self._tts_voice_embeddings.values() for vec in bucket]
        if not refs:
            return 0.0
        return round(max(float(np.dot(emb, r)) for r in refs), 3)

    def is_tts_self_echo(self, transcript: str, tts_voice_sim: float, driver_sim: float = 0.0) -> bool:
        """
        声学声纹 + 播报文本双模态 AI 自回声判定（即使未开启主驾声纹锁也 100% 拦截平板外放自问自答）：
        1. 声纹直拦：在外放活跃及尾音窗内，若麦克风音频与 AI 自身 TTS 声纹高度吻合 (>=0.54) 且未更接近已录主驾声纹，直接判定自回声；
        2. 文本+声纹联防：若转写文字与最近 28 秒 AI 刚播报的句子高度重合（长句二元组重合 >=70%，或中短句重合 >=62% 且声纹偏像 TTS / 处于外放活跃窗），判定自回声；
        3. 真人短词复述豁免：若真人回答“牦牛火锅”等 2~4 字短词（声纹不像 TTS `tts_voice_sim < 0.42`），绝不误杀！
        """
        if not self.enable_echo_shield:
            return False
        now = time.monotonic()
        with self._tts_guard_lock:
            in_active_window = now <= (self._tts_active_until_mono + 4.5)
            recent = [s for ts, s in self._recent_tts_texts if (now - ts) <= 55.0]

        # 1) 纯声学 AI 自声纹拦截
        if in_active_window and tts_voice_sim >= 0.54:
            if not (self.voiceprint_enabled and self._enrolled_embeddings and driver_sim >= tts_voice_sim - 0.04):
                return True

        norm = self._normalize_echo_text(transcript)
        if len(norm) < 2 or not recent:
            return False

        joined = "|".join(recent)
        if len(norm) >= 2:
            u_bigrams = {norm[i : i + 2] for i in range(len(norm) - 1)}
            r_bigrams: set[str] = set()
            for s in recent:
                for i in range(max(0, len(s) - 1)):
                    r_bigrams.add(s[i : i + 2])
            overlap = (len(u_bigrams & r_bigrams) / max(1, len(u_bigrams))) if u_bigrams else 0.0
        else:
            overlap = 1.0 if norm in joined else 0.0

        # 2) 长句高重合回声 (>=7 字且 70% 二元组重合于 AI 刚说的话，兼容 Edge-TTS MP3 与离线 Kokoro)
        if len(norm) >= 7 and (norm in joined or overlap >= 0.70):
            return True

        # 3) 中短句回声 (处于外放活跃期或声纹偏像 TTS，避免误伤真人在播报结束后复述关键词)
        if len(norm) >= 5 and in_active_window and (norm in joined or overlap >= 0.75):
            return True
        if len(norm) >= 3 and tts_voice_sim >= 0.42 and (norm in joined or overlap >= 0.62):
            return True

        return False

    def identify_cabin_speaker(
        self,
        samples_16k: np.ndarray,
        precomputed_emb: np.ndarray | None = None,
    ) -> tuple[bool, float, str, str]:
        """
        识别当前语音段是否属于已注册的舱内同行白名单（主驾 / 副驾 / 后排伙伴）：
        返回 `(是否放行, 最高余弦相似度, 角色ID, 角色称呼)`。
        """
        if not self.voiceprint_enabled or len(self._enrolled_embeddings) == 0:
            return (True, 1.0, "driver", "主驾车主")
        emb = precomputed_emb if precomputed_emb is not None else self.extract_speaker_embedding(samples_16k)
        if emb is None:
            return (True, 1.0, "driver", "主驾车主")

        best_sim = -1.0
        best_role = "driver"
        best_label = "主驾车主"

        if self._speaker_profiles:
            for r_k, info in self._speaker_profiles.items():
                vecs = info.get("embeddings") or []
                if not vecs:
                    continue
                role_sims = [float(np.dot(emb, ref)) for ref in vecs]
                centroid = np.mean(np.stack(vecs, axis=0), axis=0)
                c_norm = float(np.linalg.norm(centroid))
                if c_norm > 1e-6:
                    role_sims.append(float(np.dot(emb, centroid / c_norm)))
                r_max = max(role_sims)
                if r_max > best_sim:
                    best_sim = r_max
                    best_role = r_k
                    best_label = str(info.get("label") or self._default_role_label(r_k))
        else:
            sims = [float(np.dot(emb, ref)) for ref in self._enrolled_embeddings]
            centroid = np.mean(np.stack(self._enrolled_embeddings, axis=0), axis=0)
            c_norm = float(np.linalg.norm(centroid))
            if c_norm > 1e-6:
                sims.append(float(np.dot(emb, centroid / c_norm)))
            best_sim = max(sims)

        return (best_sim >= self.voiceprint_threshold, round(best_sim, 3), best_role, best_label)

    def verify_driver_voiceprint(self, samples_16k: np.ndarray, precomputed_emb: np.ndarray | None = None) -> tuple[bool, float]:
        """兼容接口：核验当前语音段是否属于舱内已授权同行人声纹库（主驾或已录入副驾旅伴）。"""
        passed, sim, _, _ = self.identify_cabin_speaker(samples_16k, precomputed_emb=precomputed_emb)
        return (passed, sim)

    async def enroll_voiceprint_wav_bytes(
        self,
        wav_bytes: bytes,
        role: str = "driver",
        label: str = "",
        apply_gtcrn: bool = False,
    ) -> dict[str, Any]:
        """接收 4 秒舱内成员原声 WAV 提取 512 维 3D-Speaker 声纹入库（浏览器端已做 WebRTC NS，默认不再叠二次 GTCRN 降噪防失真）。"""
        if not self.sherpa_ready and not self.speaker_verify_ready:
            self.init_models()
        if not self.speaker_verify_ready:
            return {"ok": False, "error": "speaker_model_not_ready"}

        def _enroll() -> dict[str, Any]:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                pcm = wf.readframes(wf.getnframes())
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)
            arr16 = self._resample_to_16k(arr, sr)
            clean16 = self.denoise_16k(arr16) if apply_gtcrn else arr16
            if not self._has_human_speech_neural(clean16):
                return {"ok": False, "error": "no_clear_speech"}
            emb = self.extract_speaker_embedding(clean16)
            if emb is None:
                return {"ok": False, "error": "audio_too_short"}

            vp_status = self.register_speaker_embedding(emb, role=role, label=label)
            return {"ok": True, "enrolled_role": role, "voiceprint": vp_status}

        return await asyncio.to_thread(_enroll)

    @staticmethod
    def encode_f32_to_wav_bytes(samples_f32: np.ndarray, sample_rate: int = 16000) -> bytes:
        clipped = np.clip(samples_f32, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def save_last_voice_postcard(self, voices_dir: Path, trip_day: int, altitude_m: float) -> str:
        if not self._last_pcm16_wav:
            return ""
        voices_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{time.strftime('%Y%m%d_%H%M%S')}_D{int(trip_day)}_{int(round(altitude_m))}m_voice.wav"
        out_path = voices_dir / fname
        out_path.write_bytes(self._last_pcm16_wav)
        return str(out_path)

    def transcribe_samples(self, samples_f32: np.ndarray, sample_rate: int = 16000) -> tuple[str, str]:
        self._last_pcm16_wav = self.encode_f32_to_wav_bytes(samples_f32, sample_rate)
        return self._decode(samples_f32, sample_rate)

    def preview(self, pcm: bytes, browser_text: str = "") -> dict[str, Any]:
        """Bounded 16 kHz mono PCM window. Never update wake state, postcards or dialogue."""
        if not self.sherpa_ready or not 16000 <= len(pcm) <= 192000 or len(pcm) % 2:
            return {}
        if self.wakeword.enabled and not self.wakeword.is_awake:
            return {}
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        emb = self.extract_speaker_embedding(samples)
        if self.voiceprint_enabled and emb is None:
            return {}
        passed, sim, _, _ = self.identify_cabin_speaker(samples, emb)
        if not passed:
            return {"rejected": True}
        tts_sim = self.compute_tts_self_similarity(emb)
        text = browser_text or self._decode(samples, 16000)[0]
        if not text or self.is_tts_self_echo(text, tts_sim, sim if self.voiceprint_enabled else 0):
            return {}
        return {"text": text}

    def _decode(self, samples_f32: np.ndarray, sample_rate: int) -> tuple[str, str]:
        if not self.sherpa_ready or self._recognizer is None:
            return ("", "neutral")

        with self._onnx_lock:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sample_rate, samples_f32.tolist())
            self._recognizer.decode_stream(stream)
            raw_text: str = stream.result.text.strip()

        emotion = "neutral"
        if "<|HAPPY|>" in raw_text or "<|Laughter|>" in raw_text:
            emotion = "happy"
        elif "<|SAD|>" in raw_text or "<|Sigh|>" in raw_text or "<|Yawn|>" in raw_text:
            emotion = "tired"
        clean_text = re.sub(r"<\|[^|>]+\|>", "", raw_text).strip()
        clean_text = self.vocab.apply(clean_text)
        return (clean_text, emotion)

    @staticmethod
    def _fix_companion_homophones(text: str) -> str:
        """弥补 SenseVoice CTC 无热词缺陷，仅对无歧义的旅伴唤醒名与核心地标同音错字做轻量纠偏。"""
        if not text:
            return text
        replacements = (
            ("小度小度", "小豆小豆"),
            ("小度小豆", "小豆小豆"),
            ("小豆小度", "小豆小豆"),
            ("你好小度", "你好小豆"),
            ("小度同学", "小豆同学"),
            ("哈喽小度", "哈喽小豆"),
            ("哲多山", "折多山"),
            ("新渡桥", "新都桥"),
            ("崖口", "垭口"),
        )
        out = text
        for wrong, right in replacements:
            if wrong in out:
                out = out.replace(wrong, right)
        return out

    def _has_human_speech_neural(self, arr16: np.ndarray) -> bool:
        """使用 TEN-VAD (或 Silero-VAD) 神经网络精确核验是否含人类声带语音。"""
        if not (self.ten_vad_ready or self.silero_vad_ready) or self._vad_config is None:
            return True
        try:
            import sherpa_onnx  # type: ignore

            vad = sherpa_onnx.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=20)
            win = self._vad_window_size
            for start in range(0, len(arr16), win):
                seg = arr16[start : start + win]
                if len(seg) < win:
                    seg = np.pad(seg, (0, win - len(seg)))
                vad.accept_waveform(seg.tolist())
                if vad.is_speech_detected() or not vad.empty():
                    return True
            return False
        except Exception:
            return True

    @property
    def kws_ready(self) -> bool:
        return self.wakeword.kws_ready

    def _evaluate_16k_pipeline(
        self,
        arr16: np.ndarray,
        bypass_wakeword: bool = False,
        apply_gtcrn: bool = False,
        browser_result: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        统一五阶车规语音识别与唤醒流水线：
        - 浏览器端录音已由 WebRTC 硬件/C++ NS+AEC 预处理，默认 `apply_gtcrn=False` 杜绝双重有损降噪吞抹清辅音；
        - 主机裸接无驱动降噪的物理 USB 麦 (`_mic_loop`) 则可按需启用 `apply_gtcrn=True`。
        """
        # 1) 按需单层 GTCRN 神经网络降噪
        clean16 = self.denoise_16k(arr16) if apply_gtcrn else arr16

        # 2) TEN-VAD / Silero-VAD 神经人声校验
        if not self._has_human_speech_neural(clean16):
            return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "non_speech_noise"}

        # 3) 提取 3D-Speaker 512 维声纹：核验舱内同行白名单（主驾/副驾），再计算与 AI 自身 TTS 声纹相似度
        emb = self.extract_speaker_embedding(clean16)
        if self.voiceprint_enabled and emb is None:
            return {"ok": False, "rejected_reason": "voiceprint_unavailable"}
        passed_vp, sim, spk_role, spk_label = self.identify_cabin_speaker(clean16, precomputed_emb=emb)
        if not passed_vp:
            return {
                "ok": False,
                "text": "",
                "emotion": "neutral",
                "rejected_reason": "voiceprint_mismatch",
                "voiceprint_similarity": sim,
            }

        tts_sim = self.compute_tts_self_similarity(emb)
        if self.is_tts_self_echo("", tts_voice_sim=tts_sim, driver_sim=(sim if self.voiceprint_enabled else 0.0)):
            return {
                "ok": False,
                "text": "",
                "emotion": "neutral",
                "rejected_reason": "tts_self_echo",
                "tts_similarity": tts_sim,
            }

        # 4) 唤醒词门控 (待唤醒休眠态先走 sherpa-onnx KeywordSpotter 声学唤醒检索，未命中直接静默拦截)
        wake_gate_active = bool(self.wakeword.enabled and not bypass_wakeword)
        was_awake = self.wakeword.is_awake if wake_gate_active else True
        acoustic_hit = ""
        if wake_gate_active and not was_awake:
            if self.wakeword.kws_ready:
                acoustic_hit = self.wakeword.spot_keyword_acoustic(clean16, 16000)
                if not acoustic_hit and self.wakeword.sensitivity != "high":
                    return {
                        "ok": False,
                        "text": "",
                        "emotion": "neutral",
                        "rejected_reason": "wakeword_not_detected",
                        "wakeword": self.wakeword.get_status(),
                    }

        # 5) SenseVoice 离线转写 + 播报文本双模态自回声终审
        if browser_result:
            txt, emo = browser_result
            self._last_pcm16_wav = self.encode_f32_to_wav_bytes(clean16)
        else:
            txt, emo = self.transcribe_samples(clean16, 16000)
        stripped = re.sub(r"[\s\.,!?;:。，！？；：、~～…\-—]+", "", txt)
        if not stripped and not acoustic_hit:
            return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "empty_transcript"}
        if stripped and self.is_tts_self_echo(
            stripped,
            tts_voice_sim=tts_sim,
            driver_sim=(sim if self.voiceprint_enabled else 0.0),
        ):
            return {
                "ok": False,
                "text": "",
                "emotion": "neutral",
                "rejected_reason": "tts_self_echo",
                "tts_similarity": tts_sim,
            }

        # 唤醒状态机流转：待唤醒态唤醒 / 已唤醒连续对话窗口 / “退下”主动休眠
        woke_this_turn = False
        matched_wake_word = ""
        if wake_gate_active:
            if not was_awake:
                matched_kw, cmd_text, wake_only = self.wakeword.match_and_strip_transcript_prefix(
                    txt,
                    acoustic_hit=acoustic_hit,
                )
                if not matched_kw:
                    return {
                        "ok": False,
                        "text": "",
                        "emotion": "neutral",
                        "rejected_reason": "wakeword_not_detected",
                        "wakeword": self.wakeword.get_status(),
                    }
                self.wakeword.wake_up(matched_kw, wake_only=wake_only)
                woke_this_turn = True
                matched_wake_word = matched_kw
                if wake_only:
                    return {
                        "ok": True,
                        "wake_only": True,
                        "woke_this_turn": True,
                        "wake_word": matched_kw,
                        "text": "",
                        "raw_text": txt,
                        "emotion": emo,
                        "speaker_role": spk_role,
                        "speaker_label": spk_label,
                        "voiceprint_similarity": sim,
                        "tts_similarity": tts_sim,
                        "denoised": self.gtcrn_ready,
                        "wakeword": self.wakeword.get_status(),
                    }
                txt = cmd_text
                stripped = re.sub(r"[\s\.,!?;:。，！？；：、~～…\-—]+", "", txt)
            else:
                if self.wakeword.is_sleep_dismiss_command(txt):
                    self.wakeword.enter_standby()
                    return {
                        "ok": True,
                        "sleep_dismiss": True,
                        "text": "",
                        "raw_text": txt,
                        "emotion": emo,
                        "speaker_role": spk_role,
                        "speaker_label": spk_label,
                        "voiceprint_similarity": sim,
                        "tts_similarity": tts_sim,
                        "denoised": self.gtcrn_ready,
                        "wakeword": self.wakeword.get_status(),
                    }
                matched_kw, cmd_text, wake_only = self.wakeword.match_and_strip_transcript_prefix(txt)
                if matched_kw:
                    self.wakeword.wake_up(matched_kw, wake_only=wake_only)
                    woke_this_turn = True
                    matched_wake_word = matched_kw
                    if wake_only:
                        return {
                            "ok": True,
                            "wake_only": True,
                            "woke_this_turn": True,
                            "wake_word": matched_kw,
                            "text": "",
                            "raw_text": txt,
                            "emotion": emo,
                            "speaker_role": spk_role,
                            "speaker_label": spk_label,
                            "voiceprint_similarity": sim,
                            "tts_similarity": tts_sim,
                            "denoised": self.gtcrn_ready,
                            "wakeword": self.wakeword.get_status(),
                        }
                    txt = cmd_text
                    stripped = re.sub(r"[\s\.,!?;:。，！？；：、~～…\-—]+", "", txt)
                elif self.wakeword.awake_window_sec > 0 and not self.wakeword._pending_single_shot_command:
                    self.wakeword.wake_up(self.wakeword._last_woken_keyword, wake_only=False)
        elif self.wakeword.enabled and bypass_wakeword:
            # 用户手动按了“按住/点说”物理/屏幕键，直接激活连续对话窗口并顺手剥离可能顺嘴带出的唤醒词前缀
            matched_kw, cmd_text, wake_only = self.wakeword.match_and_strip_transcript_prefix(txt)
            if self.wakeword.awake_window_sec > 0:
                self.wakeword.wake_up(matched_kw or "手动按键", wake_only=wake_only)
            if matched_kw and not wake_only:
                txt = cmd_text
                stripped = re.sub(r"[\s\.,!?;:。，！？；：、~～…\-—]+", "", txt)

        dur_sec = len(clean16) / 16000.0
        if dur_sec < 0.70 and stripped in {"嗯", "啊", "呃", "哦", "噢", "呵", "哈", "唉"}:
            return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "short_filler"}

        return {
            "ok": True,
            "wake_only": False,
            "woke_this_turn": woke_this_turn,
            "wake_word": matched_wake_word,
            "text": txt,
            "emotion": emo,
            "asr_precision": self.asr_precision,
            "speaker_role": spk_role,
            "speaker_label": spk_label,
            "voiceprint_similarity": sim,
            "tts_similarity": tts_sim,
            "denoised": bool(apply_gtcrn and self.gtcrn_ready),
            "wakeword": self.wakeword.get_status(),
        }

    async def transcribe_wav_bytes_detailed(
        self,
        wav_bytes: bytes,
        bypass_wakeword: bool = False,
        apply_gtcrn: bool = False,
        browser_result: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """完整五阶车规识别链（浏览器上传默认 apply_gtcrn=False 避免双重降噪吃字）。"""
        if not self.sherpa_ready:
            await asyncio.to_thread(self.init_models)
        if not self.sherpa_ready:
            return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "asr_not_ready"}

        def _pipeline() -> dict[str, Any]:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                if sr <= 0 or n_frames < int(sr * 0.20):
                    return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "too_short"}
                pcm = wf.readframes(n_frames)
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)

            arr16 = self._resample_to_16k(arr, sr)
            return self._evaluate_16k_pipeline(
                arr16,
                bypass_wakeword=bypass_wakeword,
                apply_gtcrn=apply_gtcrn,
                browser_result=browser_result,
            )

        return await asyncio.to_thread(_pipeline)

    async def transcribe_wav_bytes(self, wav_bytes: bytes) -> tuple[str, str]:
        res = await self.transcribe_wav_bytes_detailed(wav_bytes)
        return (res.get("text", ""), res.get("emotion", "neutral"))

    async def start_mic_listener(self) -> None:
        self.init_models()
        if self.run_mode != "real":
            return
        self._running = True
        self._task = asyncio.create_task(self._mic_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _mic_loop(self) -> None:
        """零刻主机直插 USB 无线领夹麦循环：TEN-VAD + GTCRN 降噪 + 3D-Speaker 声纹锁 + SenseVoice。"""
        try:
            import sherpa_onnx  # type: ignore
            import sounddevice as sd  # type: ignore
        except Exception:
            return

        sample_rate = 16000
        frame_samples = self._vad_window_size
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()

        vad = (
            sherpa_onnx.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=30)
            if (self.ten_vad_ready or self.silero_vad_ready) and self._vad_config is not None
            else None
        )

        def _callback(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
            chunk = indata[:, 0].copy()
            loop.call_soon_threadsafe(lambda: q.put_nowait(chunk) if not q.full() else None)

        device = self.mic_device_name or None
        speech_buf: list[np.ndarray] = []
        speaking = False
        voice_start_ts = 0.0
        last_voice_ts = 0.0
        onset_fired = False
        barge_fired = False

        try:
            with sd.InputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="float32",
                blocksize=frame_samples,
                device=device,
                callback=_callback,
            ):
                while self._running:
                    chunk = await q.get()
                    now = time.monotonic()

                    if vad is not None:
                        vad.accept_waveform(chunk.tolist())
                        is_speech = bool(vad.is_speech_detected())
                    else:
                        rms = float(np.sqrt(np.mean(np.square(chunk))))
                        is_speech = rms >= 0.018

                    if is_speech:
                        if not speaking:
                            speaking = True
                            voice_start_ts = now
                            onset_fired = False
                            barge_fired = False
                            speech_buf.clear()
                        last_voice_ts = now
                        speech_buf.append(chunk)

                        self.mic_active = True
                        if not onset_fired:
                            onset_fired = True
                            if self.on_speech_onset:
                                await self.on_speech_onset()

                        if (
                            not barge_fired
                            and (now - voice_start_ts) >= 0.25
                            and not self.voiceprint_enabled
                            and (not self.wakeword.enabled or self.wakeword.is_awake)
                        ):
                            barge_fired = True
                            if self.on_barge_in:
                                await self.on_barge_in()

                    elif speaking:
                        speech_buf.append(chunk)
                        if vad is not None and not vad.empty():
                            samples = np.array(vad.front.samples, dtype=np.float32)
                            vad.pop()
                            speaking = False
                            if len(samples) >= int(sample_rate * 0.25):
                                res = await asyncio.to_thread(self._evaluate_16k_pipeline, samples, False, True)
                                if res.get("ok"):
                                    if (res.get("wake_only") or res.get("sleep_dismiss")) and self.on_wake_event:
                                        await self.on_wake_event(res)
                                    elif res.get("text") and self.on_utterance:
                                        if res.get("woke_this_turn") and self.on_wake_event:
                                            await self.on_wake_event(res)
                                        await self.on_utterance(str(res["text"]), str(res.get("emotion", "neutral")))
                            speech_buf.clear()
                        elif (now - last_voice_ts) >= 0.58:
                            speaking = False
                            if vad is not None:
                                vad.reset()
                            if (last_voice_ts - voice_start_ts) >= 0.25 and speech_buf:
                                full_audio = np.concatenate(speech_buf)
                                res = await asyncio.to_thread(self._evaluate_16k_pipeline, full_audio, False, True)
                                if res.get("ok"):
                                    if (res.get("wake_only") or res.get("sleep_dismiss")) and self.on_wake_event:
                                        await self.on_wake_event(res)
                                    elif res.get("text") and self.on_utterance:
                                        if res.get("woke_this_turn") and self.on_wake_event:
                                            await self.on_wake_event(res)
                                        await self.on_utterance(str(res["text"]), str(res.get("emotion", "neutral")))
                            speech_buf.clear()
                        self.mic_active = speaking
        except Exception:
            return
        finally:
            self.mic_active = False
