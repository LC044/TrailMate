"""
TrailMate 离线语音识别 (SenseVoice) 专属热词与同音纠偏词库引擎 (ASRVocabularyLexicon)：
- 针对 SenseVoice-Small CTC 解码不支持外部 FST 热词图的特性，提供三层零延迟本地后处理纠偏：
  1. 定向错词替换 (Explicit Replacements)：如 `小度 -> 小豆`、`崖口 -> 垭口`、`莫斯 -> MOSS`，按最长词优先匹配；
  2. 专属热词拼音纠偏 (Phonetic Hotwords)：用户仅需填写正确词（如 `折多山`、`南迦巴瓦`、`鲁朗石锅鸡`、`星瞳`），
     自动按无声调拼音（2 字及以上精确同音，3 字及以上兼容平翘舌 z/zh,c/ch,s/sh 与前后鼻音 in/ing,en/eng）纠正同音错字；
  3. 当前旅程路线地标与座驾自动热词增强 (`auto_route_hotwords`)：自动将沿途路书节点纳入拼音热词池。
- 持久化于 `data/trips/asr_vocabulary.json`，支持 `mtime` 热加载与 Web 设置中心可视化增删、实时试测。
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_ASR_HOTWORDS: list[str] = [
    "小豆",
    "星瞳",
    "折多山",
    "新都桥",
    "色季拉山",
    "南迦巴瓦",
    "然乌湖",
    "怒江七十二拐",
    "鲁朗石锅鸡",
    "墨竹工卡",
]

DEFAULT_ASR_REPLACEMENTS: dict[str, str] = {
    "小度小度": "小豆小豆",
    "小度小豆": "小豆小豆",
    "小豆小度": "小豆小豆",
    "你好小度": "你好小豆",
    "小度同学": "小豆同学",
    "哈喽小度": "哈喽小豆",
    "哲多山": "折多山",
    "新渡桥": "新都桥",
    "崖口": "垭口",
}

# 高频日常语法功能词保护表：防止 2 字同音热词误伤基础日常口语词汇
_PROTECTED_COMMON_2CHAR: set[str] = {
    "我们", "你们", "他们", "她们", "它们", "自己", "什么", "怎么", "为什么",
    "现在", "今天", "明天", "昨天", "刚才", "马上", "已经", "可以", "需要",
    "知道", "觉得", "没有", "不是", "还是", "或者", "因为", "所以", "如果",
    "前面", "后面", "左边", "右边", "上面", "下面", "里面", "外面", "这里",
    "那里", "哪里", "哪儿", "多少", "几个", "一点", "一下", "一个", "一样",
    "时间", "时候", "地方", "东西", "问题", "情况", "开始", "结束", "休息",
    "开车", "停车", "超车", "减速", "加速", "导航", "海拔", "车速", "天气",
}

_CJK_CHAR_RE = re.compile(r"^[\u4e00-\u9fff]+$")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_SPLIT_TOKENS_RE = re.compile(r"[,，、;；\r\n]+")


def _to_toneless_pinyin(word: str) -> tuple[str, ...]:
    """将纯汉字字符串转换为无声调小写拼音元组。"""
    try:
        from pypinyin import Style, pinyin

        raw = pinyin(word, style=Style.NORMAL, strict=False)
        return tuple((item[0] if item else ch).lower() for item, ch in zip(raw, word))
    except Exception:
        return tuple(word)


def _fuzzy_syllable(syll: str) -> str:
    """平翘舌 (zh/ch/sh -> z/c/s) 与前后鼻音 (ing/eng -> in/en) 归一化。"""
    s = syll.lower()
    if s.startswith("zh"):
        s = "z" + s[2:]
    elif s.startswith("ch"):
        s = "c" + s[2:]
    elif s.startswith("sh"):
        s = "s" + s[2:]
    if s.endswith("ing"):
        s = s[:-3] + "in"
    elif s.endswith("eng"):
        s = s[:-3] + "en"
    return s


def _to_fuzzy_pinyin(sylls: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_fuzzy_syllable(s) for s in sylls)


_LANDMARK_SUFFIX_RE = re.compile(r"(垭口|观景台|服务区|国际小镇|特长隧道|特大桥|大桥|隧道)$")


def clean_route_landmark_term(raw_name: str) -> list[str]:
    """从路书节点全名中提取适合作为语音热词的纯净专有名词（同时提取全名与去后缀主干词，如“东达山垭口”+“东达山”）。"""
    if not raw_name:
        return []
    no_paren = re.sub(r"[\(（][^\)）]*[\)）]", " ", raw_name)
    parts = re.split(r"[/／与·\s]+", no_paren)
    out: list[str] = []
    for p in parts:
        w = p.strip()
        if 2 <= len(w) <= 8 and _CJK_CHAR_RE.match(w) and w not in _PROTECTED_COMMON_2CHAR:
            out.append(w)
            stem = _LANDMARK_SUFFIX_RE.sub("", w)
            if stem != w and 2 <= len(stem) <= 8 and stem not in _PROTECTED_COMMON_2CHAR:
                out.append(stem)
    return out


class ASRVocabularyLexicon:
    """支持本地 JSON 持久化、热加载、拼音同音匹配与定向替换的语音识别词库管理器。"""

    def __init__(self, vocab_path: Path | None = None) -> None:
        self.vocab_path = vocab_path
        self._lock = threading.Lock()

        self.auto_route_hotwords: bool = True
        self._custom_hotwords: list[str] = list(DEFAULT_ASR_HOTWORDS)
        self._custom_replacements: dict[str, str] = {}
        self._route_hotwords: list[str] = []
        # 伴侣身份动态词条（助手改名后热同步：新名字热词 + 把内置“小度->小豆”纠偏改指向新名字，不落盘）
        self._companion_hotwords: list[str] = []
        self._companion_replacements: dict[str, str] = {}

        self._merged_replacements: list[tuple[str, str]] = []
        # 按字长分组的拼音索引
        self._exact_py_index: dict[int, dict[tuple[str, ...], str]] = {}
        self._fuzzy_py_index: dict[int, dict[tuple[str, ...], str]] = {}
        self._english_patterns: list[tuple[re.Pattern[str], str]] = []
        self._hotword_lengths_desc: list[int] = []

        self._last_mtime_ns: int = -1
        self._ensure_and_load()

    def _ensure_and_load(self) -> None:
        with self._lock:
            if not self.vocab_path:
                self._rebuild_indices_locked()
                return
            try:
                if not self.vocab_path.exists():
                    self.vocab_path.parent.mkdir(parents=True, exist_ok=True)
                    init_payload = {
                        "_comment": "TrailMate 离线语音识别 (ASR) 专属热词与纠错词库（保存后毫秒级热生效）",
                        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "auto_route_hotwords": True,
                        "hotwords": list(DEFAULT_ASR_HOTWORDS),
                        "replacements": {
                            "小度": "小豆",
                            "崖口": "垭口",
                        },
                    }
                    self.vocab_path.write_text(
                        json.dumps(init_payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                stat = self.vocab_path.stat()
                if stat.st_mtime_ns != self._last_mtime_ns:
                    raw = json.loads(self.vocab_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self.auto_route_hotwords = bool(raw.get("auto_route_hotwords", True))
                        hw_raw = raw.get("hotwords")
                        if isinstance(hw_raw, list):
                            cleaned_hw: list[str] = []
                            seen: set[str] = set()
                            for item in hw_raw:
                                w = str(item).strip()
                                if w and w.lower() not in seen:
                                    seen.add(w.lower())
                                    cleaned_hw.append(w)
                            self._custom_hotwords = cleaned_hw
                        rep_raw = raw.get("replacements")
                        if isinstance(rep_raw, dict):
                            self._custom_replacements = {
                                str(k).strip(): str(v).strip()
                                for k, v in rep_raw.items()
                                if str(k).strip() and str(v).strip()
                            }
                    self._last_mtime_ns = stat.st_mtime_ns
            except Exception:
                pass
            self._rebuild_indices_locked()

    def _save_locked(self) -> None:
        if not self.vocab_path:
            return
        try:
            self.vocab_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "_comment": "TrailMate 离线语音识别 (ASR) 专属热词与纠错词库（保存后毫秒级热生效）",
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "auto_route_hotwords": self.auto_route_hotwords,
                "hotwords": self._custom_hotwords,
                "replacements": self._custom_replacements,
            }
            self.vocab_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._last_mtime_ns = self.vocab_path.stat().st_mtime_ns
        except Exception:
            pass

    def maybe_hot_reload(self) -> None:
        if not self.vocab_path:
            return
        try:
            if self.vocab_path.exists() and self.vocab_path.stat().st_mtime_ns != self._last_mtime_ns:
                self._ensure_and_load()
        except Exception:
            pass

    def _rebuild_indices_locked(self) -> None:
        # 1. 合并内置默认替换 + 用户自定义替换 + 伴侣身份动态替换（改名后最高优先级），按错词长度降序排列
        merged_rep = dict(DEFAULT_ASR_REPLACEMENTS)
        for k, v in self._custom_replacements.items():
            ck = k.strip()
            cv = v.strip()
            if ck and cv:
                merged_rep[ck] = cv
        for k, v in self._companion_replacements.items():
            if k and v:
                merged_rep[k] = v
        self._merged_replacements = sorted(merged_rep.items(), key=lambda kv: len(kv[0]), reverse=True)

        # 2. 构建热词池（伴侣身份名字最高优先 > 用户自定义热词 > 自动路线地标热词）
        active_words: list[str] = []
        seen_lower: set[str] = set()
        sources = list(self._companion_hotwords)
        renamed = bool(self._companion_hotwords)
        for w in self._custom_hotwords:
            # 助手已改名时，跳过旧默认名“小豆”避免与新名字热词互相抢拼音槽位
            if renamed and w.strip() == "小豆":
                continue
            sources.append(w)
        if self.auto_route_hotwords:
            sources.extend(self._route_hotwords)
        for w in sources:
            cw = w.strip()
            if len(cw) < 2:
                continue
            lw = cw.lower()
            if lw not in seen_lower:
                seen_lower.add(lw)
                active_words.append(cw)

        exact_idx: dict[int, dict[tuple[str, ...], str]] = {}
        fuzzy_idx: dict[int, dict[tuple[str, ...], str]] = {}
        eng_pats: list[tuple[re.Pattern[str], str]] = []

        # 按优先级遍历，setdefault 确保用户手工添加的热词不被自动路线词覆盖
        for w in active_words:
            if _CJK_CHAR_RE.match(w):
                n = len(w)
                if n > 12:
                    continue
                py = _to_toneless_pinyin(w)
                exact_idx.setdefault(n, {}).setdefault(py, w)
                if n >= 3:
                    fpy = _to_fuzzy_pinyin(py)
                    fuzzy_idx.setdefault(n, {}).setdefault(fpy, w)
            elif any(ch.isascii() and ch.isalpha() for ch in w):
                # 英文或中英混合词（如 CarPlay, Model Y, MOSS）：忽略大小写与中间可选空格匹配
                tokens = [re.escape(part) for part in w.split() if part]
                if not tokens:
                    continue
                if len(tokens) == 1 and w.isascii() and len(w) >= 3:
                    # 允许驼峰词如 CarPlay 匹配 "car play" 或 "carplay"
                    camel_parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+", w)
                    if len(camel_parts) >= 2:
                        pat_str = r"(?<![A-Za-z])" + r"\s*".join(re.escape(p) for p in camel_parts) + r"(?![A-Za-z])"
                    else:
                        pat_str = r"(?<![A-Za-z])" + re.escape(w) + r"(?![A-Za-z])"
                else:
                    pat_str = r"(?<![A-Za-z])" + r"\s+".join(tokens) + r"(?![A-Za-z])"
                try:
                    eng_pats.append((re.compile(pat_str, re.IGNORECASE), w))
                except re.error:
                    pass

        self._exact_py_index = exact_idx
        self._fuzzy_py_index = fuzzy_idx
        self._english_patterns = eng_pats
        self._hotword_lengths_desc = sorted(
            set(exact_idx.keys()) | set(fuzzy_idx.keys()),
            reverse=True,
        )

    def sync_route_context_terms(self, milestone_names: list[str], vehicle_name: str = "") -> None:
        """同步当前激活旅程的沿途地标与车型名称至动态热词池。"""
        extracted: list[str] = []
        seen: set[str] = set()
        if vehicle_name:
            for term in clean_route_landmark_term(vehicle_name):
                if term not in seen:
                    seen.add(term)
                    extracted.append(term)
        for raw in milestone_names:
            for term in clean_route_landmark_term(raw):
                if term not in seen:
                    seen.add(term)
                    extracted.append(term)
        with self._lock:
            if extracted != self._route_hotwords:
                self._route_hotwords = extracted
                self._rebuild_indices_locked()

    def sync_companion_terms(self, custom_assistant_name: str = "") -> None:
        """伴侣改名后热同步 ASR 词库：把自定义名字挂入热词，并将内置“小度->小豆”类纠偏改指向新名字。

        传空字符串表示恢复默认（移除动态词条，回到内置的“小豆”纠偏）。仅改内存索引，不改写用户词库文件。
        """
        name = str(custom_assistant_name or "").strip()
        if name == "小豆":
            name = ""
        hot: list[str] = []
        reps: dict[str, str] = {}
        if name:
            hot.append(name)
            for wrong, right in DEFAULT_ASR_REPLACEMENTS.items():
                if "小豆" in right:
                    reps[wrong] = right.replace("小豆", name)
            reps.setdefault("小豆", name)
            reps.setdefault("小豆小豆", f"{name}{name}")
            reps.setdefault("你好小豆", f"你好{name}")
        with self._lock:
            if hot == self._companion_hotwords and reps == self._companion_replacements:
                return
            self._companion_hotwords = hot
            self._companion_replacements = reps
            self._rebuild_indices_locked()

    def _correct_cjk_span(
        self,
        span: str,
        lengths_desc: list[int],
        exact_idx: dict[int, dict[tuple[str, ...], str]],
        fuzzy_idx: dict[int, dict[tuple[str, ...], str]],
    ) -> str:
        m = len(span)
        if m < 2 or not lengths_desc:
            return span
        sylls = _to_toneless_pinyin(span)
        f_sylls = _to_fuzzy_pinyin(sylls)

        chars = list(span)
        occupied = [False] * m

        for w_len in lengths_desc:
            if w_len > m:
                continue
            e_map = exact_idx.get(w_len)
            f_map = fuzzy_idx.get(w_len) if w_len >= 3 else None
            i = 0
            while i <= m - w_len:
                if any(occupied[i : i + w_len]):
                    i += 1
                    continue
                orig_sub = "".join(chars[i : i + w_len])
                if w_len == 2 and orig_sub in _PROTECTED_COMMON_2CHAR:
                    i += 1
                    continue

                matched_word: str | None = None
                if e_map:
                    matched_word = e_map.get(sylls[i : i + w_len])
                if matched_word is None and f_map:
                    matched_word = f_map.get(f_sylls[i : i + w_len])

                if matched_word:
                    if matched_word != orig_sub:
                        chars[i : i + w_len] = list(matched_word)
                    for k in range(i, i + w_len):
                        occupied[k] = True
                    i += w_len
                else:
                    i += 1
        return "".join(chars)

    def apply(self, text: str) -> str:
        """对 ASR 原始识别文本执行定向错词替换 + 专属热词同音/近音纠偏。"""
        if not text:
            return text
        self.maybe_hot_reload()

        with self._lock:
            rep_pairs = list(self._merged_replacements)
            eng_pats = list(self._english_patterns)
            lengths_desc = list(self._hotword_lengths_desc)
            exact_idx = {k: dict(v) for k, v in self._exact_py_index.items()}
            fuzzy_idx = {k: dict(v) for k, v in self._fuzzy_py_index.items()}

        out = text
        # 1) 定向错词映射优先（如 小度 -> 小豆, 莫斯 -> MOSS）
        for wrong, right in rep_pairs:
            if wrong in out and wrong != right:
                out = out.replace(wrong, right)

        # 2) 英文/混合专有词大小写与空格规整（如 car play -> CarPlay）
        for pat, target in eng_pats:
            out = pat.sub(target, out)

        # 3) 连续中文片段按无声调拼音 / 平翘舌前后鼻音滑窗纠偏
        if lengths_desc:
            out = _CJK_SPAN_RE.sub(
                lambda match: self._correct_cjk_span(match.group(0), lengths_desc, exact_idx, fuzzy_idx),
                out,
            )
        return out

    def add_words_or_rules(
        self,
        raw_text: str = "",
        hotwords: list[str] | None = None,
        replacements: dict[str, str] | None = None,
        auto_route_hotwords: bool | None = None,
    ) -> dict[str, Any]:
        """
        支持多种便捷输入：
        - `raw_text`: 逗号/顿号/换行分隔的批量文本，既支持纯热词（`南迦巴瓦，鲁朗石锅鸡`），
          也支持内联映射语法（`小度=小豆` 或 `莫斯->MOSS`）；
        - `hotwords`: 新增或追加的热词列表；
        - `replacements`: 新增或更新的 `{错词: 正确词}` 映射；
        - `auto_route_hotwords`: 是否开启当前路线地标自动热词增强。
        """
        parsed_hw: list[str] = []
        parsed_rep: dict[str, str] = {}

        if raw_text and raw_text.strip():
            for token in _SPLIT_TOKENS_RE.split(raw_text.strip()):
                t = token.strip()
                if not t:
                    continue
                if "->" in t:
                    k, v = t.split("->", 1)
                    if k.strip() and v.strip():
                        parsed_rep[k.strip()] = v.strip()
                elif "=>" in t:
                    k, v = t.split("=>", 1)
                    if k.strip() and v.strip():
                        parsed_rep[k.strip()] = v.strip()
                elif "=" in t:
                    k, v = t.split("=", 1)
                    if k.strip() and v.strip():
                        parsed_rep[k.strip()] = v.strip()
                elif "→" in t:
                    k, v = t.split("→", 1)
                    if k.strip() and v.strip():
                        parsed_rep[k.strip()] = v.strip()
                else:
                    parsed_hw.append(t)

        if hotwords:
            for w in hotwords:
                cw = str(w).strip()
                if cw:
                    parsed_hw.append(cw)
        if replacements:
            for k, v in replacements.items():
                ck = str(k).strip()
                cv = str(v).strip()
                if ck and cv:
                    parsed_rep[ck] = cv

        with self._lock:
            if auto_route_hotwords is not None:
                self.auto_route_hotwords = bool(auto_route_hotwords)

            existing_lower = {w.lower() for w in self._custom_hotwords}
            for w in parsed_hw:
                if len(w) >= 2 and w.lower() not in existing_lower:
                    existing_lower.add(w.lower())
                    self._custom_hotwords.append(w)

            for k, v in parsed_rep.items():
                if k != v:
                    self._custom_replacements[k] = v

            self._save_locked()
            self._rebuild_indices_locked()
        return self.to_public_dict()

    def remove_entry(self, word: str = "", wrong_key: str = "") -> dict[str, Any]:
        w = (word or "").strip()
        rk = (wrong_key or "").strip()
        with self._lock:
            if w:
                self._custom_hotwords = [x for x in self._custom_hotwords if x.lower() != w.lower()]
            if rk:
                self._custom_replacements.pop(rk, None)
            self._save_locked()
            self._rebuild_indices_locked()
        return self.to_public_dict()

    def get_prompt_hint(self, max_items: int = 24) -> str:
        """生成轻量热词上下文提示，辅助大模型理解车主专有名词。"""
        self.maybe_hot_reload()
        with self._lock:
            words = list(self._custom_hotwords[:max_items])
        if not words:
            return ""
        return "、".join(words)

    def to_public_dict(self) -> dict[str, Any]:
        self.maybe_hot_reload()
        with self._lock:
            return {
                "vocab_path": str(self.vocab_path) if self.vocab_path else "",
                "auto_route_hotwords": self.auto_route_hotwords,
                "hotwords": list(self._custom_hotwords),
                "hotword_count": len(self._custom_hotwords),
                "route_hotword_count": len(self._route_hotwords) if self.auto_route_hotwords else 0,
                "route_hotwords_sample": list(self._route_hotwords[:12]) if self.auto_route_hotwords else [],
                "replacements": dict(self._custom_replacements),
                "replacement_count": len(self._custom_replacements),
                "builtin_replacement_count": len(DEFAULT_ASR_REPLACEMENTS),
                "companion_assistant_name": self._companion_hotwords[0] if self._companion_hotwords else "",
            }
