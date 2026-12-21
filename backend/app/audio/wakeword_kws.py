"""
基于开源 k2-fsa/sherpa-onnx 官方 KeywordSpotter (Zipformer 中英双语开放词汇 KWS) 的车载离线语音唤醒引擎：
1. 零重训练开放词汇表 (Open-Vocabulary KWS)：直接调用官方 `sherpa_onnx.KeywordSpotter` 与 `sherpa_onnx.text2token` (`phone+ppinyin` + CMU `en.phone`)，毫秒级热编译任意中英文唤醒词；
2. 角色联动 + 自定义双轨唤醒词：自动跟随当前副驾数字人角色（如小豆、MOSS、钟离、星野爱等）动态增补角色唤醒词，同时支持自定义唤醒词（如“小爱同学”）；
3. 类“小爱同学”完整状态机：
   - 待唤醒守候态 (standby)：车内乘客日常聊天零误触发、零大模型 Token 消耗；
   - 仅喊唤醒词 (“小豆小豆” / “小爱同学”)：零延迟秒回角色专属“我在”短应答并开启连续对话窗口；
   - 唤醒词连带指令 (“小爱同学查一下前面哪有加油站”)：同音拼音前缀剥离后一气呵成直达快脑执行；
   - 连续对话时间窗 (awake_window_sec) 与“退下/休息吧”口头即刻休眠。
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

AVATAR_WAKE_WORDS: dict[str, list[str]] = {
    "hiyori": ["小豆小豆", "你好小豆"],
    "hoshino_ai": ["星野爱", "你好小爱"],
    "senko": ["仙狐小姐", "你好仙狐"],
    "mao_pro": ["星瞳星瞳", "你好星瞳"],
    "haru": ["小春小春", "你好小春"],
    "natori": ["名取飒马", "呼叫领航官"],
    "zhongli": ["钟离先生", "你好钟离"],
    "gongzi": ["呼叫公子", "达达利亚"],
    "mark": ["阿凯阿凯", "你好阿凯"],
    "wanko": ["汪仔汪仔", "你好汪仔"],
    "moss_core": ["呼叫莫斯", "你好莫斯", "嘿莫斯", "HEY MOSS", "HELLO MOSS"],
    # 2026-12 扩充角色唤醒词（与前端 AVATAR_PRESETS 对齐）
    "ren": ["阿连阿连", "你好阿连"],
    "rice": ["米娅米娅", "你好米娅"],
    "enterprise": ["企业企业", "你好企业"],
    "belfast": ["贝尔法斯特", "你好贝法"],
    "bismarck": ["俾斯麦", "你好俾斯麦"],
    "taihou": ["大凤大凤", "你好大凤"],
    "laffey": ["拉菲拉菲", "你好拉菲"],
    "ayanami": ["绫波绫波", "你好绫波"],
    "unicorn": ["独角兽", "你好独角兽"],
    "sirius": ["天狼星", "你好天狼星"],
    "yukikaze": ["雪风雪风", "你好雪风"],
    "prinz_eugen": ["欧根亲王", "你好欧根"],
    "atago": ["爱宕爱宕", "你好爱宕"],
    "akagi": ["赤城赤城", "你好赤城"],
    "shinano": ["信浓信浓", "你好信浓"],
    "cheshire": ["柴郡柴郡", "你好柴郡"],
    "formidable": ["可畏可畏", "你好可畏"],
    "new_jersey": ["新泽西", "你好新泽西"],
    "shimakaze": ["岛风岛风", "你好岛风"],
    "friedrich": ["腓特烈大帝", "你好腓特烈"],
    "roon": ["罗恩罗恩", "你好罗恩"],
    "jean_bart": ["让巴尔", "你好让巴尔"],
    "richelieu": ["黎塞留", "你好黎塞留"],
    "ulrich": ["乌尔里希", "你好乌尔里希"],
    "vanguard": ["前卫前卫", "你好前卫"],
    "helena": ["海伦娜", "你好海伦娜"],
    "suruga": ["骏河骏河", "你好骏河"],
    "perseus": ["英仙座", "你好英仙座"],
    "kurisu": ["红莉栖", "你好助手"],
    "firefly": ["流萤流萤", "你好流萤"],
    "murasame": ["丛雨丛雨", "你好丛雨"],
    "nahida": ["纳西妲", "小吉祥草王"],
}

DEFAULT_CUSTOM_WAKE_WORDS: list[str] = ["小爱同学", "小豆同学"]


def derive_name_wake_phrases(name: str) -> list[str]:
    """由用户自定义的助手名字派生离线 KWS 唤醒词（与 brain.companion_identity.derive_name_wake_words 保持同规则）。"""
    nm = str(name or "").strip()
    if not nm:
        return []
    if nm.isascii():
        low = nm.lower()
        return [f"hey {low}", f"hi {low}"]
    if len(nm) <= 4:
        return [f"{nm}{nm}", f"你好{nm}"]
    return [f"你好{nm}", nm]

SENSITIVITY_PRESETS: dict[str, tuple[float, float]] = {
    "high": (2.0, 0.15),      # 灵敏：适合远场平板自带麦或高速大风噪
    "standard": (1.6, 0.20),  # 标准（默认推荐）：兼顾唤醒率与车内聊天防误触
    "strict": (1.25, 0.28),   # 严格：适合多人热闹聊天场景严防误唤醒
}

SLEEP_DISMISS_PHRASES: set[str] = {
    "退下",
    "退下吧",
    "退一下",
    "退一下吧",
    "先退下",
    "先退下吧",
    "下去吧",
    "休息吧",
    "先休息吧",
    "去休息吧",
    "不用了",
    "不用了谢谢",
    "没事了",
    "没事了退下",
    "进入休眠",
    "停止监听",
}

SLEEP_DISMISS_PINYIN_TUPLES: set[tuple[str, ...]] = {
    ("tui", "xia"),
    ("tui", "xia", "ba"),
    ("xian", "tui", "xia"),
    ("xian", "tui", "xia", "ba"),
    ("xia", "qu", "ba"),
    ("xiu", "xi", "ba"),
    ("xian", "xiu", "xi", "ba"),
    ("qu", "xiu", "xi", "ba"),
    ("jin", "ru", "xiu", "mian"),
    ("ting", "zhi", "jian", "ting"),
}

_PUNCT_STRIP_RE = re.compile(r"[\s\.,!?;:。，！？；：、~～…\-—·\"'“”‘’（）()【】\[\]]+")
_WAKE_ONLY_MODAL_TAIL: set[str] = {"", "啊", "呀", "呢", "哦", "噢", "喂", "诶", "哎"}


def normalize_wake_phrase_for_tokenizer(phrase: str) -> str:
    """将用户输入的唤醒词规整为 sherpa_onnx.text2token(phone+ppinyin) 所需格式（去标点、中英边界插空格、英文大写）。"""
    cleaned = re.sub(r"[^\u4e00-\u9fffA-Za-z\s]", " ", (phrase or "").strip())
    # 在汉字与英文字母交界处插入空格，便于 phone+ppinyin 分词查 CMU en.phone 词典
    cleaned = re.sub(r"([\u4e00-\u9fff])([A-Za-z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"([A-Za-z])([\u4e00-\u9fff])", r"\1 \2", cleaned)
    parts = [p.upper() if p.isascii() else p for p in cleaned.split() if p.strip()]
    return " ".join(parts)


def display_wake_phrase(phrase: str) -> str:
    """生成用于 UI 展示与唤醒词列表去重的整洁词组。"""
    norm = normalize_wake_phrase_for_tokenizer(phrase)
    # 纯中文词组去掉多余空格，含英文词组保留单词间空格
    if all(not ch.isascii() for ch in norm.replace(" ", "")):
        return norm.replace(" ", "")
    return norm


def _char_toneless_unidades(text: str) -> list[tuple[int, str]]:
    """
    将文本拆解为 `(原字符串字符索引, 无声调拼音或大写英文词块)` 序列，
    用于 SenseVoice 转写结果出现同音字（如“嘿莫斯”->“黑莫斯”、“小豆”->“晓豆”）时精准剥离唤醒词前缀。
    """
    try:
        from pypinyin import Style, pinyin
    except Exception:
        pinyin = None  # type: ignore
        Style = None  # type: ignore

    units: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if "\u4e00" <= ch <= "\u9fff":
            if pinyin is not None and Style is not None:
                py = pinyin(ch, style=Style.NORMAL, strict=False)
                syll = (py[0][0] if py and py[0] else ch).lower()
            else:
                syll = ch
            units.append((i, syll))
            i += 1
        elif ch.isascii() and ch.isalpha():
            j = i
            while j < n and text[j].isascii() and text[j].isalpha():
                j += 1
            word = text[i:j].lower()
            # 常见英文唤醒词与中文同音桥接，方便剥离 SenseVoice 可能输出的中英混杂前缀
            if word == "hey":
                units.append((i, "hei"))
            elif word == "moss":
                units.append((i, "mo"))
                units.append((j - 1, "si"))
            else:
                units.append((i, word))
            i = j
        else:
            i += 1
    return units


class WakeWordKWSManager:
    """封装 sherpa-onnx KeywordSpotter 与连续对话唤醒状态机。"""

    def __init__(
        self,
        kws_model_dir: str | Path,
        config_store_path: Path | None = None,
    ) -> None:
        self.kws_model_dir = Path(kws_model_dir) if kws_model_dir else Path()
        self.config_store_path = config_store_path

        self.enabled: bool = False
        self.follow_avatar: bool = True
        self.custom_keywords: list[str] = list(DEFAULT_CUSTOM_WAKE_WORDS)
        self.awake_window_sec: float = 25.0
        self.sensitivity: str = "standard"

        self._active_avatar_id: str = "mao_pro"
        self._force_moss: bool = False
        # 用户为副驾自定义的名字（非空时角色联动唤醒词自动改为按名字派生，如「小满」->「小满小满 / 你好小满」）
        self._custom_name: str = ""

        self.kws_ready: bool = False
        self._spotter: Any = None
        self._tokens_path: Path | None = None
        self._lexicon_path: Path | None = None
        self._empty_kw_path: Path | None = None
        self._kws_lock = threading.Lock()

        self._compiled_inline_keywords: str = ""
        self._active_keywords: list[str] = []
        self._invalid_keywords: list[str] = []

        # 运行期唤醒窗口状态（单调时钟）
        self._awake_until_mono: float = 0.0
        self._hold_awake_for_ai_turn: bool = False
        self._pending_single_shot_command: bool = False
        self._last_woken_keyword: str = ""
        self._last_woken_at_epoch: float = 0.0

        self._load_persisted_config()

    def _load_persisted_config(self) -> None:
        if not self.config_store_path or not self.config_store_path.exists():
            return
        try:
            raw = json.loads(self.config_store_path.read_text(encoding="utf-8"))
            self.enabled = bool(raw.get("enabled", False))
            self.follow_avatar = bool(raw.get("follow_avatar", True))
            raw_custom = raw.get("custom_keywords")
            if isinstance(raw_custom, list):
                cleaned = [display_wake_phrase(str(x)) for x in raw_custom if display_wake_phrase(str(x))]
                self.custom_keywords = cleaned
            win = float(raw.get("awake_window_sec", 25.0))
            self.awake_window_sec = 0.0 if win <= 0 else max(8.0, min(120.0, win))
            sens = str(raw.get("sensitivity", "standard")).strip().lower()
            if sens in SENSITIVITY_PRESETS:
                self.sensitivity = sens
        except Exception:
            pass

    def _save_persisted_config(self) -> None:
        if not self.config_store_path:
            return
        try:
            self.config_store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "enabled": self.enabled,
                "follow_avatar": self.follow_avatar,
                "custom_keywords": self.custom_keywords,
                "awake_window_sec": self.awake_window_sec,
                "sensitivity": self.sensitivity,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self.config_store_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def init_model(self) -> bool:
        """初始化 sherpa-onnx Zipformer 中英双语 KeywordSpotter。"""
        if self.kws_ready and self._spotter is not None:
            self._recompile_keywords()
            return True
        if not self.kws_model_dir or not self.kws_model_dir.exists():
            self.kws_ready = False
            self._recompile_keywords()
            return False

        try:
            import sherpa_onnx  # type: ignore
        except Exception:
            self.kws_ready = False
            self._recompile_keywords()
            return False

        tokens = self.kws_model_dir / "tokens.txt"
        lexicon = self.kws_model_dir / "en.phone"
        if not tokens.is_file():
            self.kws_ready = False
            self._recompile_keywords()
            return False

        def _pick_onnx(prefix: str) -> Path | None:
            # 优先 chunk-16 fp32，其次 int8，兼容任意 epoch 命名
            candidates = sorted(self.kws_model_dir.glob(f"{prefix}-*chunk-16*.onnx"))
            if not candidates:
                candidates = sorted(self.kws_model_dir.glob(f"{prefix}*.onnx"))
            non_int8 = [c for c in candidates if ".int8." not in c.name]
            return non_int8[0] if non_int8 else (candidates[0] if candidates else None)

        enc = _pick_onnx("encoder")
        dec = _pick_onnx("decoder")
        joi = _pick_onnx("joiner")
        if not (enc and dec and joi):
            self.kws_ready = False
            self._recompile_keywords()
            return False

        try:
            empty_kw = self.kws_model_dir / ".runtime_empty_keywords.txt"
            try:
                if not empty_kw.exists():
                    empty_kw.write_text("", encoding="utf-8")
            except Exception:
                tf = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
                tf.close()
                empty_kw = Path(tf.name)

            spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(tokens),
                encoder=str(enc),
                decoder=str(dec),
                joiner=str(joi),
                keywords_file=str(empty_kw),
                num_threads=2,
                keywords_score=1.6,
                keywords_threshold=0.20,
                provider="cpu",
            )
            self._spotter = spotter
            self._tokens_path = tokens
            self._lexicon_path = lexicon if lexicon.is_file() else None
            self._empty_kw_path = empty_kw
            self.kws_ready = True
        except Exception:
            self._spotter = None
            self.kws_ready = False

        self._recompile_keywords()
        return self.kws_ready

    def sync_avatar_context(self, avatar_id: str, force_moss: bool = False, custom_name: str = "") -> None:
        """当副驾切换角色 / 进入 MOSS 模式 / 自定义改名时，毫秒级动态同步唤醒词图（热重编译，无需重启）。"""
        aid = (avatar_id or "mao_pro").strip()
        moss = bool(force_moss or aid == "moss_core")
        # MOSS 模式只称为「MOSS」：不使用数字人自定义昵称派生唤醒词
        cname = "" if moss else (display_wake_phrase((custom_name or "").strip()) if custom_name else "")
        if (
            aid == self._active_avatar_id
            and moss == self._force_moss
            and cname == self._custom_name
            and self._active_keywords
        ):
            return
        self._active_avatar_id = aid
        self._force_moss = moss
        self._custom_name = cname
        self._recompile_keywords()

    def _default_role_phrases(self) -> list[str]:
        """当前角色默认唤醒词：自定义助手名优先；否则按角色/MOSS 模式派生。"""
        if self._custom_name:
            return derive_name_wake_phrases(self._custom_name)
        phrases: list[str] = []
        if self._force_moss:
            phrases.extend(AVATAR_WAKE_WORDS["moss_core"])
        for w in AVATAR_WAKE_WORDS.get(self._active_avatar_id, AVATAR_WAKE_WORDS["mao_pro"]):
            if w not in phrases:
                phrases.append(w)
        return phrases or ["星瞳星瞳", "你好星瞳"]

    def _collect_candidate_phrases(self) -> list[str]:
        phrases: list[str] = []
        if self.follow_avatar:
            for w in self._default_role_phrases():
                disp = display_wake_phrase(w)
                if disp and disp not in phrases:
                    phrases.append(disp)
        for cw in self.custom_keywords:
            disp = display_wake_phrase(cw)
            if disp and disp not in phrases:
                phrases.append(disp)
        if not phrases:
            phrases = list(self._default_role_phrases())
        return phrases

    def _recompile_keywords(self) -> None:
        candidates = self._collect_candidate_phrases()
        score, threshold = SENSITIVITY_PRESETS.get(self.sensitivity, SENSITIVITY_PRESETS["standard"])

        if not self._tokens_path or not self._tokens_path.is_file():
            self._active_keywords = candidates
            self._invalid_keywords = []
            self._compiled_inline_keywords = ""
            return

        try:
            import sherpa_onnx  # type: ignore
        except Exception:
            self._active_keywords = candidates
            self._invalid_keywords = []
            self._compiled_inline_keywords = ""
            return

        tokens_type = "phone+ppinyin" if (self._lexicon_path and self._lexicon_path.is_file()) else "ppinyin"
        lex_str = str(self._lexicon_path) if (self._lexicon_path and self._lexicon_path.is_file()) else None

        valid_phrases: list[str] = []
        invalid_phrases: list[str] = []
        inline_entries: list[str] = []

        for phrase in candidates:
            norm = normalize_wake_phrase_for_tokenizer(phrase)
            if not norm:
                continue
            try:
                encoded = sherpa_onnx.text2token(
                    texts=[norm],
                    tokens=str(self._tokens_path),
                    tokens_type=tokens_type,
                    lexicon=lex_str,
                )
            except Exception:
                encoded = []
            if encoded and encoded[0]:
                tag = phrase.replace(" ", "_").replace("/", "_")
                tok_str = " ".join(str(t) for t in encoded[0])
                inline_entries.append(f"{tok_str} :{score:.2f} #{threshold:.2f} @{tag}")
                valid_phrases.append(phrase)
            else:
                invalid_phrases.append(phrase)

        # 若用户填的全是生僻 OOV 英文词导致全部落空，保底挂载当前角色默认中文唤醒词防死锁
        if not inline_entries:
            fallback = self._default_role_phrases()
            for phrase in fallback:
                norm = normalize_wake_phrase_for_tokenizer(phrase)
                try:
                    encoded = sherpa_onnx.text2token(
                        texts=[norm],
                        tokens=str(self._tokens_path),
                        tokens_type=tokens_type,
                        lexicon=lex_str,
                    )
                except Exception:
                    encoded = []
                if encoded and encoded[0]:
                    tag = phrase.replace(" ", "_")
                    tok_str = " ".join(str(t) for t in encoded[0])
                    inline_entries.append(f"{tok_str} :{score:.2f} #{threshold:.2f} @{tag}")
                    valid_phrases.append(phrase)

        self._active_keywords = valid_phrases or candidates
        self._invalid_keywords = invalid_phrases
        self._compiled_inline_keywords = "/".join(inline_entries)

    def update_config(
        self,
        enabled: bool | None = None,
        follow_avatar: bool | None = None,
        custom_keywords: list[str] | str | None = None,
        awake_window_sec: float | None = None,
        sensitivity: str | None = None,
    ) -> dict[str, Any]:
        if enabled is not None:
            self.enabled = bool(enabled)
            if not self.enabled:
                self.enter_standby()
        if follow_avatar is not None:
            self.follow_avatar = bool(follow_avatar)
        if custom_keywords is not None:
            if isinstance(custom_keywords, str):
                parts = re.split(r"[,，;；/|\n]+", custom_keywords)
            else:
                parts = [str(x) for x in custom_keywords]
            dedup: list[str] = []
            for p in parts:
                disp = display_wake_phrase(p)
                if disp and len(disp) >= 2 and disp not in dedup:
                    dedup.append(disp)
            self.custom_keywords = dedup[:12]
        if awake_window_sec is not None:
            val = float(awake_window_sec)
            self.awake_window_sec = 0.0 if val <= 0 else max(8.0, min(120.0, val))
        if sensitivity is not None:
            s = str(sensitivity).strip().lower()
            if s in SENSITIVITY_PRESETS:
                self.sensitivity = s

        if self.enabled and not self.kws_ready:
            self.init_model()
        else:
            self._recompile_keywords()
        self._save_persisted_config()
        return self.get_status()

    @property
    def awake_remaining_sec(self) -> float:
        if not self.enabled:
            return 0.0
        now = time.monotonic()
        rem = self._awake_until_mono - now
        if rem > 0:
            return round(rem, 1)
        if self._hold_awake_for_ai_turn:
            return max(5.0, self.awake_window_sec or 10.0)
        return 0.0

    @property
    def is_awake(self) -> bool:
        if not self.enabled:
            return True
        return self.awake_remaining_sec > 0.0

    def wake_up(self, matched_keyword: str = "", wake_only: bool = False) -> None:
        now = time.monotonic()
        self._last_woken_keyword = matched_keyword.replace("_", " ")
        self._last_woken_at_epoch = time.time()
        if self.awake_window_sec <= 0:
            if wake_only:
                # 单句唤醒模式下若仅喊了唤醒词（“小爱同学”），留出 12 秒听取紧接着的那一句指令
                self._pending_single_shot_command = True
                self._awake_until_mono = now + 12.0
            else:
                self._pending_single_shot_command = False
                self._awake_until_mono = 0.0
                self._hold_awake_for_ai_turn = False
        else:
            self._pending_single_shot_command = False
            self._awake_until_mono = now + self.awake_window_sec

    def mark_ai_turn_started(self, from_awake_dialogue: bool = True) -> None:
        if not self.enabled:
            return
        if self._pending_single_shot_command:
            # 单句指令已被消费，回答结束后不再续期
            self._pending_single_shot_command = False
            self._awake_until_mono = 0.0
            self._hold_awake_for_ai_turn = False
            return
        if from_awake_dialogue and self.awake_window_sec > 0 and self.is_awake:
            self._hold_awake_for_ai_turn = True

    def mark_ai_turn_finished(self, is_proactive: bool = False) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if self._hold_awake_for_ai_turn and self.awake_window_sec > 0:
            self._hold_awake_for_ai_turn = False
            self._awake_until_mono = now + self.awake_window_sec
        elif is_proactive and self.awake_window_sec > 0:
            # AI 主动向车主搭话/预警播报完毕后，自然留出 15 秒免唤醒接话窗口
            self._awake_until_mono = max(self._awake_until_mono, now + min(15.0, self.awake_window_sec))
        else:
            self._hold_awake_for_ai_turn = False

    def enter_standby(self) -> None:
        self._awake_until_mono = 0.0
        self._hold_awake_for_ai_turn = False
        self._pending_single_shot_command = False

    def get_status(self) -> dict[str, Any]:
        rem = self.awake_remaining_sec
        return {
            "enabled": self.enabled,
            "engine": "sherpa-onnx-kws-zipformer-zh-en-3M" if self.kws_ready else "pinyin-fallback",
            "kws_ready": self.kws_ready,
            "state": ("awake" if rem > 0 else "standby") if self.enabled else "always_listen",
            "is_awake": (rem > 0) if self.enabled else True,
            "awake_remaining_sec": rem,
            "awake_window_sec": self.awake_window_sec,
            "follow_avatar": self.follow_avatar,
            "sensitivity": self.sensitivity,
            "custom_keywords": list(self.custom_keywords),
            "active_keywords": list(self._active_keywords),
            "primary_keyword": (
                self._active_keywords[0]
                if self._active_keywords
                else (self._default_role_phrases()[0] if self._default_role_phrases() else "星瞳星瞳")
            ),
            "invalid_keywords": list(self._invalid_keywords),
            "last_woken_keyword": self._last_woken_keyword,
        }

    def spot_keyword_acoustic(self, samples_16k: np.ndarray, sample_rate: int = 16000) -> str:
        """在 16kHz 降噪音频上运行 sherpa-onnx Zipformer KeywordSpotter 声学唤醒检测。"""
        if not self.kws_ready or self._spotter is None or not self._compiled_inline_keywords:
            return ""
        if samples_16k.size < int(sample_rate * 0.22):
            return ""
        with self._kws_lock:
            try:
                stream = self._spotter.create_stream(self._compiled_inline_keywords)
                stream.accept_waveform(sample_rate, samples_16k.tolist())
                # 官方要求尾部补 0.66s 静音帧以冲刷流式 Transducer 尾部 blank
                tail_pad = np.zeros(int(0.66 * sample_rate), dtype=np.float32)
                stream.accept_waveform(sample_rate, tail_pad.tolist())
                stream.input_finished()
                while self._spotter.is_ready(stream):
                    self._spotter.decode_stream(stream)
                    hit = self._spotter.get_result(stream)
                    if hit:
                        self._spotter.reset_stream(stream)
                        return str(hit).strip().replace("_", " ")
            except Exception:
                return ""
        return ""

    def match_and_strip_transcript_prefix(
        self,
        transcript: str,
        acoustic_hit: str = "",
    ) -> tuple[str, str, bool]:
        """
        从 ASR 转写文本头部识别并剥离唤醒词（支持无声调拼音同音容错，如“黑莫斯”==“嘿莫斯”、“晓豆”==“小豆”）。
        返回: `(matched_keyword, remaining_command_text, is_wake_only)`
        """
        raw = (transcript or "").strip()
        if not raw:
            if acoustic_hit:
                return (acoustic_hit, "", True)
            return ("", "", False)

        # 按长度降序排列候选唤醒词，优先完整剥离长词（如优先剥离“你好小豆”而非“小豆”）
        ordered_kws = sorted(
            self._active_keywords,
            key=lambda x: len(x.replace(" ", "")),
            reverse=True,
        )
        if acoustic_hit and acoustic_hit not in ordered_kws:
            ordered_kws.insert(0, acoustic_hit)

        txt_units = _char_toneless_unidades(raw)
        matched_kw = ""
        cut_char_idx = -1

        for kw in ordered_kws:
            kw_units = _char_toneless_unidades(kw)
            if not kw_units or len(txt_units) < len(kw_units):
                continue
            kw_sylls = [u[1] for u in kw_units]
            m_len = len(kw_sylls)
            # 允许唤醒词前最多带 3 个语气助词（如“哎，小爱同学，...”）
            max_offset = min(4, len(txt_units) - m_len + 1)
            for offset in range(max_offset):
                win_sylls = [txt_units[offset + k][1] for k in range(m_len)]
                if win_sylls == kw_sylls:
                    matched_kw = kw
                    last_char_pos = txt_units[offset + m_len - 1][0]
                    # 若最后一个匹配单元是英文单词，推进完整个英文单词
                    end_pos = last_char_pos + 1
                    while end_pos < len(raw) and raw[last_char_pos].isascii() and raw[end_pos].isascii() and raw[end_pos].isalpha():
                        end_pos += 1
                    cut_char_idx = end_pos
                    break
            if cut_char_idx >= 0:
                break

        if cut_char_idx >= 0:
            rest = raw[cut_char_idx:]
            rest_clean = re.sub(r"^[\s\.,!?;:。，！？；：、~～…\-—]+", "", rest).strip()
            rest_bare = _PUNCT_STRIP_RE.sub("", rest_clean)
            if rest_bare in _WAKE_ONLY_MODAL_TAIL:
                return (matched_kw or acoustic_hit, "", True)
            return (matched_kw or acoustic_hit, rest_clean, False)

        if acoustic_hit:
            # 声学 KWS 明确命中，但 SenseVoice 把极短的英文唤醒词（如 Hey Moss）转成了残缺词
            bare = _PUNCT_STRIP_RE.sub("", raw)
            if len(bare) <= max(5, len(acoustic_hit.replace(" ", "")) + 2):
                return (acoustic_hit, "", True)
            return (acoustic_hit, raw, False)

        return ("", raw, False)

    @staticmethod
    def is_sleep_dismiss_command(text: str) -> bool:
        bare = _PUNCT_STRIP_RE.sub("", (text or "").strip())
        if not bare:
            return False
        if bare in SLEEP_DISMISS_PHRASES:
            return True
        sylls = tuple(u[1] for u in _char_toneless_unidades(bare))
        return sylls in SLEEP_DISMISS_PINYIN_TUPLES
