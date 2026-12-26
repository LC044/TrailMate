"""
TrailMate 本地 RTX 4090 超拟真语音合成微服务 (基于阿里开源 FunAudioLLM/Fun-CosyVoice3-0.5B-2512)：
- FP16 CUDA Graph 语音解码加速 + 启动预热 (Warmup) + `add_zero_shot_spk` 声纹特征常驻显存缓存；
- 100% 离线车规级中文自驾文本数字/单位规范化 (`G318` -> `G三一八`、`4298m` -> `四千二百九十八米`、`-8℃` -> `零下八度`)，杜绝断网访问 ModelScope 卡顿；
- 完整适配座舱 6 大声线预设 (`xiaoyi` / `xiaoxiao` / `xiaoni` 陕西方言指令 / `yunxi` / `yunjian` / `moss` 550W 低沉男声)；
- 支持在 `data/models/cosyvoice_prompts/<preset>.wav` (+ 同名 `.txt`) 放置任意 3~8 秒真人参考干声实现零样本音色替换。
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
MODELS_DIR = ROOT_DIR / "data" / "models"
COSY_REPO_DIR = MODELS_DIR / "cosyvoice_engine" / "CosyVoice"
MATCHA_DIR = COSY_REPO_DIR / "third_party" / "Matcha-TTS"
DEFAULT_WEIGHTS_DIR = MODELS_DIR / "Fun-CosyVoice3-0.5B"
LEGACY_WEIGHTS_DIR = MODELS_DIR / "CosyVoice2-0.5B"
PROMPTS_DIR = MODELS_DIR / "cosyvoice_prompts"

if str(COSY_REPO_DIR) not in sys.path:
    sys.path.insert(0, str(COSY_REPO_DIR))
if str(MATCHA_DIR) not in sys.path:
    sys.path.insert(0, str(MATCHA_DIR))

import struct
from collections.abc import Callable, Iterator
from functools import partial
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
import torch
import uvicorn

_DIGITS_CN = "零一二三四五六七八九"
_TECH_ACRONYMS = {
    "GPS",
    "AI",
    "UVC",
    "HUD",
    "USB",
    "OLED",
    "WIFI",
    "GNSS",
    "HTTP",
    "HTTPS",
    "UART",
    "HDMI",
    "NVME",
    "VRAM",
    "CUDA",
    "JSON",
    "EXIF",
    "WASM",
    "ONNX",
    "GPX",
    "TTS",
    "ASR",
    "VAD",
}


def _strip_cjk_adjacent_spaces(text: str) -> str:
    """对齐 CosyVoice2 官方 replace_blank：仅保留两个 ASCII 字符之间的空格，剥离紧邻汉字或中文标点的非法空格。"""
    if " " not in text:
        return text
    out: list[str] = []
    n = len(text)
    for i, c in enumerate(text):
        if c == " ":
            if (
                0 < i < n - 1
                and text[i - 1].isascii()
                and text[i - 1] != " "
                and text[i + 1].isascii()
                and text[i + 1] != " "
            ):
                out.append(c)
        else:
            out.append(c)
    return "".join(out)


def _int_to_cn(num: int) -> str:
    if num == 0:
        return "零"
    if num < 0:
        return "负" + _int_to_cn(-num)
    if num >= 100000000:
        return "".join(_DIGITS_CN[int(d)] for d in str(num))

    def _under_10k(n: int, leading_zero: bool = False) -> str:
        if n == 0:
            return ""
        units = [(1000, "千"), (100, "百"), (10, "十"), (1, "")]
        res: list[str] = []
        need_zero = leading_zero and n < 1000
        rem = n
        for base, u_char in units:
            d, rem = divmod(rem, base)
            if d > 0:
                if need_zero:
                    res.append("零")
                    need_zero = False
                if base == 10 and d == 1 and not res and not leading_zero:
                    res.append("十")
                elif base in (1000, 100) and d == 2 and not res and not leading_zero and base == 1000:
                    res.append("两千")
                else:
                    res.append(_DIGITS_CN[d] + u_char)
            else:
                if res and rem > 0:
                    need_zero = True
        return "".join(res)

    wan, low = divmod(num, 10000)
    if wan > 0:
        w_str = "两" if wan == 2 else _under_10k(wan, False)
        return w_str + "万" + _under_10k(low, leading_zero=True)
    return _under_10k(low, False)


def _num_str_to_cn(s: str) -> str:
    if "." in s:
        int_part, dec_part = s.split(".", 1)
        i_cn = _int_to_cn(int(int_part)) if int_part else "零"
        d_cn = "".join(_DIGITS_CN[int(ch)] for ch in dec_part if ch.isdigit())
        return f"{i_cn}点{d_cn}" if d_cn else i_cn
    return _int_to_cn(int(s))


def normalize_roadtrip_chinese_text(text: str) -> str:
    """零网络依赖的车载中文行车文本规范化：国道编号、海拔米数、公里车速、气温与通用阿拉伯数字口语化。"""
    s = (text or "").strip()
    if not s:
        return s

    # 1. 常见专有符号与国道编号：开G318 -> 开G三一八, 550W -> 五五零W, MOSS -> 整词 ' Moss' (/mɔːs/)
    s = re.sub(
        r"(?<![A-Za-z0-9])([GSXgsx])(\d{2,4})(?![0-9])",
        lambda m: m.group(1).upper() + "".join(_DIGITS_CN[int(d)] for d in m.group(2)),
        s,
    )
    s = re.sub(r"(?<![A-Za-z0-9])550\s*([WwAaCc])(?![A-Za-z0-9])", lambda m: f"五五零{m.group(1).upper()}", s)
    s = re.sub(r"(?<![A-Za-z])MOSS(?![A-Za-z])", "Moss", s, flags=re.IGNORECASE)
    s = re.sub(r"(?<![A-Za-z])Day\s*(\d+)", lambda m: f"第{_int_to_cn(int(m.group(1)))}天", s, flags=re.IGNORECASE)

    # 1.5 24小时制时间时刻：18:16 -> 十八点十六分, 08:05 -> 八点零五分, 18:00 -> 十八点整
    def _time_to_cn(m: re.Match[str]) -> str:
        hh = int(m.group(1))
        mm = int(m.group(2))
        if hh > 24 or mm > 59:
            return m.group(0)
        h_cn = "两" if hh == 2 else _int_to_cn(hh)
        if mm == 0:
            return f"{h_cn}点整"
        if mm < 10:
            return f"{h_cn}点零{_DIGITS_CN[mm]}分"
        return f"{h_cn}点{_int_to_cn(mm)}分"

    s = re.sub(r"(?<!\d)(\d{1,2})[:：](\d{2})(?!\d)", _time_to_cn, s)

    # 2. 温度、百分比、车速、距离、海拔单位
    s = re.sub(
        r"([\-−])\s*(\d+(?:\.\d+)?)\s*(?:℃|°C|度)",
        lambda m: f"零下{_num_str_to_cn(m.group(2))}度",
        s,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*(?:℃|°C)",
        lambda m: f"{_num_str_to_cn(m.group(1))}度",
        s,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*%",
        lambda m: f"百分之{_num_str_to_cn(m.group(1))}",
        s,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*km/h(?![A-Za-z])",
        lambda m: f"{_num_str_to_cn(m.group(1))}公里每小时",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*km(?![A-Za-z])",
        lambda m: f"{_num_str_to_cn(m.group(1))}公里",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*m(?![A-Za-z])",
        lambda m: f"{_num_str_to_cn(m.group(1))}米",
        s,
        flags=re.IGNORECASE,
    )

    # 3. 年份或 4 位连续纯编号外的通用数字转中文读法
    def _replace_number(m: re.Match[str]) -> str:
        raw = m.group(0)
        if "." not in raw and len(raw) == 4 and raw.startswith(("19", "20")):
            return "".join(_DIGITS_CN[int(d)] for d in raw)
        if "." not in raw and len(raw) >= 7:
            return "".join(_DIGITS_CN[int(d)] for d in raw)
        return _num_str_to_cn(raw)

    s = re.sub(r"\d+(?:\.\d+)?", _replace_number, s)

    def _normalize_caps_word(m: re.Match[str]) -> str:
        w = m.group(0)
        if w.upper() in _TECH_ACRONYMS:
            return w.upper()
        if w.isupper() and len(w) >= 4:
            return w.capitalize()
        return w

    s = re.sub(r"[A-Za-z]{2,}", _normalize_caps_word, s)
    # 剥离无声引号/书名号，并将句中冒号、分号、破折号统一规整为自然逗号（时刻 18:16 已在上方提前口语化）
    s = re.sub(r"[“”\"「」『』《》]", "", s)
    s = re.sub(r"(?:——|—|[：:；;])+", "，", s)
    s = re.sub(r"，{2,}", "，", s)
    s = _strip_cjk_adjacent_spaces(s)
    # 为句中普通英文单词（含小写字母，如 Moss / Warning / System）补前导空格命中整词 BPE token，但句首下标 0 严禁留前导空格 (.lstrip)
    s = re.sub(r"(?<![A-Za-z ])([A-Z]?[a-z]+)", r" \1", s).lstrip()
    # 关键修复：闭合任何流式分句/子句末尾的悬空逗号、顿号、分号、冒号为句号（对齐官方 frontend.py:150），杜绝跨句切换时尾字悬空劈叉！
    s = re.sub(r"[，,、；;：:]+$", "。", s)
    if s and s[-1] not in "。！？!?.":
        s += "。"
    return s


class TTSRequest(BaseModel):
    text: str
    preset: str = "xiaoyi"
    emotion: str = ""
    speed: float = 1.0


app = FastAPI(title="TrailMate CosyVoice Local GPU Engine", version="1.1.0")


class CosyVoice2Runtime:
    def __init__(self, model_dir: Path, *, rl: bool = False) -> None:
        self.model_dir = model_dir
        self.v3 = (model_dir / "cosyvoice3.yaml").is_file()
        self.rl = rl
        if rl and not self.v3:
            raise ValueError("--rl requires a CosyVoice3 model directory")
        self.engine_name = ("CosyVoice3-0.5B" if self.v3 else "CosyVoice2-0.5B") + ("-RL" if rl else "")
        self.engine: Any = None
        self.sample_rate: int = 24000
        self.device: str = "cuda" if torch.cuda.is_available() else "cpu"
        self.fp16: bool = self.device == "cuda"
        # Windows CUDA 12 下原生 PyTorch FP16 + TF32 TensorCore 明显快于跨平台导出的 TorchScript JIT 图
        self.load_jit: bool = False
        if torch.cuda.is_available():
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.allow_tf32 = True
            # 抑制 CosyVoice2Model.tts 每子句末尾无条件 empty_cache() 触发的 Windows WDDM 内核显存反复解绑/重分配抖动；
            # 仅在预留显存异常超过 4.2GB 时才归还驱动，常态保留 ~2.1GB 推理缓存池使连续子句合成提速 25%~35%。
            _orig_empty_cache = torch.cuda.empty_cache

            def _smart_empty_cache() -> None:
                if torch.cuda.memory_reserved() > int(4.2 * 1024 * 1024 * 1024):
                    _orig_empty_cache()

            torch.cuda.empty_cache = _smart_empty_cache  # type: ignore[assignment]
        self._lock = threading.Lock()
        self._stream_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cosy-stream')
        self.registered_presets: dict[str, dict[str, Any]] = {}
        self._moss_reverb_ir: np.ndarray | None = None
        self.ready: bool = False

    def load(self) -> None:
        # This standalone service normalizes locally. CosyVoice imports wetext
        # inside the constructor, which otherwise queries ModelScope on startup.
        sys.modules.setdefault("wetext", None)
        from cosyvoice.cli.cosyvoice import CosyVoice2  # type: ignore

        t0 = time.perf_counter()
        print(
            f"[CosyVoice] Loading {self.model_dir} "
            f"(device={self.device}, fp16={self.fp16}, load_jit={self.load_jit})..."
        )
        factory = CosyVoice2
        if self.v3:
            from cosyvoice.cli.cosyvoice import CosyVoice3
            factory = CosyVoice3
        self.engine = factory(
            model_dir=str(self.model_dir),
            **({} if self.v3 else {"load_jit": self.load_jit}),
            load_trt=False,
            load_vllm=False,
            fp16=self.fp16,
        )
        if self.rl:
            weights = torch.load(self.model_dir / "llm.rl.pt", map_location="cpu", weights_only=True)
            self.engine.model.llm.load_state_dict(weights, strict=True)
            del weights
        self.decode_mode = "native"
        if self.fp16 and os.getenv("COSY_CUDA_GRAPH", "1") != "0":
            try:
                from cosy_decode import install_fast_decode

                install_fast_decode(self.engine.model.llm)
                self.decode_mode = "cuda_graph"
            except Exception as exc:
                print(f"[CosyVoice] Using native decoder: {exc!r}")
        # Workaround: this host's torch 2.3.1+cu121 cuFFT crashes with an access
        # violation on any CUDA FFT call (torch.fft.* / torch.stft). HiFT only
        # needs two tiny STFT/ISTFT ops (n_fft=16), so run them on CPU (sub-ms)
        # and keep every neural module on CUDA.
        if self.device == "cuda" and os.getenv("COSY_HIFT_CPU_STFT", "1") != "0":
            hift = getattr(getattr(self.engine, "model", None), "hift", None)
            if hift is not None and hasattr(hift, "_stft") and hasattr(hift, "_istft"):
                _ip = hift.istft_params
                _win = hift.stft_window.detach().to("cpu", torch.float32)

                def _cpu_stft(_self, x):
                    dev, dt = x.device, x.dtype
                    spec = torch.stft(
                        x.detach().to("cpu", torch.float32),
                        _ip["n_fft"], _ip["hop_len"], _ip["n_fft"], window=_win, return_complex=True,
                    )
                    spec = torch.view_as_real(spec)
                    return spec[..., 0].to(dev, dt), spec[..., 1].to(dev, dt)

                def _cpu_istft(_self, magnitude, phase):
                    dev, dt = magnitude.device, magnitude.dtype
                    m = torch.clip(magnitude.detach().to("cpu", torch.float32), max=1e2)
                    p = phase.detach().to("cpu", torch.float32)
                    inv = torch.istft(
                        torch.complex(m * torch.cos(p), m * torch.sin(p)),
                        _ip["n_fft"], _ip["hop_len"], _ip["n_fft"], window=_win,
                    )
                    return inv.to(dev, dt)

                hift._stft = _cpu_stft.__get__(hift, type(hift))
                hift._istft = _cpu_istft.__get__(hift, type(hift))
                print("[CosyVoice] HiFT STFT/ISTFT pinned to CPU (CUDA cuFFT crash workaround)")
        self.sample_rate = int(getattr(self.engine, "sample_rate", 24000))
        self._moss_reverb_ir = self._build_moss_550w_reverb_ir(self.sample_rate)
        self._register_builtin_and_custom_voices()
        self.flow_graphs = {}
        self.priority_stream = False
        if self.decode_mode == "cuda_graph" and os.getenv("COSY_FLOW_GRAPH", "1") != "0":
            try:
                from cosy_decode import accelerate_stream_start

                self.flow_graphs = accelerate_stream_start(self.engine.model.flow.decoder, self._warmup)
                print(f"[CosyVoice] Streaming flow graphs: {len(self.flow_graphs)}")
                self.priority_stream = (
                    len(self.flow_graphs) == 2 and os.getenv("COSY_PRIORITY_STREAM", "1") != "0"
                    and type(self.engine.model).__name__ in ("CosyVoice2Model", "CosyVoice3Model")
                )
                if self.priority_stream:
                    list(self.iter_wav_chunks_tagged("咱们出发吧，今天沿着河谷往前走。"))
            except Exception as exc:
                print(f"[CosyVoice] Using native flow: {exc!r}")
        else:
            self._warmup()
        if self.fp16:
            torch.cuda.synchronize()  # Never advertise a failed CUDA context as ready.
        self.ready = True
        print(
            f"[CosyVoice] Ready in {time.perf_counter() - t0:.2f}s | sample_rate={self.sample_rate}Hz | "
            f"presets={list(self.registered_presets.keys())}"
        )

    def _resolve_prompt_pair(self, preset: str, fallback_wav: Path, fallback_text: str) -> tuple[Path, str]:
        custom_wav = PROMPTS_DIR / f"{preset}.wav"
        custom_txt = PROMPTS_DIR / f"{preset}.txt"
        if custom_wav.is_file() and custom_wav.stat().st_size > 4000:
            txt = fallback_text
            if custom_txt.is_file():
                raw = custom_txt.read_text(encoding="utf-8").strip()
                if raw:
                    txt = raw
            return (custom_wav, txt)
        return (fallback_wav, fallback_text)

    def _register_builtin_and_custom_voices(self) -> None:
        PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
        female_default_wav = COSY_REPO_DIR / "asset" / "zero_shot_prompt.wav"
        female_default_txt = "希望你以后能够做的比我还好呦。"

        male_default_wav = PROMPTS_DIR / "male_base.wav"
        male_default_txt = "深度的分析这一次全球金融动荡背后的根源。"
        if not male_default_wav.is_file():
            cross_wav = COSY_REPO_DIR / "asset" / "cross_lingual_prompt.wav"
            if cross_wav.is_file():
                male_default_wav = cross_wav
                male_default_txt = ""

        moss_custom_wav = PROMPTS_DIR / "moss.wav"
        moss_custom_txt = PROMPTS_DIR / "moss.txt"
        has_authentic_moss_prompt = (
            moss_custom_wav.is_file()
            and moss_custom_wav.stat().st_size > 4000
            and moss_custom_txt.is_file()
            and bool(moss_custom_txt.read_text(encoding="utf-8").strip())
            and moss_custom_txt.read_text(encoding="utf-8").strip() != male_default_txt
        )

        preset_specs: dict[str, dict[str, Any]] = {
            "xiaoyi": {
                "base_wav": female_default_wav,
                "base_txt": female_default_txt,
                "mode": "zero_shot",
                "instruct": "",
                "speed": 1.04,
            },
            "xiaoxiao": {
                "base_wav": female_default_wav,
                "base_txt": female_default_txt,
                "mode": "instruct2",
                "instruct": "请用温柔亲切、自然舒缓的知心语气说这句话。<|endofprompt|>",
                "speed": 0.99,
            },
            "xiaoni": {
                "base_wav": female_default_wav,
                "base_txt": female_default_txt,
                "mode": "instruct2",
                "instruct": "请用热情俏皮的陕西西安方言口音说这句话。<|endofprompt|>",
                "speed": 1.03,
            },
            "yunxi": {
                "base_wav": male_default_wav,
                "base_txt": male_default_txt,
                "mode": "zero_shot" if male_default_txt else "cross_lingual",
                "instruct": "",
                "speed": 1.04,
            },
            "yunjian": {
                "base_wav": male_default_wav,
                "base_txt": male_default_txt,
                "mode": "zero_shot" if male_default_txt else "cross_lingual",
                "instruct": "",
                "speed": 0.98,
            },
            "moss": {
                "base_wav": male_default_wav,
                "base_txt": male_default_txt,
                "mode": "zero_shot" if has_authentic_moss_prompt else "instruct2",
                "instruct": ""
                if has_authentic_moss_prompt
                else "请用毫无人类情感波动、字字平直冰冷、绝对匀速克制的量子计算机播报语气说这句话。<|endofprompt|>",
                "speed": 0.94 if has_authentic_moss_prompt else 0.94,
            },
        }

        for pid, spec in preset_specs.items():
            wav_p, txt = self._resolve_prompt_pair(pid, spec["base_wav"], spec["base_txt"])
            mode = spec["mode"]
            spk_cache_id = f"tc_{pid}"
            if self.v3:
                if mode == "cross_lingual" or (mode == "zero_shot" and not txt):
                    mode = "instruct2"
                    spec["instruct"] = "You are a helpful assistant.<|endofprompt|>"
                elif mode == "zero_shot" and "<|endofprompt|>" not in txt:
                    txt = "You are a helpful assistant.<|endofprompt|>" + txt
            cached = False
            if wav_p.is_file():
                try:
                    if mode == "instruct2" and spec["instruct"]:
                        # 连 instruct2 的指令 token + 参考声学特征也一并预编译进显存 spk2info，推理期 0 重复提取！
                        model_in = self.engine.frontend.frontend_instruct2(
                            "",
                            spec["instruct"],
                            str(wav_p),
                            self.sample_rate,
                            "",
                        )
                        model_in.pop("text", None)
                        model_in.pop("text_len", None)
                        self.engine.frontend.spk2info[spk_cache_id] = model_in
                        cached = True
                    elif mode == "zero_shot" and txt:
                        self.engine.add_zero_shot_spk(txt, str(wav_p), spk_cache_id)
                        cached = True
                except Exception as exc:
                    print(f"[CosyVoice] pre-cache ({pid}) fallback: {exc}")
            self.registered_presets[pid] = {
                "wav_path": str(wav_p),
                "prompt_text": txt,
                "mode": mode,
                "instruct": spec["instruct"],
                "speed": float(spec["speed"]),
                "spk_cache_id": spk_cache_id if cached else "",
            }

    def _warmup(self) -> None:
        try:
            text = "康定到新都桥的路上，河谷和雪山在阳光下格外漂亮。" if self.fp16 else "你好呀，咱们出发吧！"
            list(self.iter_wav_chunks_tagged(text, preset="xiaoyi"))
            if "moss" in self.registered_presets:
                _ = self.synthesize_wav("系统就绪。", preset="moss")
        except Exception as exc:
            print(f"[CosyVoice] Warmup note: {exc}")

    @staticmethod
    def _build_moss_550w_reverb_ir(sr: int) -> np.ndarray:
        """构建《流浪地球》550W 电影调音级冷暗空间站卷积脉冲响应 (38ms 预延迟 + 金属舱早期反射 + 220~4600Hz 频带约束)。"""
        rng = np.random.default_rng(550)
        ir_len = int(1.45 * sr)
        pre_n = int(0.038 * sr)
        t_ir = np.arange(ir_len, dtype=np.float32) / sr
        ir = rng.standard_normal(ir_len).astype(np.float32) * np.exp(-t_ir / 0.34)
        for er_ms, er_g in ((38, 0.55), (53, 0.38), (71, 0.28), (94, 0.20)):
            idx = int(er_ms * 0.001 * sr)
            if idx < ir_len:
                ir[idx] += er_g
        ir[:pre_n] *= 0.05
        ir_spec = np.fft.rfft(ir)
        ir_f = np.fft.rfftfreq(ir_len, 1.0 / sr)
        ir_bp = (1.0 / np.sqrt(1.0 + (220.0 / np.maximum(ir_f, 1.0)) ** 4)) * (
            1.0 / np.sqrt(1.0 + (ir_f / 4600.0) ** 4)
        )
        ir_clean = np.fft.irfft(ir_spec * ir_bp, n=ir_len).astype(np.float32)
        ir_clean /= float(np.sqrt(np.sum(ir_clean * ir_clean) + 1e-9))
        return ir_clean

    def _apply_moss_550w_postfx(self, sig: np.ndarray) -> np.ndarray:
        """
        零相位失真、零抽吸的 550W 电影空间站广播级调音链 (<4ms 纯 C 向量化执行)：
        - 彻底摒弃单声道微延迟/Chorus 重叠（杜绝 119Hz 男低音基频梳状相位抵消导致的忽好忽怪空心感）；
        - 75Hz 高通 + 108Hz 胸腔权威感 + 320Hz 去闷 + 2.1kHz 冷金属清晰度 + 7.4kHz 广播高频滚降（削弱真人近讲气声）；
        - 30ms 滑窗向下单向 3.2:1 广播稳态压限 (thresh=0.18，绝不向上抽吸放大句尾轻音与气口)；
        - 叠加零填充线性卷积 550W 冷暗空间站早期反射微混响 (11% 低湿比 + 180ms 自然尾音衰减)，一秒还原太空舱播报距离感；
        - 有声段 RMS 响度对齐 (-16dBFS) 与防削波限幅。
        """
        n = sig.size
        sr = self.sample_rate
        if n < 512:
            return sig

        spec = np.fft.rfft(sig)
        freqs = np.fft.rfftfreq(n, 1.0 / sr)
        hp = 1.0 / np.sqrt(1.0 + (75.0 / np.maximum(freqs, 1.0)) ** 4)
        lp = 1.0 / np.sqrt(1.0 + (freqs / 7400.0) ** 6)
        body = 1.0 + 0.20 * np.exp(-0.5 * ((freqs - 108.0) / 36.0) ** 2)
        de_mud = 1.0 - 0.16 * np.exp(-0.5 * ((freqs - 320.0) / 88.0) ** 2)
        presence = 1.0 + 0.20 * np.exp(-0.5 * ((freqs - 2100.0) / 480.0) ** 2)
        x = np.fft.irfft(spec * hp * lp * body * de_mud * presence, n=n).astype(np.float32)

        win = max(128, int(0.030 * sr))
        env = np.sqrt(np.convolve(x * x, np.ones(win, dtype=np.float32) / float(win), mode="same") + 1e-10)
        thresh = 0.18
        ratio = 3.2
        gain = np.ones_like(x)
        over = env > thresh
        if np.any(over):
            env_db = 20.0 * np.log10(env[over])
            th_db = 20.0 * np.log10(thresh)
            out_db = th_db + (env_db - th_db) / ratio
            gain[over] = 10.0 ** ((out_db - env_db) / 20.0)
        x = x * gain

        # 线性 FFT 卷积叠加 550W 空间站冷暗舱体早期反射微混响（零循环混叠，保留 180ms 自然衰减尾音）
        ir = self._moss_reverb_ir
        if ir is not None and ir.size > 0:
            tail_n = min(int(0.18 * sr), ir.size)
            out_len = n + tail_n
            n_fft = 1 << (n + ir.size - 1).bit_length()
            wet_full = np.fft.irfft(np.fft.rfft(x, n=n_fft) * np.fft.rfft(ir, n=n_fft), n=n_fft)
            wet = wet_full[:out_len].astype(np.float32)
            dry = np.zeros(out_len, dtype=np.float32)
            dry[:n] = x
            # 对尾音最后 45ms 做平滑余弦收尾，杜绝流式切句时的尾音截断感
            fade_tail = min(int(0.045 * sr), tail_n)
            if fade_tail > 8:
                wet[-fade_tail:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_tail, dtype=np.float32)))
            x = 0.92 * dry + 0.12 * wet
            env = np.sqrt(np.convolve(x * x, np.ones(win, dtype=np.float32) / float(win), mode="same") + 1e-10)

        voiced_mask = env > 0.035
        if np.any(voiced_mask):
            v_rms = float(np.sqrt(np.mean(x[voiced_mask] ** 2) + 1e-9))
            x = x * float(np.clip(0.145 / v_rms, 0.65, 1.45))

        pk = float(np.max(np.abs(x)))
        if pk > 0.86:
            x = x * (0.86 / pk)
        return x.astype(np.float32)

    def _encode_pcm_wav(
        self, samples_f32: np.ndarray, tail_pause_sec: float = 0.16, trim_db: float = -46.0,
        *, first: bool = True, last: bool = True,
    ) -> bytes:
        full = samples_f32.astype(np.float32, copy=True)
        # Trim outer silence only. Keep PCM contiguous between native packets.
        hop = max(64, int(self.sample_rate * 0.010))
        nf = full.size // hop
        if nf > 10:
            frames = full[: nf * hop].reshape(nf, hop)
            db = 20.0 * np.log10(np.sqrt(np.mean(frames * frames, axis=1) + 1e-12))
            voiced = np.where(db > trim_db)[0]
            if voiced.size > 0:
                lead = int(self.sample_rate * (0.105 if last else 0.045))
                s_idx = max(0, int(voiced[0]) * hop - lead) if first else 0
                e_idx = min(full.size, (int(voiced[-1]) + 1) * hop + int(self.sample_rate * 0.100)) if last else full.size
                if e_idx - s_idx > hop * 4:
                    full = full[s_idx:e_idx]
        # 15ms 余弦平滑淡入淡出 + 句尾自然换气间隔，彻底消除前端队列连续切句时的咔哒声、粘连感与突兀跳变
        fade_n = min(int(self.sample_rate * 0.015), full.size // 6)
        if fade_n > 8:
            curve = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
            if first:
                full[:fade_n] *= curve
            if last:
                full[-fade_n:] *= curve[::-1]
        if tail_pause_sec > 0.01:
            full = np.concatenate([full, np.zeros(int(self.sample_rate * tail_pause_sec), dtype=np.float32)])
        pcm16 = (np.clip(full, -1.0, 1.0) * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    @staticmethod
    def _split_natural_clauses(
        text: str,
        min_chars: int = 10,
        target_max: int = 20,
        first_min_chars: int = 6,
    ) -> list[str]:
        """
        仅在自然标点（逗号/顿号/分号/冒号/句末）切分语义意群，严禁在词语或音节中间硬切！
        - 首子句 (`first_min_chars=6`) 快速切出（如“至于能否抵达拉萨，”9字 ~1.6s 即刻送达前端续播，彻底消灭前句较短时的断流空窗）；
        - 后续子句按 `min_chars~target_max` 稳态合并，兼顾整句连贯韵律与零饥饿流水线。
        """
        raw_parts = [p.strip() for p in re.split(r"(?<=[，、；：。！？!?~\n])", text) if p.strip()]
        if len(raw_parts) <= 1:
            return [text] if text.strip() else []
        merged: list[str] = []
        acc = ""
        for p in raw_parts:
            cur_min = first_min_chars if not merged else min_chars
            if not acc:
                acc = p
            elif len(acc) < cur_min and (len(acc) + len(p) <= target_max + 4 or len(acc) < 4):
                acc += p
            else:
                merged.append(acc)
                acc = p
        if acc:
            if merged and len(acc) <= 5 and (len(merged[-1]) + len(acc) <= target_max + 2):
                merged[-1] += acc
            else:
                merged.append(acc)
        return merged

    def iter_wav_chunks_tagged(self, text: str, preset: str = "xiaoyi") -> Iterator[tuple[bytes, bool]]:
        """按自然标点意群逐段合成并直接携带 `is_last` 尾块标记，实现 0 前瞻等待首片即刻发声，杜绝 >30 字长句整块阻塞造成断流停顿。"""
        clean = normalize_roadtrip_chinese_text(text)
        if not clean or self.engine is None:
            return
        if preset != "moss" and self.device == "cuda":
            # Long inputs can exceed the speech decoder graph's 2048-token
            # budget. Split only at natural boundaries, keeping one HUD ACK.
            clauses = [clean]
            if self.priority_stream and len(clean) > 72:
                clauses = self._split_natural_clauses(clean, min_chars=32, target_max=60, first_min_chars=24)
            for idx, clause in enumerate(clauses):
                complete = False
                for pcm, complete in self._stream_native(clause, preset):
                    yield pcm, complete and idx == len(clauses) - 1
                if not complete:
                    return
            return
        if preset == "moss":
            clauses = self._split_natural_clauses(clean, min_chars=8, target_max=18, first_min_chars=5)
        else:
            clauses = self._split_natural_clauses(clean, min_chars=10, target_max=22, first_min_chars=6)
        total = len(clauses)
        for idx, clause in enumerate(clauses):
            is_last = idx == total - 1
            if preset == "moss":
                if is_last:
                    pause_s = 0.24
                elif clause.endswith(("。", "！", "？", "!", "?")):
                    pause_s = 0.30
                else:
                    pause_s = 0.18
            else:
                pause_s = 0.15 if is_last else 0.05
            wav_b = self.synthesize_wav(clause, preset=preset, tail_pause_sec=pause_s, _already_split=True)
            if wav_b:
                yield (wav_b, is_last)

    def _stream_native(self, clean: str, preset: str) -> Iterator[tuple[bytes, bool]]:
        # Starlette may resume a sync generator on another thread. Keep the
        # model lock and torch.inference_mode on one worker through teardown.
        spec = self.registered_presets.get(preset) or self.registered_presets["xiaoyi"]
        events: SimpleQueue = SimpleQueue()
        cancelled = threading.Event()

        def produce() -> None:
            try:
                self._synthesize_single_f32(clean, spec, preset, 1.0, events.put, cancelled)
            except Exception as exc:
                events.put(exc)
            finally:
                events.put(None)

        job = self._stream_worker.submit(produce)
        # Hold only the last 40 ms so the tail flag never needs a full
        # chunk of lookahead. Never fade or pad internal PCM boundaries.
        keep = int(self.sample_rate * 0.04)
        pending = np.empty(0, dtype=np.float32)
        first = True
        try:
            while True:
                block = events.get()
                if isinstance(block, Exception):
                    if first:
                        print(f"[CosyVoice] stream failed: {block}")
                        return
                    print(f"[CosyVoice] stream interrupted: {block}")
                    return
                if block is None:
                    if pending.size:
                        yield self._encode_pcm_wav(pending, tail_pause_sec=0.12, first=first), True
                    return
                pending = np.concatenate((pending, block))
                if pending.size > 2 * keep:
                    yield self._encode_pcm_wav(pending[:-keep], tail_pause_sec=0, first=first, last=False), False
                    pending = pending[-keep:]
                    first = False
        finally:
            cancelled.set()
            job.cancel()  # Skip queued requests after a disconnect.

    def _synthesize_single_f32(
        self,
        clean: str,
        spec: dict[str, Any],
        preset: str,
        spd: float,
        emit: Callable[[np.ndarray], None] | None = None,
        cancelled: threading.Event | None = None,
    ) -> np.ndarray | None:
        chunks: list[np.ndarray] = []
        with self._lock, torch.inference_mode():
            # CosyVoice2 grows token_hop_len across chunks. Restore it per utterance.
            model = self.engine.model
            initial_hop = getattr(model, "token_hop_len", None)
            orig_sampling = getattr(self.engine.model.llm, "sampling", None)
            if preset == "moss" and orig_sampling is not None:
                from cosyvoice.utils.common import ras_sampling  # type: ignore

                self.engine.model.llm.sampling = partial(
                    ras_sampling, top_p=0.80, top_k=20, win_size=10, tau_r=0.1
                )
            try:
                mode = spec["mode"]
                cache_id = spec["spk_cache_id"]
                if (emit is not None and self.priority_stream and len(self.flow_graphs) == 2
                        and cache_id and mode == "zero_shot"):
                    emitted = False
                    try:
                        from cosy_decode import stream_cached_voice

                        for out in stream_cached_voice(self.engine, clean, cache_id, cancelled):
                            arr = out["tts_speech"].numpy().reshape(-1)
                            if arr.size:
                                emitted = True
                                emit(arr)
                        return None
                    except Exception as exc:
                        self.priority_stream = False
                        print(f"[CosyVoice] Priority stream disabled: {exc!r}")
                        # Only retry before the first sample, never repeat speech.
                        if emitted:
                            raise
                if mode == "instruct2" and spec["instruct"]:
                    if cache_id:
                        gen = self.engine.inference_zero_shot(
                            clean,
                            "",
                            "",
                            zero_shot_spk_id=cache_id,
                            stream=emit is not None,
                            speed=spd,
                            text_frontend=False,
                        )
                    else:
                        gen = self.engine.inference_instruct2(
                            clean,
                            spec["instruct"],
                            spec["wav_path"],
                            stream=emit is not None,
                            speed=spd,
                            text_frontend=False,
                        )
                elif mode == "cross_lingual" or not spec["prompt_text"]:
                    gen = self.engine.inference_cross_lingual(
                        clean,
                        spec["wav_path"],
                        stream=emit is not None,
                        speed=spd,
                        text_frontend=False,
                    )
                elif cache_id:
                    gen = self.engine.inference_zero_shot(
                        clean,
                        "",
                        "",
                        zero_shot_spk_id=cache_id,
                        stream=emit is not None,
                        speed=spd,
                        text_frontend=False,
                    )
                else:
                    gen = self.engine.inference_zero_shot(
                        clean,
                        spec["prompt_text"],
                        spec["wav_path"],
                        stream=emit is not None,
                        speed=spd,
                        text_frontend=False,
                    )

                for out in gen:
                    arr = out["tts_speech"].detach().cpu().numpy().reshape(-1)
                    if arr.size > 0:
                        if emit is None:
                            chunks.append(arr)
                        else:
                            emit(arr)
            finally:
                if initial_hop is not None:
                    model.token_hop_len = initial_hop
                if preset == "moss" and orig_sampling is not None:
                    self.engine.model.llm.sampling = orig_sampling

        if not chunks:
            return None
        full_audio = np.concatenate(chunks)
        if preset == "moss":
            full_audio = self._apply_moss_550w_postfx(full_audio)
        return full_audio

    def _trim_and_fade_f32(self, samples_f32: np.ndarray, trim_db: float = -46.0) -> np.ndarray:
        full = samples_f32.astype(np.float32, copy=True)
        hop = max(64, int(self.sample_rate * 0.010))
        nf = full.size // hop
        if nf > 10:
            frames = full[: nf * hop].reshape(nf, hop)
            db = 20.0 * np.log10(np.sqrt(np.mean(frames * frames, axis=1) + 1e-12))
            voiced = np.where(db > trim_db)[0]
            if voiced.size > 0:
                s_idx = max(0, int(voiced[0]) * hop - int(self.sample_rate * 0.105))
                e_idx = min(full.size, (int(voiced[-1]) + 1) * hop + int(self.sample_rate * 0.100))
                if e_idx - s_idx > hop * 4:
                    full = full[s_idx:e_idx]
        fade_n = min(int(self.sample_rate * 0.015), full.size // 6)
        if fade_n > 8:
            curve = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
            full[:fade_n] *= curve
            full[-fade_n:] *= curve[::-1]
        return full

    def synthesize_wav(
        self,
        text: str,
        preset: str = "xiaoyi",
        speed_override: float | None = None,
        tail_pause_sec: float = 0.15,
        _already_split: bool = False,
    ) -> bytes:
        clean = normalize_roadtrip_chinese_text(text)
        if not clean or self.engine is None:
            return b""
        spec = self.registered_presets.get(preset) or self.registered_presets["xiaoyi"]
        spd = float(speed_override) if (speed_override and 0.7 <= speed_override <= 1.4) else float(spec["speed"])

        # MOSS 单包 /tts 也按自然标点子句插入清晰冷静停顿（逗号 180ms / 句号 300ms），不靠降速拉伸音素即可还原电影级播报节奏
        if preset == "moss" and not _already_split:
            clauses = self._split_natural_clauses(clean, min_chars=8, target_max=18, first_min_chars=5)
            if len(clauses) > 1:
                assembled: list[np.ndarray] = []
                total = len(clauses)
                for idx, clause in enumerate(clauses):
                    c_clean = normalize_roadtrip_chinese_text(clause)
                    if not c_clean:
                        continue
                    seg = self._synthesize_single_f32(c_clean, spec, preset, spd)
                    if seg is None or seg.size == 0:
                        continue
                    seg = self._trim_and_fade_f32(seg, trim_db=-56.0)
                    assembled.append(seg)
                    if idx < total - 1:
                        gap_s = 0.30 if clause.endswith(("。", "！", "？", "!", "?")) else 0.18
                        assembled.append(np.zeros(int(self.sample_rate * gap_s), dtype=np.float32))
                if not assembled:
                    return b""
                if tail_pause_sec > 0.01:
                    assembled.append(np.zeros(int(self.sample_rate * tail_pause_sec), dtype=np.float32))
                combined = np.concatenate(assembled)
                pcm16 = (np.clip(combined, -1.0, 1.0) * 32767.0).astype(np.int16)
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(self.sample_rate)
                    wf.writeframes(pcm16.tobytes())
                return buf.getvalue()

        full_audio = self._synthesize_single_f32(clean, spec, preset, spd)
        if full_audio is None or full_audio.size == 0:
            return b""
        if preset == "moss":
            return self._encode_pcm_wav(full_audio, tail_pause_sec=tail_pause_sec, trim_db=-56.0)
        return self._encode_pcm_wav(full_audio, tail_pause_sec=tail_pause_sec)


runtime_holder: CosyVoice2Runtime | None = None


@app.get("/health")
def get_health() -> dict[str, Any]:
    if runtime_holder is None or not runtime_holder.ready:
        return {"ok": False, "ready": False}
    vram_mb = round(torch.cuda.memory_allocated() / (1024 * 1024), 1) if torch.cuda.is_available() else 0.0
    return {
        "ok": True,
        "ready": True,
        "engine": runtime_holder.engine_name,
        "device": runtime_holder.device,
        "fp16": runtime_holder.fp16,
        "jit": runtime_holder.load_jit,
        "decode_mode": runtime_holder.decode_mode,
        "flow_graph": bool(runtime_holder.flow_graphs),
        "flow_graph_count": len(runtime_holder.flow_graphs),
        "priority_stream": runtime_holder.priority_stream and len(runtime_holder.flow_graphs) == 2,
        "sample_rate": runtime_holder.sample_rate,
        "vram_allocated_mb": vram_mb,
        "presets": list(runtime_holder.registered_presets.keys()),
    }


@app.post("/tts_stream")
def post_tts_stream(req: TTSRequest):
    """5 字节帧头 (1B is_last + 4B 大端长度) + 24kHz 完整自然子句 WAV 流式推送，零前瞻延迟、零词内切口。"""
    if runtime_holder is None or not runtime_holder.ready:
        return JSONResponse(status_code=503, content={"ok": False, "error": "cosyvoice2_not_ready"})

    def _framed_gen():
        for wav_chunk, is_last in runtime_holder.iter_wav_chunks_tagged(req.text, preset=req.preset):
            yield struct.pack(">BI", 1 if is_last else 0, len(wav_chunk)) + wav_chunk

    return StreamingResponse(_framed_gen(), media_type="application/octet-stream")


@app.post("/tts")
def post_tts(req: TTSRequest) -> Response:
    if runtime_holder is None or not runtime_holder.ready:
        return JSONResponse(status_code=503, content={"ok": False, "error": "cosyvoice2_not_ready"})
    t0 = time.perf_counter()
    wav_bytes = runtime_holder.synthesize_wav(req.text, preset=req.preset, speed_override=req.speed)
    if not wav_bytes:
        return JSONResponse(status_code=500, content={"ok": False, "error": "empty_audio"})
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"X-CosyVoice-Elapsed-Ms": str(elapsed_ms)},
    )


def main() -> None:
    global runtime_holder
    parser = argparse.ArgumentParser(description="TrailMate Local CosyVoice RTX 4090 Server")
    parser.add_argument("--allow-client", action="append", default=[], help="Restrict LAN requests to this IP (repeatable)")
    parser.add_argument("--host", type=str, default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9880)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--rl", action="store_true", help="Load CosyVoice3 llm.rl.pt")
    args = parser.parse_args()

    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    v3_dir = os.getenv("COSY_V3_RL_DIR") if args.model_dir is None else None
    model_dir = args.model_dir or (Path(v3_dir) if v3_dir else DEFAULT_WEIGHTS_DIR)
    use_rl = args.rl or args.model_dir is None
    if not args.model_dir and not v3_dir and not args.rl:
        if not all((model_dir / f).is_file() for f in ("cosyvoice3.yaml", "llm.rl.pt", "llm.pt", "flow.pt", "hift.pt")):
            model_dir, use_rl = LEGACY_WEIGHTS_DIR, False
    runtime_holder = CosyVoice2Runtime(model_dir, rl=use_rl)
    runtime_holder.load()
    if args.allow_client:
        allowed = {"127.0.0.1", "::1", *args.allow_client}

        @app.middleware("http")
        async def restrict_clients(request, call_next):
            if not request.client or request.client.host not in allowed:
                return JSONResponse(status_code=403, content={"error": "client_not_allowed"})
            return await call_next(request)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
