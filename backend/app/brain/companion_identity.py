"""
伴侣身份档案 (CompanionIdentity) 与单一身份解析器：
统一管理「助手叫什么名字 / 怎么称呼主驾 / 称呼频率 / 自称方式」，以及随身份一起持久化的
形象(avatar_id)、性格(personality)、险段自动 MOSS 开关(auto_moss_hazard)。

设计要点：
1. 持久化于 `data/trips/companion_profile.json`（全局生效，不随旅程切换重置）；
2. 所有下游（系统提示词 / 唤醒词 KWS / ASR 纠偏热词 / 语音应答 / 手账导出 / 前端 HUD）
   统一调用 `resolve_identity()`，杜绝各处硬编码「小豆 / 车主 / 驾驶员」；
3. 所有字段均为用户自由输入，会进入 system prompt 与 KWS 词表，因此统一在此做清洗与校验
   （长度上限、去换行/括号防 prompt 结构注入、禁用与语音控制词撞车）；
4. Web 设置面板（POST /api/companion/profile）与语音工具（set_companion_identity）共用同一存储，
   修改后由主控调用热同步函数立即生效，无需重启。
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .cockpit_tools import AVATAR_CATALOG, PERSONALITY_CATALOG
from .expression import STATES

DEFAULT_ASSISTANT_NAME = "小豆"
DEFAULT_MOSS_NAME = "MOSS"
DEFAULT_AVATAR_ID = "mao_pro"
DEFAULT_PERSONALITY = "lively_cute"

MAX_ASSISTANT_NAME_LEN = 8
MAX_DRIVER_ADDRESS_LEN = 6

VALID_DRIVER_ADDRESS_MODES: tuple[str, ...] = ("rare", "often")
VALID_SELF_REF_MODES: tuple[str, ...] = ("auto", "first_person", "name", "third_person")

# 会与语音控制指令 / 唤醒状态机冲突的敏感词（不允许出现在助手名或称呼里）
_RESERVED_CONTROL_WORDS: tuple[str, ...] = (
    "退下",
    "休息吧",
    "别说话",
    "安静一会",
    "闭嘴",
    "静音",
    "停止监听",
    "退出监听",
    "取消监听",
)

# 清洗：去掉换行、制表符、各种括号与引号，防止 prompt 结构注入
_UNSAFE_CHARS_RE = re.compile(r"[【】\[\]<>{}()（）\"'“”‘’`;；\r\n\t]+")
_WS_RE = re.compile(r"\s+")


def normalize_assistant_name(raw: Any) -> str:
    """清洗助手名字：去首尾空白、去括号/换行等注入字符，过长截断。"""
    s = _UNSAFE_CHARS_RE.sub("", str(raw or ""))
    s = _WS_RE.sub("", s).strip()
    return s[:MAX_ASSISTANT_NAME_LEN]


def normalize_driver_address(raw: Any) -> str:
    """清洗对主驾的称呼：去括号/换行等注入字符，过长截断。"""
    s = _UNSAFE_CHARS_RE.sub("", str(raw or ""))
    s = _WS_RE.sub("", s).strip()
    return s[:MAX_DRIVER_ADDRESS_LEN]


def validate_assistant_name(raw: Any) -> tuple[str, list[str]]:
    """校验助手名字，返回 (清洗后的名字, 错误列表)。空字符串表示恢复默认名字（合法）。"""
    raw_clean = _WS_RE.sub("", _UNSAFE_CHARS_RE.sub("", str(raw or ""))).strip()
    name = raw_clean[:MAX_ASSISTANT_NAME_LEN]
    if not raw_clean:
        return "", []
    if not name:
        return "", ["助手名字包含非法字符，请使用 2~8 个中文或英文字母"]
    errors: list[str] = []
    if len(raw_clean) < 2 or len(raw_clean) > MAX_ASSISTANT_NAME_LEN:
        errors.append(f"助手名字需为 2~{MAX_ASSISTANT_NAME_LEN} 个字（留空可恢复默认「{DEFAULT_ASSISTANT_NAME}」）")
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", name):
        errors.append("助手名字需包含中文或英文字母")
    if name.isascii() and len(name) < 3:
        errors.append("英文名至少需要 3 个字母，方便语音唤醒准确识别")
    for w in _RESERVED_CONTROL_WORDS:
        if w in name:
            errors.append(f"名字与语音控制词「{w}」冲突，请换一个")
            break
    return name, errors


def validate_driver_address(raw: Any) -> tuple[str, list[str]]:
    """校验对主驾的称呼，返回 (清洗后的称呼, 错误列表)。空字符串表示不强制称呼（合法）。"""
    raw_clean = _WS_RE.sub("", _UNSAFE_CHARS_RE.sub("", str(raw or ""))).strip()
    addr = raw_clean[:MAX_DRIVER_ADDRESS_LEN]
    if not raw_clean:
        return "", []
    errors: list[str] = []
    if len(raw_clean) > MAX_DRIVER_ADDRESS_LEN:
        errors.append(f"对主驾的称呼最多 {MAX_DRIVER_ADDRESS_LEN} 个字")
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", addr):
        errors.append("称呼需包含中文或英文字母")
    for w in _RESERVED_CONTROL_WORDS:
        if w in addr:
            errors.append(f"称呼与语音控制词「{w}」冲突，请换一个")
            break
    return addr, errors


def derive_name_wake_words(name: str) -> list[str]:
    """由自定义助手名派生离线 KWS 唤醒词（中文名 2~4 字叠词 + 你好前缀；英文名用 hey/hi 前缀）。"""
    nm = normalize_assistant_name(name)
    if not nm:
        return []
    if nm.isascii():
        low = nm.lower()
        return [f"hey {low}", f"hi {low}"]
    if len(nm) <= 4:
        return [f"{nm}{nm}", f"你好{nm}"]
    return [f"你好{nm}", nm]


def resolve_identity(
    profile: dict[str, Any] | None,
    *,
    avatar_id: str = "",
    personality: str = "",
    voice_preset: str = "",
    force_moss: bool = False,
) -> dict[str, Any]:
    """
    单一身份解析器：输入档案 + 当前形象/性格/声线，输出全系统统一使用的身份视图。

    优先级：MOSS 模式固定为「MOSS」+「驾驶员」（忽略数字人自定义昵称与派生唤醒词）
    > 自定义名字/称呼 > 兜底「小豆」。
    """
    prof = profile if isinstance(profile, dict) else {}
    aid = str(avatar_id or prof.get("avatar_id") or DEFAULT_AVATAR_ID).strip() or DEFAULT_AVATAR_ID
    pers = str(personality or prof.get("personality") or DEFAULT_PERSONALITY).strip() or DEFAULT_PERSONALITY
    moss = bool(
        force_moss
        or aid == "moss_core"
        or pers == "moss_scifi"
        or str(voice_preset or "").strip() == "moss"
    )

    stored_name = normalize_assistant_name(prof.get("assistant_name"))
    custom_addr = normalize_driver_address(prof.get("driver_address"))

    # MOSS 模式只称为「MOSS」：不启用数字人自定义昵称，也不派生自定义名字唤醒词；
    # 档案里的 assistant_name 会保留，切回其他形象/声线后自动恢复生效。
    if moss:
        name = DEFAULT_MOSS_NAME
        custom_name = ""
    else:
        custom_name = stored_name
        name = custom_name or DEFAULT_ASSISTANT_NAME
    driver_address = custom_addr or ("驾驶员" if moss else "")

    addr_mode = str(prof.get("driver_address_mode") or "rare").strip()
    if addr_mode not in VALID_DRIVER_ADDRESS_MODES:
        addr_mode = "rare"

    self_ref_mode = str(prof.get("assistant_self_ref") or "auto").strip()
    if self_ref_mode not in VALID_SELF_REF_MODES:
        self_ref_mode = "auto"
    self_ref = self_ref_mode
    if self_ref == "auto":
        self_ref = "third_person" if moss else "first_person"

    return {
        "assistant_name": name,
        "custom_assistant_name": custom_name,
        "driver_address": driver_address,
        "custom_driver_address": custom_addr,
        "driver_address_mode": addr_mode,
        "assistant_self_ref": self_ref,
        "assistant_self_ref_mode": self_ref_mode,
        "moss_mode": moss,
        "display_name": name,
        # MOSS 模式不使用自定义昵称唤醒词（改用内置 MOSS 唤醒词表）
        "wake_words": derive_name_wake_words(custom_name) if custom_name else [],
    }


class CompanionProfileStore:
    """`data/trips/companion_profile.json` 的加载、校验、持久化与热更新存储。"""

    def __init__(self, store_path: Path | None = None) -> None:
        self.store_path = Path(store_path) if store_path else None
        self._lock = threading.Lock()
        self._profile: dict[str, Any] = self._defaults()
        self._load()

    @staticmethod
    def _defaults() -> dict[str, Any]:
        return {
            "assistant_name": "",
            "driver_address": "",
            "driver_address_mode": "rare",
            "assistant_self_ref": "auto",
            "expression": "auto",
            "mao_expression": False,
            "voice_preset": "",
            "avatar_id": DEFAULT_AVATAR_ID,
            "personality": DEFAULT_PERSONALITY,
            "auto_moss_hazard": False,
            "updated_at": "",
        }

    def _load(self) -> None:
        if not self.store_path or not self.store_path.is_file():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        base = self._defaults()
        name = normalize_assistant_name(raw.get("assistant_name"))
        if validate_assistant_name(name)[1]:
            name = ""
        addr = normalize_driver_address(raw.get("driver_address"))
        if validate_driver_address(addr)[1]:
            addr = ""
        aid = str(raw.get("avatar_id") or base["avatar_id"]).strip()
        pers = str(raw.get("personality") or base["personality"]).strip()
        mode = str(raw.get("driver_address_mode") or base["driver_address_mode"]).strip()
        self_ref = str(raw.get("assistant_self_ref") or base["assistant_self_ref"]).strip()
        self._profile = {
            "assistant_name": name,
            "driver_address": addr,
            "driver_address_mode": mode if mode in VALID_DRIVER_ADDRESS_MODES else "rare",
            "assistant_self_ref": self_ref if self_ref in VALID_SELF_REF_MODES else "auto",
            "mao_expression": raw.get("mao_expression") is True,
            "expression": str(raw.get("expression")) if str(raw.get("expression")) in STATES else "auto",
            "voice_preset": str(raw.get("voice_preset") or ""),
            "avatar_id": aid if aid in AVATAR_CATALOG else DEFAULT_AVATAR_ID,
            "personality": pers if pers in PERSONALITY_CATALOG else DEFAULT_PERSONALITY,
            "auto_moss_hazard": bool(raw.get("auto_moss_hazard", False)),
            "updated_at": str(raw.get("updated_at") or ""),
        }

    def _save_locked(self) -> None:
        if not self.store_path:
            return
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            self.store_path.write_text(
                json.dumps(self._profile, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._profile)

    def update(self, patch: dict[str, Any] | None) -> tuple[bool, list[str], dict[str, Any]]:
        """
        校验并合并更新档案（空字符串合法：表示恢复默认名字/取消称呼）。
        返回 `(ok, errors, 最新档案)`；校验失败时不落盘、不改动内存状态。
        """
        patch = patch or {}
        errors: list[str] = []
        updates: dict[str, Any] = {}

        if "assistant_name" in patch and patch["assistant_name"] is not None:
            name, errs = validate_assistant_name(patch["assistant_name"])
            errors.extend(errs)
            updates["assistant_name"] = name
        if "driver_address" in patch and patch["driver_address"] is not None:
            addr, errs = validate_driver_address(patch["driver_address"])
            errors.extend(errs)
            updates["driver_address"] = addr
        if "driver_address_mode" in patch and patch["driver_address_mode"] is not None:
            mode = str(patch["driver_address_mode"]).strip()
            if mode not in VALID_DRIVER_ADDRESS_MODES:
                errors.append("称呼频率仅支持 rare(偶尔) 或 often(经常)")
            updates["driver_address_mode"] = mode
        if "assistant_self_ref" in patch and patch["assistant_self_ref"] is not None:
            self_ref = str(patch["assistant_self_ref"]).strip()
            if self_ref not in VALID_SELF_REF_MODES:
                errors.append("自称方式仅支持 auto / first_person / name / third_person")
            updates["assistant_self_ref"] = self_ref
        if "expression" in patch and (patch["expression"] == "auto" or patch["expression"] in STATES):
            updates["expression"] = patch["expression"]
            updates["mao_expression"] = patch["expression"] != "auto" and patch.get("mao_expression") is True
        if "voice_preset" in patch:
            updates["voice_preset"] = str(patch["voice_preset"])
        if "avatar_id" in patch and patch["avatar_id"] is not None:
            aid = str(patch["avatar_id"]).strip()
            if aid not in AVATAR_CATALOG:
                errors.append(f"未知形象 ID: {aid}")
            updates["avatar_id"] = aid
        if "personality" in patch and patch["personality"] is not None:
            pers = str(patch["personality"]).strip()
            if pers not in PERSONALITY_CATALOG:
                errors.append(f"未知性格 ID: {pers}")
            updates["personality"] = pers
        if "auto_moss_hazard" in patch and patch["auto_moss_hazard"] is not None:
            updates["auto_moss_hazard"] = bool(patch["auto_moss_hazard"])

        with self._lock:
            if errors:
                return False, errors, dict(self._profile)
            if updates:
                self._profile.update(updates)
                self._profile["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self._save_locked()
            return True, [], dict(self._profile)