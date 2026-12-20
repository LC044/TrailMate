"""
TrailMate 专有词与多音字 TTS 发音词库引擎 (PronunciationLexicon)：
- 实现「屏幕显示字幕 / 记忆手账标准汉字」与「送入 TTS 声学模型的注音文本」彻底解耦；
- 统一作用于所有语音合成后端（本机 RTX 4090 CosyVoice2-0.5B、本地 Kokoro v1.0、火山豆包 BigTTS、Edge-TTS）；
- 自动在 `data/tts_pronunciation_lexicon.json` 持久化可编辑 JSON 词典，基于文件 `mtime` 毫秒级热加载（用户直接编辑保存 JSON 或通过 API 增删词条即刻生效，零重启）；
- 内置川藏/青甘/新疆自驾易错地名多音字（如 `川藏线 -> 川葬线`、`新都桥 -> 新督桥`、`折多山 -> 哲多山`）、控车术语（`刹车 -> 沙车`、`调头 -> 掉头`、`行车 -> 形车`）与科幻/国道编号（`550W -> 五五零W`、`G318 -> G三一八`）。
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

_DIGITS_CN = "零一二三四五六七八九"

# 默认内置发音映射表（Key: 标准书面原词 -> Value: 唯一读音同音注音词）
DEFAULT_PRONUNCIATION_MAP: dict[str, str] = {
    # 1. 科幻领航与车辆动力型号（按逐位数字/习惯读音，防止 550W 被读成“五百五十瓦”）
    "550W": "五五零W",
    "550w": "五五零W",
    "550 W": "五五零W",
    "550A": "五五零A",
    "550C": "五五零C",
    "2.0T": "二点零T",
    "1.5T": "一点五T",
    "3.0T": "三点零T",
    "92#": "九十二号",
    "95#": "九十五号",
    "98#": "九十八号",

    # 2. 「藏 (zàng)」系列自驾核心词（彻底杜绝误读为 cáng）
    "川藏南线": "川葬南线",
    "川藏北线": "川葬北线",
    "川藏线": "川葬线",
    "川藏公路": "川葬公路",
    "川藏": "川葬",
    "青藏高原": "青葬高原",
    "青藏线": "青葬线",
    "青藏公路": "青葬公路",
    "青藏": "青葬",
    "滇藏线": "滇葬线",
    "滇藏": "滇葬",
    "新藏线": "新葬线",
    "新藏": "新葬",
    "进藏": "进葬",
    "入藏": "入葬",
    "援藏": "援葬",
    "西藏": "西葬",
    "藏区": "葬区",
    "藏族": "葬族",
    "藏民": "葬民",
    "藏寨": "葬寨",
    "藏式": "葬式",
    "藏餐": "葬餐",
    "藏茶": "葬茶",
    "藏香猪": "葬香猪",
    "藏羚羊": "葬羚羊",
    "藏历": "葬历",
    "藏传": "葬传",
    "藏地": "葬地",
    "藏东": "葬东",
    "藏北": "葬北",
    "藏南": "葬南",
    "雅鲁藏布": "雅鲁葬布",

    # 3. 沿途高频易读错地名多音字
    "折多山": "哲多山",      # 防读成 shé 多山
    "新都桥": "新督桥",      # 都 读 dū，防读成 xīn dōu qiáo
    "成都": "成督",          # 防读成 chéng dōu
    "都江堰": "督江堰",      # 防读成 dōu jiāng yàn
    "昌都": "昌督",          # 防读成 chāng dōu
    "扎什伦布": "渣十伦布",  # 扎 zhā、什 shí，防读成 zā shén
    "日喀则": "日咖则",      # 喀 kā，防读成 kè
    "喀什": "咖什",
    "喀纳斯": "咖纳斯",
    "喀拉峻": "咖拉峻",
    "那曲": "那渠",          # 那曲 nà qū，防读成歌曲的 qǔ
    "色季拉": "瑟季拉",      # 防读成 shǎi
    "色达": "瑟达",
    "吐鲁番": "土鲁番",      # 吐 tǔ，防读成 tù
    "六安": "陆安",          # 六安 lù ān
    "重庆": "虫庆",          # 防读成 zhòng qìng
    "甲居藏寨": "甲居葬寨",

    # 4. 驾驶安全与控车高频多音字
    "调头": "掉头",          # 防读成 tiáo tóu
    "急刹": "急沙",          # 刹 shā，防读成古刹的 chà
    "点刹": "点沙",
    "刹车": "沙车",
    "刹住": "沙住",
    "单行道": "单形道",      # 行 xíng，防读成银行的 háng
    "行车": "形车",
    "行驶": "形驶",
    "通行": "通形",
    "慢行": "慢形",
    "绕行": "绕形",
    "逆行": "逆形",
    "放行": "放形",
    "滑行": "滑形",
    "同行人": "同形人",
    "雪地模式": "雪地模式",
    "低挡": "低档",          # 汽车挡位读四声 dàng，防读成三声阻挡 dǎng
    "高挡": "高档",
    "挂挡": "挂档",
    "换挡": "换档",
    "空挡": "空档",
    "手动M挡": "手动M档",
    "M挡": "M档",
    "D挡": "D档",
    "L挡": "L档",
    "S挡": "S档",
    "一挡": "一档",
    "二挡": "二档",
    "三挡": "三档",
}

# 国道/省道/县道编号正则：G318 -> G三一八, S101 -> S一零一, G219 -> G二一九（支持紧邻汉字如“开G318去拉萨”）
_HIGHWAY_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([GSXgsx])(\d{2,4})(?![0-9])")
# 泛化 550 系列量子计算机型号正则（含中间带空格如 "550 W" / "550 w"）
_MOSS_CODE_RE = re.compile(r"(?<![0-9])550\s*([WwAaCc])(?![A-Za-z0-9])")


class TTSPronunciationLexicon:
    """支持本地 JSON 持久化、热加载与运行时增删的 TTS 发音词库管理器。"""

    def __init__(self, lexicon_path: Path | None = None) -> None:
        self.lexicon_path = lexicon_path
        self._lock = threading.Lock()
        self._custom_entries: dict[str, str] = {}
        self._merged_sorted: list[tuple[str, str]] = []
        self._last_mtime_ns: int = -1
        self._ensure_and_load()

    def _rebuild_sorted(self) -> None:
        merged = dict(DEFAULT_PRONUNCIATION_MAP)
        for k, v in self._custom_entries.items():
            ck = str(k).strip()
            cv = str(v).strip()
            if ck and cv:
                merged[ck] = cv
            elif ck and not cv:
                # 允许用户将某默认词条设为空字符串以禁用该默认映射
                merged.pop(ck, None)
        # 按原词长度降序排列，确保长词（如“川藏南线”）优先于短词（“川藏”）完整匹配
        self._merged_sorted = sorted(merged.items(), key=lambda kv: len(kv[0]), reverse=True)

    def _ensure_and_load(self) -> None:
        with self._lock:
            if not self.lexicon_path:
                self._rebuild_sorted()
                return
            try:
                if not self.lexicon_path.exists():
                    self.lexicon_path.parent.mkdir(parents=True, exist_ok=True)
                    initial_payload = {
                        "_comment": "TrailMate TTS 专有词与多音字发音词库（修改保存后无需重启立即热生效；仅影响语音读音，不改变屏幕字幕文字）",
                        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "custom_entries": {
                            "550W": "五五零W",
                            "川藏线": "川葬线",
                            "新都桥": "新督桥",
                            "折多山": "哲多山",
                        },
                    }
                    self.lexicon_path.write_text(
                        json.dumps(initial_payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                stat = self.lexicon_path.stat()
                if stat.st_mtime_ns != self._last_mtime_ns:
                    raw = json.loads(self.lexicon_path.read_text(encoding="utf-8"))
                    entries = raw.get("custom_entries") if isinstance(raw, dict) else {}
                    if isinstance(entries, dict):
                        self._custom_entries = {str(k).strip(): str(v).strip() for k, v in entries.items() if str(k).strip()}
                    self._last_mtime_ns = stat.st_mtime_ns
            except Exception:
                pass
            self._rebuild_sorted()

    def maybe_hot_reload(self) -> None:
        if not self.lexicon_path:
            return
        try:
            if self.lexicon_path.exists() and self.lexicon_path.stat().st_mtime_ns != self._last_mtime_ns:
                self._ensure_and_load()
        except Exception:
            pass

    def apply(self, text: str) -> str:
        """将原始口语回复转换为 TTS 精准注音文本（不改动原字幕字符串）。"""
        s = (text or "").strip()
        if not s:
            return s
        self.maybe_hot_reload()

        # 1. 先处理 550W / G318 等带空格变体的编号模式
        s = _MOSS_CODE_RE.sub(lambda m: f"五五零{m.group(1).upper()}", s)
        s = _HIGHWAY_CODE_RE.sub(
            lambda m: m.group(1).upper() + "".join(_DIGITS_CN[int(d)] for d in m.group(2)),
            s,
        )

        # 2. 按最长词优先顺序执行多音字与专有词替换
        with self._lock:
            pairs = list(self._merged_sorted)
        for src, dst in pairs:
            if src in s and src != dst:
                s = s.replace(src, dst)
        return s

    def upsert_entries(self, updates: dict[str, str]) -> dict[str, Any]:
        with self._lock:
            for k, v in updates.items():
                ck = str(k).strip()
                if not ck:
                    continue
                cv = str(v).strip()
                if cv:
                    self._custom_entries[ck] = cv
                else:
                    self._custom_entries.pop(ck, None)
            self._save_locked()
            self._rebuild_sorted()
        return self.to_public_dict()

    def remove_custom_entry(self, word: str) -> dict[str, Any]:
        ck = (word or "").strip()
        with self._lock:
            self._custom_entries.pop(ck, None)
            self._save_locked()
            self._rebuild_sorted()
        return self.to_public_dict()

    def _save_locked(self) -> None:
        if not self.lexicon_path:
            return
        try:
            self.lexicon_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "_comment": "TrailMate TTS 专有词与多音字发音词库（修改保存后无需重启立即热生效；仅影响语音读音，不改变屏幕字幕文字）",
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "custom_entries": self._custom_entries,
            }
            self.lexicon_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._last_mtime_ns = self.lexicon_path.stat().st_mtime_ns
        except Exception:
            pass

    def to_public_dict(self) -> dict[str, Any]:
        self.maybe_hot_reload()
        with self._lock:
            return {
                "lexicon_path": str(self.lexicon_path) if self.lexicon_path else "",
                "builtin_count": len(DEFAULT_PRONUNCIATION_MAP),
                "custom_count": len(self._custom_entries),
                "total_active_count": len(self._merged_sorted),
                "custom_entries": dict(self._custom_entries),
                "sample_builtin": {
                    "550W": "五五零W",
                    "G318": "G三一八",
                    "川藏线": "川葬线",
                    "青藏线": "青葬线",
                    "进藏": "进葬",
                    "新都桥": "新督桥",
                    "折多山": "哲多山",
                    "刹车": "沙车",
                    "调头": "掉头",
                    "行车": "形车",
                },
            }
