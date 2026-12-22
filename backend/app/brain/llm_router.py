"""
通用多连接池与多场景大模型路由器 (Multi-Connection Pool & Task-Based Generic OpenAI-Compatible LLM Router)：
- 支持在设置中心添加、编辑、删除多个独立 AI 大模型连接（云端各厂商 API、局域网独显主机 Ollama/vLLM/LM Studio、本机/NAS Ollama 等）；
- 支持一键拉取各连接可用模型列表、单连接连通性测速、API Key 脱敏回显与留空保留；
- 支持为 5 大自驾场景独立分配任意连接与指定模型（同一连接亦可为不同场景选不同模型）：
  1. `chat` (高频实时对话 & 座舱工具调用)
  2. `vision` (低频按需车窗看图认雪山)
  3. `background` (异步慢脑记忆提炼 & 编年史润色)
  4. `scout` (后台视觉观察哨 Vision Scout)
  5. `offline` (L3 川藏无人区断网 & 首包超时熔断保底)
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from openai import AsyncOpenAI

from ..config import Settings
from ..llm_usage import complete_chat

PROVIDER_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "aliyun_bailian",
        "label": "阿里百炼 (通义千问)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "recommended_chat_model": "qwen-plus",
        "recommended_unified_model": "qwen-vl-max",
        "recommended_cheap_model": "qwen-turbo",
        "supports_vision_default": True,
        "hint": "全模态推荐 qwen-vl-plus / qwen-vl-max；纯文本省钱推荐 qwen-plus / qwen-turbo",
    },
    {
        "id": "volc_ark",
        "label": "火山方舟 (豆包)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "recommended_chat_model": "doubao-seed-1-6-250615",
        "recommended_unified_model": "doubao-seed-1-6-250615",
        "recommended_cheap_model": "doubao-seed-1-6-flash-250615",
        "supports_vision_default": True,
        "hint": "豆包 1.6 原生统一多模态，一个模型通吃聊天、工具调用与车窗识雪山",
    },
    {
        "id": "zhipu_glm",
        "label": "智谱 GLM (含免费Flash)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "recommended_chat_model": "glm-4-flash",
        "recommended_unified_model": "glm-4v-flash",
        "recommended_cheap_model": "glm-4-flash",
        "supports_vision_default": False,
        "hint": "glm-4-flash 与 glm-4v-flash 官方免费额度极高，非常适合后台提炼或低成本对话",
    },
    {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "recommended_chat_model": "Qwen/Qwen2.5-72B-Instruct",
        "recommended_unified_model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "recommended_cheap_model": "Qwen/Qwen2.5-7B-Instruct",
        "supports_vision_default": True,
        "hint": "聚合多种开源模型，7B/9B 小模型常年免费，72B-VL 按需看图成本极低",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com/v1",
        "recommended_chat_model": "deepseek-chat",
        "recommended_unified_model": "deepseek-chat",
        "recommended_cheap_model": "deepseek-chat",
        "supports_vision_default": False,
        "hint": "纯文本接梗与工具调用性价比高；因官方不支持传图，看图建议搭配其他视觉连接或本地 Qwen3.5",
    },
    {
        "id": "gemini_openai",
        "label": "Google Gemini (OpenAI兼容)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "recommended_chat_model": "gemini-2.5-flash",
        "recommended_unified_model": "gemini-2.5-flash",
        "recommended_cheap_model": "gemini-2.5-flash-lite",
        "supports_vision_default": True,
        "hint": "原生全模态极速响应，有海外网关时可一把 Key 通吃全任务",
    },
    {
        "id": "ollama_lan",
        "label": "本地 / 局域网 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "recommended_chat_model": "qwen3.5:4b",
        "recommended_unified_model": "qwen3.5:9b",
        "recommended_cheap_model": "qwen3.5:2b",
        "supports_vision_default": True,
        "hint": "连接本机、NAS 或局域网独显主机的 Ollama (免 Key，零云端费用)",
    },
    {
        "id": "custom_openai",
        "label": "自定义 OpenAI 兼容网关",
        "base_url": "https://api.openai.com/v1",
        "recommended_chat_model": "gpt-4o-mini",
        "recommended_unified_model": "gpt-4o",
        "recommended_cheap_model": "gpt-4o-mini",
        "supports_vision_default": True,
        "hint": "支持 OpenRouter、OneAPI、NewAPI、vLLM、LM Studio 等任意标准 /v1 接口",
    },
]


def _mask_secret(secret: str) -> str:
    s = (secret or "").strip()
    if not s or s == "ollama" or s.startswith(("sk-your-", "your-")):
        return ""
    if len(s) <= 8:
        return "****" + s[-2:]
    return f"{s[:4]}****{s[-4:]}"


def _is_valid_key(secret: str, base_url: str = "") -> bool:
    if _is_local_url(base_url):
        return True
    s = (secret or "").strip()
    return bool(s and not s.startswith(("sk-your-", "your-")))


def _is_local_url(url: str) -> bool:
    u = (url or "").lower()
    return (
        ("127.0.0.1" in u)
        or ("localhost" in u)
        or ("host.docker.internal" in u)
        or (":11434" in u)
        or ("192.168." in u)
        or ("10." in u)
        or ("172." in u)
    )


def _same_origin_host(u1: str, u2: str) -> bool:
    try:
        h1 = urlparse(u1).netloc.lower()
        h2 = urlparse(u2).netloc.lower()
        return bool(h1 and h1 == h2)
    except Exception:
        return False


DOMESTIC_DIRECT_DOMAINS = (
    "aliyuncs.com",
    "volces.com",
    "volcengine.com",
    "deepseek.com",
    "siliconflow.cn",
    "bigmodel.cn",
    "baidubce.com",
    "moonshot.cn",
    "minimaxi.com",
)


def _needs_system_proxy(base_url: str) -> bool:
    """国内主流云厂商直连免绕行代理；海外网关及自定义网关自动走系统代理加速。"""
    u = (base_url or "").lower()
    if _is_local_url(u):
        return False
    return not any(d in u for d in DOMESTIC_DIRECT_DOMAINS)


def _should_disable_reasoning(model_name: str) -> bool:
    m = (model_name or "").lower()
    if "deepseek" in m or m in ("gpt-4o", "gpt-4o-mini"):
        return False
    return any(k in m for k in ("qwen3", "flash", "v4", "seed-1-6", "gemini-2.5", "reasoner"))


def _guess_provider_label(base_url: str) -> str:
    u = (base_url or "").lower()
    if "dashscope.aliyuncs.com" in u:
        return "阿里百炼"
    if "volces.com" in u:
        return "火山豆包"
    if "deepseek.com" in u:
        return "DeepSeek"
    if "siliconflow.cn" in u:
        return "硅基流动"
    if "bigmodel.cn" in u:
        return "智谱GLM"
    if "googleapis.com" in u:
        return "Gemini"
    if "openrouter.ai" in u:
        return "OpenRouter"
    if _is_local_url(u):
        return "本地引擎"
    return "云端兼容接口"


@dataclass
class ResolvedLLMEndpoint:
    task: str
    base_url: str
    api_key: str
    model: str
    provider_label: str
    is_local: bool
    supports_vision: bool
    enable_tools: bool
    timeout_sec: float


class LLMRouterManager:
    """持久化与运行时热更新的多连接池 + 5 场景大模型路由配置中心。"""

    def __init__(self, cfg: Settings, store_path: Path | None = None) -> None:
        self.cfg = cfg
        self.store_path = store_path or (cfg.trips_dir / "llm_routing.json")
        self._lock = threading.Lock()
        self._state: dict[str, Any] = self._build_initial_from_env()
        self._load_persisted()
        with self._lock:
            self._ensure_connections_seeded_locked()

    def _build_initial_from_env(self) -> dict[str, Any]:
        raw_chat_key = self.cfg.llm_chat_api_key or self.cfg.deepseek_api_key
        env_chat_key = raw_chat_key.strip() if _is_valid_key(raw_chat_key) else ""

        raw_vis_key = self.cfg.llm_vision_api_key or self.cfg.vlm_api_key
        env_vis_key = raw_vis_key.strip() if _is_valid_key(raw_vis_key) else ""

        raw_bg_key = self.cfg.llm_bg_api_key
        env_bg_key = raw_bg_key.strip() if _is_valid_key(raw_bg_key) else ""

        use_legacy_chat = (not self.cfg.llm_chat_api_key) and bool(
            self.cfg.deepseek_api_key and _is_valid_key(self.cfg.deepseek_api_key)
        )
        chat_url = (
            (self.cfg.deepseek_base_url if use_legacy_chat else self.cfg.llm_chat_base_url).strip()
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        chat_model = (
            (self.cfg.deepseek_model if use_legacy_chat else self.cfg.llm_chat_model).strip()
            or "qwen-vl-plus"
        )
        is_legacy_pure_text_ds = ("api.deepseek.com" in chat_url.lower()) and (
            chat_model.lower() in ("deepseek-chat", "deepseek-reasoner")
        )
        supports_vis = False if is_legacy_pure_text_ds else bool(self.cfg.llm_chat_supports_vision)

        vis_mode = self.cfg.llm_vision_mode.strip() or ("custom" if env_vis_key else "inherit_chat")
        vis_url = (
            self.cfg.llm_vision_base_url.strip()
            or self.cfg.vlm_base_url.strip()
            or "https://ark.cn-beijing.volces.com/api/v3"
        )
        vis_model = (
            self.cfg.llm_vision_model.strip()
            or self.cfg.vlm_model.strip()
            or "doubao-seed-1-6-250615"
        )

        bg_mode = self.cfg.llm_bg_mode.strip() or ("custom" if env_bg_key else "local_only")
        bg_url = self.cfg.llm_bg_base_url.strip() or "https://open.bigmodel.cn/api/paas/v4"
        bg_model = self.cfg.llm_bg_model.strip() or "glm-4-flash"
        local_url = self.cfg.ollama_base_url.strip() or "http://127.0.0.1:11434/v1"
        local_model = (self.cfg.ollama_model or self.cfg.ollama_text_model or "qwen3.5:9b").strip()

        return {
            "connections": [],
            "chat": {
                "mode": self.cfg.llm_chat_mode.strip() or "cloud",
                "connection_id": "",
                "provider_label": _guess_provider_label(chat_url),
                "base_url": chat_url,
                "api_key": env_chat_key,
                "model": chat_model,
                "supports_vision": supports_vis,
                "enable_tools": True,
            },
            "vision": {
                "mode": vis_mode,
                "connection_id": "",
                "provider_label": _guess_provider_label(vis_url),
                "base_url": vis_url,
                "api_key": env_vis_key,
                "model": vis_model,
            },
            "background": {
                "mode": bg_mode,
                "connection_id": "",
                "provider_label": _guess_provider_label(bg_url),
                "base_url": bg_url,
                "api_key": env_bg_key,
                "model": bg_model,
            },
            "scout": {
                "mode": "local_only",
                "connection_id": "",
                "provider_label": "本地离线引擎",
                "base_url": local_url,
                "api_key": "",
                "model": local_model,
            },
            "offline": {
                "connection_id": "",
                "base_url": local_url,
                "api_key": "ollama",
                "model": local_model,
                "first_token_timeout_sec": float(self.cfg.llm_first_token_timeout_sec or 6.0),
            },
        }

    def _find_conn_locked(self, conn_id: str, conns: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        if not conn_id:
            return None
        pool = conns if conns is not None else self._state.get("connections", [])
        for c in pool:
            if isinstance(c, dict) and str(c.get("id") or "") == conn_id:
                return c
        return None

    def _ensure_connections_seeded_locked(self) -> None:
        """从现有环境变量或旧版 5 槽位配置自动迁移生成初始连接池，确保无缝平滑升级。"""
        conns: list[dict[str, Any]] = [
            c for c in (self._state.get("connections") or []) if isinstance(c, dict) and c.get("id")
        ]
        of = self._state["offline"]
        ch = self._state["chat"]

        # 1. 确保至少存在一个本地离线 Ollama 连接
        has_local = any(_is_local_url(str(c.get("base_url") or "")) for c in conns)
        local_conn_id = ""
        if not has_local:
            local_url = str(of.get("base_url") or self.cfg.ollama_base_url or "http://127.0.0.1:11434/v1").strip()
            local_m = str(of.get("model") or self.cfg.ollama_model or "qwen3.5:9b").strip()
            local_conn_id = "conn_local_ollama"
            conns.append(
                {
                    "id": local_conn_id,
                    "name": "本地 Ollama 引擎",
                    "provider_label": "本地引擎",
                    "base_url": local_url,
                    "api_key": "",
                    "default_model": local_m,
                    "models": [local_m] if local_m else [],
                    "supports_vision": True,
                    "enable_tools": True,
                }
            )
        else:
            for c in conns:
                if _is_local_url(str(c.get("base_url") or "")):
                    local_conn_id = str(c["id"])
                    break

        if not of.get("connection_id") and local_conn_id:
            of["connection_id"] = local_conn_id

        # 2. 若 chat / vision / background / scout 已配有效独立接口但尚未出现在连接池中，自动收录进连接池
        slot_titles = {
            "chat": "主力对话连接",
            "vision": "独立视觉连接",
            "background": "后台轻量连接",
            "scout": "观察哨视觉连接",
        }
        for s_name, default_title in slot_titles.items():
            s_cfg = self._state[s_name]
            s_mode = str(s_cfg.get("mode") or "")
            if s_name == "chat" and s_mode == "local_only":
                continue
            if s_name != "chat" and s_mode != "custom":
                continue
            s_url = str(s_cfg.get("base_url") or "").strip()
            s_key = str(s_cfg.get("api_key") or "").strip()
            if not s_key and s_name != "chat" and _same_origin_host(s_url, str(ch.get("base_url") or "")):
                s_key = str(ch.get("api_key") or "").strip()
            s_model = str(s_cfg.get("model") or "").strip()
            if not s_url:
                continue
            # 仅为已填妥 Key 的连接或 chat 默认连接建立卡片
            if s_name != "chat" and not _is_valid_key(s_key, s_url):
                continue

            matched_id = ""
            for c in conns:
                if str(c.get("base_url") or "").rstrip("/") == s_url.rstrip("/") and (
                    str(c.get("api_key") or "") == s_key or not s_key
                ):
                    matched_id = str(c["id"])
                    if s_model and s_model not in (c.get("models") or []):
                        c.setdefault("models", []).append(s_model)
                    break

            if not matched_id:
                lbl = str(s_cfg.get("provider_label") or _guess_provider_label(s_url))
                matched_id = f"conn_{s_name}_default"
                conns.append(
                    {
                        "id": matched_id,
                        "name": f"{lbl} · {default_title}" if lbl not in default_title else default_title,
                        "provider_label": lbl,
                        "base_url": s_url,
                        "api_key": s_key,
                        "default_model": s_model,
                        "models": [s_model] if s_model else [],
                        "supports_vision": bool(s_cfg.get("supports_vision", True)),
                        "enable_tools": bool(s_cfg.get("enable_tools", True)),
                    }
                )
            if not s_cfg.get("connection_id"):
                s_cfg["connection_id"] = matched_id

        self._state["connections"] = conns

    def _hydrate_slot_locked(
        self,
        slot_name: str,
        slot_dict: dict[str, Any],
        conns: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """当槽位绑定了 connection_id 时，自动将连接池中的最新 URL、API Key 与多模态属性同步至槽位视图。"""
        out = dict(slot_dict)
        cid = str(out.get("connection_id") or "").strip()
        if not cid:
            return out
        conn = self._find_conn_locked(cid, conns)
        if not conn:
            return out
        c_url = str(conn.get("base_url") or "").strip()
        if c_url:
            out["base_url"] = c_url
        c_lbl = str(conn.get("name") or conn.get("provider_label") or _guess_provider_label(c_url)).strip()
        if c_lbl:
            out["provider_label"] = c_lbl
        c_key = str(conn.get("api_key") or "").strip()
        if c_key:
            out["api_key"] = c_key
        elif _is_local_url(c_url):
            out["api_key"] = "ollama"
        if not str(out.get("model") or "").strip():
            out["model"] = str(conn.get("default_model") or "").strip()
        if slot_name == "chat":
            if "supports_vision" not in slot_dict or slot_dict.get("inherit_conn_caps", True):
                out["supports_vision"] = bool(conn.get("supports_vision", out.get("supports_vision", True)))
        return out

    def _load_persisted(self) -> None:
        if not self.store_path.exists():
            return
        try:
            saved = json.loads(self.store_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
            if isinstance(saved.get("connections"), list):
                self._state["connections"] = [
                    dict(c) for c in saved["connections"] if isinstance(c, dict) and c.get("id")
                ]
            env_seed = self._build_initial_from_env()
            for slot in ("chat", "vision", "background", "scout", "offline"):
                s_patch = saved.get(slot)
                if isinstance(s_patch, dict):
                    if (
                        slot in ("chat", "vision", "background")
                        and not s_patch.get("api_key")
                        and not s_patch.get("connection_id")
                        and env_seed[slot].get("api_key")
                    ):
                        continue
                    self._state[slot].update(s_patch)
        except Exception:
            pass

    def _save_persisted(self) -> None:
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            self.store_path.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @property
    def first_token_timeout_sec(self) -> float:
        with self._lock:
            val = float(self._state["offline"].get("first_token_timeout_sec", 2.2))
        return max(0.8, min(15.0, val))

    @property
    def offline_base_url(self) -> str:
        with self._lock:
            of = self._hydrate_slot_locked("offline", self._state["offline"])
            return str(of.get("base_url") or self.cfg.ollama_base_url).strip()

    @property
    def offline_preferred_model(self) -> str:
        with self._lock:
            of = self._hydrate_slot_locked("offline", self._state["offline"])
            return str(of.get("model") or self.cfg.ollama_text_model).strip()

    def has_any_cloud_task_configured(self) -> bool:
        """判断是否至少有一个任务启用了需要外网连通的云端接口（局域网/本机连接不计为外网云端）。"""
        with self._lock:
            ch = self._hydrate_slot_locked("chat", self._state["chat"])
            vi = self._hydrate_slot_locked("vision", self._state["vision"])
            bg = self._hydrate_slot_locked("background", self._state["background"])
            sc = self._hydrate_slot_locked("scout", self._state["scout"])

            def _is_remote_cloud(url: str, key: str) -> bool:
                return bool(url and not _is_local_url(url) and _is_valid_key(key, url))

            chat_cloud = ch.get("mode") == "cloud" and _is_remote_cloud(ch.get("base_url", ""), ch.get("api_key", ""))
            vis_key = vi.get("api_key", "") or (
                ch.get("api_key", "") if _same_origin_host(vi.get("base_url", ""), ch.get("base_url", "")) else ""
            )
            vis_cloud = vi.get("mode") == "custom" and _is_remote_cloud(vi.get("base_url", ""), vis_key)
            bg_key = bg.get("api_key", "") or (
                ch.get("api_key", "") if _same_origin_host(bg.get("base_url", ""), ch.get("base_url", "")) else ""
            )
            bg_cloud = bg.get("mode") == "custom" and _is_remote_cloud(bg.get("base_url", ""), bg_key)
            sc_key = sc.get("api_key", "") or (
                ch.get("api_key", "") if _same_origin_host(sc.get("base_url", ""), ch.get("base_url", "")) else ""
            )
            sc_cloud = sc.get("mode") == "custom" and _is_remote_cloud(sc.get("base_url", ""), sc_key)
        return bool(chat_cloud or vis_cloud or bg_cloud or sc_cloud)

    def get_diagnostics_summary(self, ollama_ready: bool, resolved_local_model: str) -> dict[str, Any]:
        with self._lock:
            ch = self._hydrate_slot_locked("chat", self._state["chat"])
            vi = self._hydrate_slot_locked("vision", self._state["vision"])
            bg = self._hydrate_slot_locked("background", self._state["background"])

        local_m = resolved_local_model or self.offline_preferred_model
        chat_key_ok = _is_valid_key(ch.get("api_key", ""), ch.get("base_url", ""))

        if ch.get("mode") == "local_only":
            chat_info = {
                "status": "ready" if ollama_ready else "missing",
                "badge": f"纯本地零费用 ({local_m})" if ollama_ready else "本地引擎未启动",
                "detail": "已配置日常对话直接走本地离线大模型，零云端 Token 消耗",
                "fix_hint": "" if ollama_ready else "请启动本地 Ollama 或在模型路由设置中切换为云端连接",
                "short_gap": "" if ollama_ready else "本地大模型未启动",
            }
        elif chat_key_ok and ch.get("model"):
            lbl = ch.get("provider_label") or _guess_provider_label(ch.get("base_url", ""))
            vis_tag = " · 原生全模态" if ch.get("supports_vision") else " · 纯文本高性价比"
            chat_info = {
                "status": "ready",
                "badge": f"{lbl} ({str(ch['model'])[:18]})",
                "detail": f"当前绑定「{lbl}」{ch['model']}{vis_tag}，断网/超时自动切离线底座 {local_m}",
                "fix_hint": "",
                "short_gap": "",
            }
        else:
            chat_info = {
                "status": "degraded",
                "badge": f"未配云端Key (走本地 {local_m})" if ollama_ready else "待配置接口参数",
                "detail": "尚未绑定有效云端 API 连接，当前自动由本地模型全权应答",
                "fix_hint": "点击设置中心『大模型与连接』添加或选择 AI 连接，或设为纯本地模式",
                "short_gap": "云端对话模型Key未配(若仅用本地可在设置切为纯本地)",
            }

        v_mode = vi.get("mode", "inherit_chat")
        if v_mode == "local_only":
            vision_info = {
                "status": "ready" if ollama_ready else "degraded",
                "badge": f"本地免费看图 ({local_m})",
                "detail": "车窗拍照固定由本地多模态模型识别，零云端视觉流量与费用",
                "fix_hint": "",
                "short_gap": "",
            }
        elif v_mode == "inherit_chat":
            if ch.get("mode") == "cloud" and chat_key_ok and ch.get("supports_vision"):
                vision_info = {
                    "status": "ready",
                    "badge": f"复用主模型 ({str(ch['model'])[:16]})",
                    "detail": "与日常对话共用同一个多模态连接与模型",
                    "fix_hint": "",
                    "short_gap": "",
                }
            elif ch.get("mode") == "local_only" and ollama_ready:
                vision_info = {
                    "status": "ready",
                    "badge": f"复用本地多模态 ({local_m})",
                    "detail": "跟随主模型使用本地多模态引擎识别车窗风景",
                    "fix_hint": "",
                    "short_gap": "",
                }
            else:
                reason = "当前主模型设为纯文本不支持看图" if chat_key_ok else "主模型未配云端 Key"
                vision_info = {
                    "status": "ready" if ollama_ready else "degraded",
                    "badge": f"自动回退本地视觉 ({local_m})" if ollama_ready else "待配多模态模型",
                    "detail": f"{reason}，车窗拍照已自动交由本地 {local_m} 免费多模态识别",
                    "fix_hint": "" if ollama_ready else "在『大模型与连接』中为视觉场景指定多模态连接",
                    "short_gap": "" if ollama_ready else "视觉看图模型未就绪",
                }
        else:
            eff_v_key = vi.get("api_key", "") or (
                ch.get("api_key", "") if _same_origin_host(vi.get("base_url", ""), ch.get("base_url", "")) else ""
            )
            if _is_valid_key(eff_v_key, vi.get("base_url", "")) and vi.get("model"):
                lbl = vi.get("provider_label") or _guess_provider_label(vi.get("base_url", ""))
                vision_info = {
                    "status": "ready",
                    "badge": f"{lbl} ({str(vi['model'])[:16]})",
                    "detail": f"拍照看窗外时调用「{lbl}」{vi['model']}，平时纯聊天不花视觉费用",
                    "fix_hint": "",
                    "short_gap": "",
                }
            else:
                vision_info = {
                    "status": "degraded",
                    "badge": "独立视觉Key未填 (走本地)",
                    "detail": f"视觉场景绑定的连接尚未填妥 API Key，拍照暂时回退本地 {local_m}",
                    "fix_hint": "在『大模型与连接』补齐对应连接 Key，或改为『复用对话主模型』",
                    "short_gap": "独立视觉模型Key未填",
                }

        return {"chat": chat_info, "vision": vision_info, "background_mode": bg.get("mode", "local_only")}

    @staticmethod
    def _sanitize_connection(conn: dict[str, Any]) -> dict[str, Any]:
        raw_k = str(conn.get("api_key") or "")
        url = str(conn.get("base_url") or "")
        out = {k: v for k, v in conn.items() if k != "api_key"}
        out["is_local"] = _is_local_url(url)
        out["has_api_key"] = _is_valid_key(raw_k, url)
        out["api_key_masked"] = _mask_secret(raw_k)
        out["models"] = list(dict.fromkeys([str(m).strip() for m in (conn.get("models") or []) if str(m).strip()]))
        if out.get("default_model") and out["default_model"] not in out["models"]:
            out["models"].insert(0, str(out["default_model"]))
        return out

    def to_public_dict(self, installed_local_models: list[str] | None = None) -> dict[str, Any]:
        """输出前端设置界面所需的完整脱敏多连接池、5 场景绑定与厂商快捷模板。"""
        local_list = [str(m).strip() for m in (installed_local_models or []) if str(m).strip()]
        with self._lock:
            self._ensure_connections_seeded_locked()
            conns_raw = [dict(c) for c in self._state.get("connections", [])]
            ch = self._hydrate_slot_locked("chat", self._state["chat"], conns_raw)
            vi = self._hydrate_slot_locked("vision", self._state["vision"], conns_raw)
            bg = self._hydrate_slot_locked("background", self._state["background"], conns_raw)
            sc = self._hydrate_slot_locked("scout", self._state["scout"], conns_raw)
            of = self._hydrate_slot_locked("offline", self._state["offline"], conns_raw)

        # 将本机已安装的 Ollama 模型自动合并进本机 Ollama 连接的候选列表
        sanitized_conns: list[dict[str, Any]] = []
        for c in conns_raw:
            sc_item = self._sanitize_connection(c)
            if sc_item["is_local"] and local_list:
                merged_m = list(dict.fromkeys(sc_item["models"] + local_list))
                sc_item["models"] = merged_m
            sanitized_conns.append(sc_item)

        def _sanitize_slot(slot_dict: dict[str, Any]) -> dict[str, Any]:
            raw_k = str(slot_dict.get("api_key") or "")
            out = {k: v for k, v in slot_dict.items() if k != "api_key"}
            out["has_api_key"] = _is_valid_key(raw_k, str(slot_dict.get("base_url") or ""))
            out["api_key_masked"] = _mask_secret(raw_k)
            return out

        return {
            "templates": PROVIDER_TEMPLATES,
            "installed_local_models": local_list,
            "connections": sanitized_conns,
            "slots": {
                "chat": _sanitize_slot(ch),
                "vision": _sanitize_slot(vi),
                "background": _sanitize_slot(bg),
                "scout": _sanitize_slot(sc),
                "offline": _sanitize_slot(of),
            },
        }

    def _merge_connection_dict_locked(self, existing: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
        cid = str(patch.get("id") or (existing or {}).get("id") or f"conn_{uuid.uuid4().hex[:8]}").strip()
        base = dict(existing) if existing else {
            "id": cid,
            "name": "新 AI 连接",
            "provider_label": "",
            "base_url": "",
            "api_key": "",
            "default_model": "",
            "models": [],
            "supports_vision": True,
            "enable_tools": True,
        }
        base["id"] = cid
        old_url = str(base.get("base_url") or "")

        for field in ("name", "provider_label", "base_url", "default_model"):
            if field in patch and patch[field] is not None:
                base[field] = str(patch[field]).strip()

        new_url = str(base.get("base_url") or "")
        host_changed = bool(old_url and new_url and not _same_origin_host(old_url, new_url))

        if not base.get("provider_label") or ("base_url" in patch and not patch.get("provider_label")):
            base["provider_label"] = _guess_provider_label(new_url)
        if not base.get("name"):
            base["name"] = base["provider_label"] or "自定义连接"

        if "supports_vision" in patch and patch["supports_vision"] is not None:
            base["supports_vision"] = bool(patch["supports_vision"])
        if "enable_tools" in patch and patch["enable_tools"] is not None:
            base["enable_tools"] = bool(patch["enable_tools"])

        if isinstance(patch.get("models"), list):
            clean_models = list(dict.fromkeys([str(m).strip() for m in patch["models"] if str(m).strip()]))
            base["models"] = clean_models
        elif isinstance(patch.get("models_csv"), str):
            parts = [p.strip() for p in patch["models_csv"].replace("，", ",").split(",") if p.strip()]
            base["models"] = list(dict.fromkeys(parts))

        if base.get("default_model") and base["default_model"] not in (base.get("models") or []):
            base.setdefault("models", []).insert(0, base["default_model"])
        elif not base.get("default_model") and base.get("models"):
            base["default_model"] = base["models"][0]

        if patch.get("clear_api_key") is True:
            base["api_key"] = ""
        elif "api_key" in patch:
            new_k = str(patch.get("api_key") or "").strip()
            if new_k and "****" not in new_k:
                base["api_key"] = new_k
            elif host_changed:
                base["api_key"] = ""
        elif host_changed:
            base["api_key"] = ""

        return base

    def upsert_connection(self, conn_payload: dict[str, Any]) -> dict[str, Any]:
        """新增或更新单个 AI 连接并立即热持久化。"""
        with self._lock:
            self._ensure_connections_seeded_locked()
            conns: list[dict[str, Any]] = list(self._state.get("connections", []))
            cid = str(conn_payload.get("id") or "").strip()
            existing_idx = next((i for i, c in enumerate(conns) if str(c.get("id")) == cid), -1) if cid else -1
            existing = conns[existing_idx] if existing_idx >= 0 else None
            merged = self._merge_connection_dict_locked(existing, conn_payload)
            if existing_idx >= 0:
                conns[existing_idx] = merged
            else:
                conns.append(merged)
            self._state["connections"] = conns
            self._sync_bound_slots_from_connections_locked()
            self._save_persisted()
            return self._sanitize_connection(merged)

    def delete_connection(self, conn_id: str) -> bool:
        """删除指定 AI 连接，并将原先绑定该连接的场景平滑回退至安全模式。"""
        cid = (conn_id or "").strip()
        if not cid:
            return False
        with self._lock:
            conns: list[dict[str, Any]] = list(self._state.get("connections", []))
            before = len(conns)
            conns = [c for c in conns if str(c.get("id")) != cid]
            if len(conns) == before:
                return False
            self._state["connections"] = conns
            self._ensure_connections_seeded_locked()
            fallback_local_id = next(
                (str(c["id"]) for c in self._state["connections"] if _is_local_url(str(c.get("base_url") or ""))),
                str(self._state["connections"][0]["id"]) if self._state["connections"] else "",
            )
            for s_name in ("chat", "vision", "background", "scout", "offline"):
                s_cfg = self._state[s_name]
                if str(s_cfg.get("connection_id") or "") == cid:
                    if s_name == "offline":
                        s_cfg["connection_id"] = fallback_local_id
                    elif s_name == "chat":
                        s_cfg["connection_id"] = fallback_local_id
                        s_cfg["mode"] = "local_only"
                    elif s_name == "vision":
                        s_cfg["connection_id"] = ""
                        s_cfg["mode"] = "inherit_chat"
                    else:
                        s_cfg["connection_id"] = ""
                        s_cfg["mode"] = "local_only"
            self._sync_bound_slots_from_connections_locked()
            self._save_persisted()
            return True

    def _sync_bound_slots_from_connections_locked(self) -> None:
        conns = self._state.get("connections", [])
        for slot_name in ("chat", "vision", "background", "scout", "offline"):
            s_cfg = self._state[slot_name]
            cid = str(s_cfg.get("connection_id") or "").strip()
            if not cid:
                continue
            conn = self._find_conn_locked(cid, conns)
            if not conn:
                continue
            s_cfg["base_url"] = str(conn.get("base_url") or s_cfg.get("base_url") or "").strip()
            if slot_name != "offline":
                s_cfg["provider_label"] = str(
                    conn.get("name") or conn.get("provider_label") or _guess_provider_label(s_cfg["base_url"])
                ).strip()
            c_key = str(conn.get("api_key") or "").strip()
            if c_key:
                s_cfg["api_key"] = c_key
            elif _is_local_url(s_cfg["base_url"]):
                s_cfg["api_key"] = "ollama" if slot_name == "offline" else ""
            if not str(s_cfg.get("model") or "").strip():
                s_cfg["model"] = str(conn.get("default_model") or "").strip()
            if slot_name == "chat" and "supports_vision" in conn:
                s_cfg["supports_vision"] = bool(conn["supports_vision"])

    def update_from_payload(self, payload: dict[str, Any]) -> None:
        """热更新连接池与 5 场景路由配置并持久化至磁盘（100% 兼容新版 connections+slots 与旧版仅 slots 结构）。"""
        if not isinstance(payload, dict):
            return
        conns_in = payload.get("connections") if isinstance(payload.get("connections"), list) else None
        slots_in = payload.get("slots") if isinstance(payload.get("slots"), dict) else payload

        with self._lock:
            self._ensure_connections_seeded_locked()
            if conns_in is not None:
                old_map = {str(c.get("id")): c for c in self._state.get("connections", []) if isinstance(c, dict) and c.get("id")}
                new_conns: list[dict[str, Any]] = []
                for item in conns_in:
                    if not isinstance(item, dict):
                        continue
                    cid = str(item.get("id") or "").strip()
                    merged_c = self._merge_connection_dict_locked(old_map.get(cid) if cid else None, item)
                    new_conns.append(merged_c)
                if new_conns:
                    self._state["connections"] = new_conns

            if isinstance(slots_in, dict):
                for slot_name in ("chat", "vision", "background", "scout", "offline"):
                    patch = slots_in.get(slot_name)
                    if not isinstance(patch, dict):
                        continue
                    target = self._state[slot_name]
                    old_url = str(target.get("base_url") or "")

                    if "connection_id" in patch and patch["connection_id"] is not None:
                        target["connection_id"] = str(patch["connection_id"]).strip()

                    # 若外部直接修改了 base_url/api_key 且未显式传 connection_id（例如旧版单元测试或手工直填），自动解绑旧 connection_id
                    if "connection_id" not in patch and ("base_url" in patch or "api_key" in patch):
                        target["connection_id"] = ""

                    for field in ("mode", "base_url", "model", "provider_label"):
                        if field in patch and patch[field] is not None:
                            target[field] = str(patch[field]).strip()

                    new_url = str(target.get("base_url") or "")
                    host_changed = bool(old_url and new_url and not _same_origin_host(old_url, new_url))

                    if "base_url" in patch and not patch.get("provider_label") and not target.get("connection_id"):
                        target["provider_label"] = _guess_provider_label(new_url)

                    if slot_name == "chat":
                        if "supports_vision" in patch:
                            target["supports_vision"] = bool(patch["supports_vision"])
                        if "enable_tools" in patch:
                            target["enable_tools"] = bool(patch["enable_tools"])

                    if slot_name == "offline" and "first_token_timeout_sec" in patch:
                        try:
                            t_val = float(patch["first_token_timeout_sec"])
                            target["first_token_timeout_sec"] = round(max(0.8, min(15.0, t_val)), 2)
                        except Exception:
                            pass

                    if not target.get("connection_id"):
                        if patch.get("clear_api_key") is True:
                            target["api_key"] = ""
                        elif "api_key" in patch:
                            new_k = str(patch.get("api_key") or "").strip()
                            if new_k and "****" not in new_k:
                                target["api_key"] = new_k
                            elif host_changed:
                                target["api_key"] = ""
                        elif host_changed:
                            target["api_key"] = ""

            self._sync_bound_slots_from_connections_locked()
            self._save_persisted()

    def resolve_local_endpoint(self, task: str, resolved_local_model: str = "") -> ResolvedLLMEndpoint:
        with self._lock:
            of = self._hydrate_slot_locked("offline", self._state["offline"])
        base_url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
        model = (str(of.get("model") or "").strip() or resolved_local_model or self.cfg.ollama_text_model).strip()
        if resolved_local_model and model == self.cfg.ollama_model and resolved_local_model != model and not of.get("connection_id"):
            model = resolved_local_model
        api_key = str(of.get("api_key") or "ollama").strip() or "ollama"
        return ResolvedLLMEndpoint(
            task=task,
            base_url=base_url,
            api_key=api_key,
            model=model,
            provider_label=str(of.get("provider_label") or "本地离线引擎"),
            is_local=True,
            supports_vision=True,
            enable_tools=True,
            timeout_sec=18.0,
        )

    def resolve_cloud_endpoint(self, task: str, network_tier: str = "L1") -> ResolvedLLMEndpoint | None:
        if network_tier == "L3":
            return None

        with self._lock:
            ch = self._hydrate_slot_locked("chat", self._state["chat"])
            vi = self._hydrate_slot_locked("vision", self._state["vision"])
            bg = self._hydrate_slot_locked("background", self._state["background"])
            timeout_sec = float(self._state["offline"].get("first_token_timeout_sec", 2.2))

        timeout_sec = max(0.8, min(15.0, timeout_sec))

        if task == "chat":
            if ch.get("mode") == "local_only":
                return None
            url = str(ch.get("base_url") or "").strip()
            key = str(ch.get("api_key") or "").strip()
            model = str(ch.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            is_loc = _is_local_url(url)
            return ResolvedLLMEndpoint(
                task="chat",
                base_url=url,
                api_key=key or ("ollama" if is_loc else ""),
                model=model,
                provider_label=str(ch.get("provider_label") or _guess_provider_label(url)),
                is_local=is_loc,
                supports_vision=bool(ch.get("supports_vision", True)),
                enable_tools=bool(ch.get("enable_tools", True)) and (network_tier == "L1" or is_loc),
                timeout_sec=16.0 if is_loc else timeout_sec,
            )

        if task == "vision":
            v_mode = vi.get("mode", "inherit_chat")
            if v_mode == "local_only":
                return None
            if v_mode == "inherit_chat":
                if ch.get("mode") != "cloud" or not ch.get("supports_vision", True):
                    return None
                url = str(ch.get("base_url") or "").strip()
                if network_tier != "L1" and not _is_local_url(url):
                    return None
                key = str(ch.get("api_key") or "").strip()
                model = str(ch.get("model") or "").strip()
                if not (url and model and _is_valid_key(key, url)):
                    return None
                is_loc = _is_local_url(url)
                return ResolvedLLMEndpoint(
                    task="vision",
                    base_url=url,
                    api_key=key or ("ollama" if is_loc else ""),
                    model=model,
                    provider_label=str(ch.get("provider_label") or _guess_provider_label(url)),
                    is_local=is_loc,
                    supports_vision=True,
                    enable_tools=False,
                    timeout_sec=16.0 if is_loc else max(timeout_sec, 4.2),
                )
            url = str(vi.get("base_url") or "").strip()
            if network_tier != "L1" and not _is_local_url(url):
                return None
            key = str(vi.get("api_key") or "").strip()
            if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(vi.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            is_loc = _is_local_url(url)
            return ResolvedLLMEndpoint(
                task="vision",
                base_url=url,
                api_key=key or ("ollama" if is_loc else ""),
                model=model,
                provider_label=str(vi.get("provider_label") or _guess_provider_label(url)),
                is_local=is_loc,
                supports_vision=True,
                enable_tools=False,
                timeout_sec=16.0 if is_loc else max(timeout_sec, 4.2),
            )

        if task == "background":
            b_mode = bg.get("mode", "local_only")
            if b_mode == "local_only":
                return None
            if b_mode == "inherit_chat":
                return self.resolve_cloud_endpoint("chat", network_tier=network_tier)
            url = str(bg.get("base_url") or "").strip()
            if network_tier != "L1" and not _is_local_url(url):
                return None
            key = str(bg.get("api_key") or "").strip()
            if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(bg.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            is_loc = _is_local_url(url)
            return ResolvedLLMEndpoint(
                task="background",
                base_url=url,
                api_key=key or ("ollama" if is_loc else ""),
                model=model,
                provider_label=str(bg.get("provider_label") or _guess_provider_label(url)),
                is_local=is_loc,
                supports_vision=False,
                enable_tools=False,
                timeout_sec=16.0 if is_loc else 6.0,
            )

        return None

    def resolve_scout_endpoint(self, network_tier: str = "L1", resolved_local_model: str = "") -> ResolvedLLMEndpoint:
        with self._lock:
            sc = self._hydrate_slot_locked("scout", self._state["scout"])
            ch = self._hydrate_slot_locked("chat", self._state["chat"])
            of = self._hydrate_slot_locked("offline", self._state["offline"])

        sc_mode = str(sc.get("mode") or "local_only").strip()
        if network_tier == "L1" and sc_mode == "inherit_chat":
            cloud_vis = self.resolve_cloud_endpoint("vision", network_tier="L1")
            if cloud_vis is not None:
                return ResolvedLLMEndpoint(
                    task="scout",
                    base_url=cloud_vis.base_url,
                    api_key=cloud_vis.api_key,
                    model=cloud_vis.model,
                    provider_label=cloud_vis.provider_label,
                    is_local=cloud_vis.is_local,
                    supports_vision=True,
                    enable_tools=False,
                    timeout_sec=16.0 if cloud_vis.is_local else 8.0,
                )
        elif sc_mode == "custom":
            url = str(sc.get("base_url") or "").strip()
            is_loc = _is_local_url(url)
            if network_tier == "L1" or is_loc:
                key = str(sc.get("api_key") or "").strip()
                if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                    key = str(ch.get("api_key") or "").strip()
                model = str(sc.get("model") or "").strip()
                if url and model and _is_valid_key(key, url):
                    return ResolvedLLMEndpoint(
                        task="scout",
                        base_url=url,
                        api_key=key or "ollama",
                        model=model,
                        provider_label=str(sc.get("provider_label") or _guess_provider_label(url)),
                        is_local=is_loc,
                        supports_vision=True,
                        enable_tools=False,
                        timeout_sec=16.0 if is_loc else 8.0,
                    )

        loc_url = str(of.get("base_url") or self.cfg.ollama_base_url or "http://127.0.0.1:11434/v1").strip()
        sc_local_model = str(sc.get("model") or "").strip()
        if not sc_local_model or (sc_mode == "custom" and not _is_local_url(str(sc.get("base_url") or ""))):
            sc_local_model = resolved_local_model or str(of.get("model") or "qwen3.5:9b").strip()
        return ResolvedLLMEndpoint(
            task="scout",
            base_url=loc_url,
            api_key=str(of.get("api_key") or "ollama").strip() or "ollama",
            model=sc_local_model,
            provider_label="本地视觉观察哨",
            is_local=True,
            supports_vision=True,
            enable_tools=False,
            timeout_sec=16.0,
        )

    def _resolve_draft_connection_creds(
        self,
        conn_id: str = "",
        draft_conn: dict[str, Any] | None = None,
    ) -> tuple[str, str, str, str]:
        """解析草稿或已存连接的 (base_url, api_key, default_model, label)。"""
        with self._lock:
            existing = dict(self._find_conn_locked(conn_id) or {})
        merged = dict(existing)
        if isinstance(draft_conn, dict):
            for k, v in draft_conn.items():
                if k == "clear_api_key" and v is True:
                    merged["api_key"] = ""
                elif k == "api_key":
                    sv = str(v or "").strip()
                    if sv and "****" not in sv:
                        merged["api_key"] = sv
                elif v is not None:
                    merged[k] = v
        url = str(merged.get("base_url") or "").strip()
        key = str(merged.get("api_key") or "").strip()
        model = str(merged.get("default_model") or "").strip()
        if not model and isinstance(merged.get("models"), list) and merged["models"]:
            model = str(merged["models"][0]).strip()
        lbl = str(merged.get("name") or merged.get("provider_label") or _guess_provider_label(url)).strip()
        return (url, key, model, lbl)

    async def fetch_connection_models(
        self,
        conn_id: str = "",
        draft_conn: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """连接远端 OpenAI /v1/models 或 Ollama /api/tags 动态拉取可用模型列表，并可选同步写回连接缓存。"""
        url, key, _, lbl = self._resolve_draft_connection_creds(conn_id=conn_id, draft_conn=draft_conn)
        if not url:
            return {"ok": False, "error": "请先填写接口地址 (Base URL)"}
        if not _is_valid_key(key, url):
            return {"ok": False, "error": "请先填写有效的 API Key"}

        t0 = time.monotonic()
        models_found: list[str] = []
        use_proxy = _needs_system_proxy(url)
        try:
            async with httpx.AsyncClient(trust_env=use_proxy, timeout=8.0) as hc:
                # 1. 若为 Ollama (:11434)，优先尝试 /api/tags 获取准确本地模型 tag
                if ":11434" in url or _is_local_url(url):
                    base_root = url[:-3] if url.rstrip("/").endswith("/v1") else url.rstrip("/")
                    try:
                        r_tags = await hc.get(f"{base_root.rstrip('/')}/api/tags", timeout=3.5)
                        if r_tags.status_code == 200:
                            data_tags = r_tags.json()
                            for m in data_tags.get("models") or []:
                                m_name = str(m.get("name") or "").strip()
                                if m_name and m_name not in models_found:
                                    models_found.append(m_name)
                    except Exception:
                        pass

                # 2. 标准 OpenAI /v1/models 查询
                if not models_found:
                    headers = {"Authorization": f"Bearer {key}"} if key else {}
                    r_mod = await hc.get(f"{url.rstrip('/')}/models", headers=headers)
                    r_mod.raise_for_status()
                    payload = r_mod.json()
                    items = payload.get("data") if isinstance(payload, dict) else None
                    if isinstance(items, list):
                        for item in items:
                            if isinstance(item, dict) and item.get("id"):
                                mid = str(item["id"]).strip()
                                if mid and mid not in models_found:
                                    models_found.append(mid)

            latency_ms = int((time.monotonic() - t0) * 1000)
            if not models_found:
                return {"ok": False, "latency_ms": latency_ms, "error": "接口已连通但未返回模型列表，可手动输入模型名"}

            # 若该连接已存在于连接池，将拉取到的模型列表合并持久化
            if conn_id:
                with self._lock:
                    existing = self._find_conn_locked(conn_id)
                    if existing is not None:
                        prev = [str(x).strip() for x in (existing.get("models") or []) if str(x).strip()]
                        existing["models"] = list(dict.fromkeys(prev + models_found))[:60]
                        if not existing.get("default_model") and existing["models"]:
                            existing["default_model"] = existing["models"][0]
                        self._save_persisted()

            return {
                "ok": True,
                "latency_ms": latency_ms,
                "provider_label": lbl,
                "models": models_found[:60],
                "count": len(models_found),
            }
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            err_str = str(exc)
            if len(err_str) > 96:
                err_str = err_str[:96] + "..."
            return {"ok": False, "latency_ms": latency_ms, "error": err_str}

    async def _ping_openai_endpoint(self, url: str, key: str, model: str, label: str = "") -> dict[str, Any]:
        if not url or not model:
            return {"ok": False, "error": "请先填写 Base URL 与模型名称"}
        if not _is_valid_key(key, url):
            return {"ok": False, "error": "请先填写有效的 API Key"}

        t0 = time.monotonic()
        try:
            use_proxy = _needs_system_proxy(url)
            async with httpx.AsyncClient(trust_env=use_proxy, timeout=9.0) as hc:
                client = AsyncOpenAI(api_key=key or "ollama", base_url=url, http_client=hc, max_retries=0)
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": [{"role": "user", "content": "请只回复OK两个字母"}],
                    "temperature": 0.1,
                    "max_tokens": 16,
                }
                if _should_disable_reasoning(model):
                    kwargs["reasoning_effort"] = "none"
                usage = dict(task="test", route="local" if _is_local_url(url) else "cloud", base_url=url)
                try:
                    resp = await complete_chat(client, kwargs, **usage)
                except Exception as first_err:
                    if "reasoning_effort" in kwargs and "400" in str(first_err):
                        kwargs.pop("reasoning_effort", None)
                        resp = await complete_chat(client, kwargs, **usage)
                    else:
                        raise
                latency_ms = int((time.monotonic() - t0) * 1000)
                preview = (resp.choices[0].message.content or "").strip()[:24]
                return {
                    "ok": True,
                    "latency_ms": latency_ms,
                    "model": model,
                    "provider_label": label or _guess_provider_label(url),
                    "reply_preview": preview or "OK",
                }
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            err_str = str(exc)
            if len(err_str) > 96:
                err_str = err_str[:96] + "..."
            return {"ok": False, "latency_ms": latency_ms, "model": model, "error": err_str}

    async def test_connection(
        self,
        conn_id: str = "",
        draft_conn: dict[str, Any] | None = None,
        model_override: str = "",
    ) -> dict[str, Any]:
        """对连接池中的单个 AI 连接进行实时连通性与首包延迟测试。"""
        url, key, default_model, lbl = self._resolve_draft_connection_creds(conn_id=conn_id, draft_conn=draft_conn)
        target_model = (model_override or default_model).strip()
        return await self._ping_openai_endpoint(url=url, key=key, model=target_model, label=lbl)

    async def test_slot_connectivity(
        self,
        slot: str,
        draft_slot: dict[str, Any] | None = None,
        resolved_local_model: str = "",
        draft_slots: dict[str, Any] | None = None,
        draft_connections: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """在设置界面对指定任务槽执行一次极轻量 (<=16 tokens) 真实连通性与首包延迟测试。"""
        with self._lock:
            snap_conns = [dict(c) for c in self._state.get("connections", [])]
            if isinstance(draft_connections, list) and draft_connections:
                old_map = {str(c.get("id")): c for c in snap_conns if c.get("id")}
                merged_conns: list[dict[str, Any]] = []
                for dc in draft_connections:
                    if isinstance(dc, dict):
                        cid = str(dc.get("id") or "").strip()
                        merged_conns.append(self._merge_connection_dict_locked(old_map.get(cid) if cid else None, dc))
                if merged_conns:
                    snap_conns = merged_conns

            snap: dict[str, dict[str, Any]] = {
                s_k: dict(self._state[s_k]) for s_k in ("chat", "vision", "background", "scout", "offline")
            }

            def _merge_one(s_name: str, patch_d: dict[str, Any]) -> None:
                if s_name not in snap:
                    return
                merged = dict(snap[s_name])
                if "connection_id" not in patch_d and ("base_url" in patch_d or "api_key" in patch_d):
                    merged["connection_id"] = ""
                for k, v in patch_d.items():
                    if k == "clear_api_key" and v is True:
                        merged["api_key"] = ""
                    elif k == "api_key":
                        s_val = str(v or "").strip()
                        if s_val and "****" not in s_val:
                            merged["api_key"] = s_val
                    elif v is not None:
                        merged[k] = v
                snap[s_name] = merged

            if isinstance(draft_slots, dict):
                for s_k, s_v in draft_slots.items():
                    if isinstance(s_v, dict):
                        _merge_one(s_k, s_v)
            if isinstance(draft_slot, dict):
                _merge_one(slot, draft_slot)

            for s_k in ("chat", "vision", "background", "scout", "offline"):
                snap[s_k] = self._hydrate_slot_locked(s_k, snap[s_k], snap_conns)

        ch = snap["chat"]
        of = snap["offline"]
        target_cfg = snap.get(slot, ch)

        if slot == "offline" or target_cfg.get("mode") == "local_only":
            url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
            key = str(of.get("api_key") or "ollama").strip() or "ollama"
            if slot == "scout" and str(target_cfg.get("model") or "").strip():
                model = str(target_cfg.get("model")).strip()
            else:
                model = str(of.get("model") or resolved_local_model or self.cfg.ollama_text_model).strip()
            lbl = str(of.get("provider_label") or _guess_provider_label(url))
        elif slot in ("vision", "background", "scout") and target_cfg.get("mode") == "inherit_chat":
            if ch.get("mode") == "local_only":
                url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
                key = str(of.get("api_key") or "ollama").strip() or "ollama"
                model = str(of.get("model") or resolved_local_model or self.cfg.ollama_text_model).strip()
                lbl = str(of.get("provider_label") or _guess_provider_label(url))
            else:
                url = str(ch.get("base_url") or "").strip()
                key = str(ch.get("api_key") or "").strip()
                model = str(ch.get("model") or "").strip()
                lbl = str(ch.get("provider_label") or _guess_provider_label(url))
        else:
            url = str(target_cfg.get("base_url") or "").strip()
            key = str(target_cfg.get("api_key") or "").strip()
            if not key and slot in ("vision", "background", "scout") and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(target_cfg.get("model") or "").strip()
            lbl = str(target_cfg.get("provider_label") or _guess_provider_label(url))

        return await self._ping_openai_endpoint(url=url, key=key, model=model, label=lbl)
