"""
快脑 (System 1 · FastBrain)：
- 挂载世界状态黑板 (Zero-Tool-RTT) 与四层跨天记忆混合召回；
- 云边「认知范式」三级弹性切换：
  * L1 (4G/5G 满血): DeepSeek-V3 (含 Function Calling) + 云端高精视觉 VLM (未配云端 Key 时无缝使用本机 Ollama Qwen3.5 原生多模态)
  * L2 (1格极弱网): 裁剪多跳工具循环、暂停图片上云，百字节流式保智商 (看图自动走本机 Qwen3.5 原生多模态)
  * L3 (无人区纯离线): 确定性本地 SQLite 路书/记忆事实预检索 + 本地 Ollama (qwen3.5:9b / 4b, 关闭思考链 <100ms 首包) 专职拟人化口语表达 (Verbalizer)
  * 终极零依赖兜底: 若未配云端 Key 且未装 Ollama，自动由离线记忆+路书融合引擎流畅应答，100% 零报错！
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, aclosing
from typing import Any

import httpx
from openai import AsyncOpenAI

from ..blackboard import WorldStateBlackboard
from ..config import Settings
from ..llm_usage import stream_chat
from ..memory import MemoryRecallEngine
from ..model_process import stop_process
from ..roadbook import RoadbookRepository
from .dispatch import select_tools, valid_args
from .llm_router import LLMRouterManager, _needs_system_proxy, _should_disable_reasoning
from .rapport import companion_context
from .musing import SHOP_RULE
from . import inner_state
from .trip_math import calculate_trip_answer
from .conversation import current_topic, INVITE, OPENING, opening_topic, natural_opening, offline_opening, check_short_reply, short_update, simple_explanation, style_for_turn, voice_cue
from .persona import (
    QWEN_CHAT_STYLE,
    SENTENCE_SPLIT_RE,
    build_system_prompt,
    clean_for_speech,
    extract_emotion_and_clean,
)

# Skip short interjections and numeric thousands separators.
FIRST_CLAUSE_END = re.compile(r"[，：]|,(?!\d)")
OPENING_FILLER = re.compile(r"\s*(?:(?:嘿嘿?|嗨|嗯嗯?|哇|哈{2,}|好呀|好哒|哎呀)[。！!；;\n]+\s*)+")


logger = logging.getLogger("uvicorn.error")
LIVE_QUERY = re.compile(r"到哪[里儿]?了|在哪|什么地方|定位|坐标|位置|现在.*(?:时间|几时)|几点|海拔|车速|时速")
REPLAY = re.compile(r"再说一遍|重复一遍|再讲一遍|没听清|复述|再播一次")


def _speech_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _dialogue_context(question, history):
    """Filter the prompt without changing the recorded transcript."""
    if REPLAY.search(question):
        return history, False
    if LIVE_QUERY.search(question) and not re.search(
        r"回忆|回溯|记得|之前|刚才|昨天|明天|几点出发|几点到|提醒|照片|时间轴|上次|分钟|小时后|点半|过一会", question
    ):
        return [], True
    if re.search(r"不对吧|不对啊|真的假的|真(?:的)?在|你确定|再查一下", question):
        recent = [m for m in history if m["role"] == "user"][-2:]
        return recent, any(LIVE_QUERY.search(m["content"]) for m in recent)
    seen = set()
    clean = []
    for msg in history:
        if msg["role"] == "assistant":
            key = _speech_key(msg["content"])
            if len(key) >= 18 and key in seen:
                if clean and clean[-1]["role"] == "user":
                    clean.pop()
                continue
            seen.add(key)
        clean.append(msg)
    return clean, False


def split_speech_buffer(buf: str, first: bool) -> tuple[list[str], str]:
    # Keep a greeting with the following clause, without delaying short warnings.
    # The final stream flush still speaks a standalone greeting.
    greeting = OPENING_FILLER.match(buf) if first else None
    parts = SENTENCE_SPLIT_RE.split(buf[greeting.end():] if greeting else buf)
    if greeting:
        parts[0] = greeting.group() + parts[0]
    ready, tail = parts[:-1], parts[-1]
    if first:
        start = ready[0] if ready else tail
        for match in FIRST_CLAUSE_END.finditer(start):
            if len(clean_for_speech(start[:match.start()])) >= 6:
                cut = match.end()
                if ready:
                    ready[:1] = [start[:cut], start[cut:]]
                else:
                    ready, tail = [start[:cut]], start[cut:]
                break
    return [text for part in ready if (text := clean_for_speech(part))], tail


# 智能工具按需挂载 + 口语祈使句安全兜底：既保证纯闲聊零工具首包极速，又彻底消除换种口语表达就漏挂工具的盲区！
TOOL_INTENT_TRIGGER_RE = re.compile(
    r"(换|切|变|改|调|选形象|声音|音色|声线|口音|陕西|男声|女声|moss|550|人物|模型|形象|角色|钟离|公子|星野|仙狐|柴犬|小春|名取|阿凯|星瞳|"
    r"性格|人设|毒舌|损友|治愈|沉稳|动作|捂.{0,3}脸|看.{0,6}窗外|挥挥?手|招招?手|打个招呼|转[个一两几]?圈|转个身|走[几两2]步|走个秀|卖萌|比耶|比心|星星眼|"
    r"自检|检查|体检|就绪|接口|配置|模块|"
    r"天气|气温|几度|多少度|冷不冷|热不热|起雾|下雨|下雪|暴雪|刮风|在哪|位置|什么路|哪条街|实况|"
    r"日落|天黑|日出|天亮|日照金山|黄金光线|夜路|摸黑|夜翻|来得及|来不来得及|赶到|赶去|住哪|落脚|过夜|好睡|"
    r"加油|油站|油箱|见底|没油|亏电|没电|表显|92|95|柴油|充电|快充|超充|补能|医院|卫生院|诊所|吸氧|酒店|宾馆|民宿|客栈|住宿|吃饭|餐馆|面馆|火锅|修车|救援|服务区|附近|周边|哪有|哪里有|多远|"
    r"记住|记下|别忘|外号|起名|取名|改名|起个名|名字|称呼|自称|怎么称呼|叫你|喊你|不喝|不吃|习惯|偏好|"
    r"规划|路线|行程|改道|改去|绕道|绕开|绕行|改走|换条路|折返|偏航|不去|先去|再去|顺道|拐去|途经|目的地|接下来去|"
    r"提醒|叫我|闹钟|倒计时|分钟后|小时后|点半|到点|到了.*告诉我|还有.*公里|海拔.*提醒|海拔.*告诉|"
    r"时间轴|回溯|翻一下|查一下|上午|早上|中午|下午|刚才|刚刚|那会儿|几点|原话|拍到了啥|聊了啥|"
    r"花了|块钱|记一笔|算一笔|花销|\d+\s*(元|块|毛|km|公里|米|分钟|小时|点|%)|加了.*油|充满|油费|电费|过路费|高速费|停车费|房费|门票|记账|账本|账单|开销|花费|总花费|续航|还能跑|剩多少|"
    r"安静|闭嘴|别说话|别吵|消停|静音|勿扰|专心开|恢复聊天|"
    r"唤醒|免唤醒|小爱同学|喊名字才|叫名字才)",
    re.IGNORECASE,
)

IMPERATIVE_TOOL_FALLBACK_RE = re.compile(r"(帮我|替我|给我|麻烦你|请把|把.*(记|改|设|切|关|开|查|换|算))")


def should_mount_cockpit_tools(user_text: str, *, local_tuning: bool = True) -> bool:
    """判定当前用户话语是否可能涉及 12 项座舱/行程/账本/提醒/回溯工具调用（含祈使句与量词结构兜底）。"""
    txt = (user_text or "").strip()
    if not txt or txt.startswith(OPENING):
        return False
    # A general condensation question needs no live weather, location or trip facts.
    glass = r"(?:车窗|玻璃|挡风玻璃|车窗玻璃|眼镜|镜子)"
    if re.fullmatch(rf"(?:为什么{glass}|{glass}为什么)(?:容易|会|总是|总会)?起雾[呢啊呀]?[？?。]*", txt):
        return False
    # Durations like “拍了一下午” do not request a timeline lookup.
    if voice_cue(txt) == "倾听":
        txt = re.sub(r"了(?:一|半)个?(?:上午|下午|早上)", "了半天", txt)
        # A recent feeling alone is not a request to search the trip timeline.
        if not re.search(r"回忆|记得|查|几点|哪里|哪儿|什么|吗|[?？]|说过|说了|帮我|提醒|记录", txt):
            txt = re.sub(r"刚才|刚刚", "", txt)
    if local_tuning and "你更喜欢" in txt:
        txt = re.sub(r"安静的(?=湖|街|小|海|公园|地方|山|村)", "", txt)
    if not local_tuning:
        return bool(TOOL_INTENT_TRIGGER_RE.search(txt) or IMPERATIVE_TOOL_FALLBACK_RE.search(txt))
    # A joke about a notebook or an alarm is not an instruction to modify the ledger.
    if (re.search(r"接个?梗|开个玩笑|吐槽一句|调侃一句|闹钟.{0,8}谈", txt)
            and not re.search(r"提醒我|帮我|记一笔|记下来|设个|设置|改道|切换|打开|关闭|取消|叫醒|记账[，。！]|闹钟[，。！]", txt)):
        return False
    txt = re.sub("别给我上课|别给我讲道理|别给我建议", "", txt)
    return bool(TOOL_INTENT_TRIGGER_RE.search(txt) or IMPERATIVE_TOOL_FALLBACK_RE.search(txt))


class FastBrain:
    def __init__(
        self,
        cfg: Settings,
        roadbook: RoadbookRepository,
        recall_engine: MemoryRecallEngine,
        on_quiet_mode: Callable[[int], None] | None = None,
        on_cockpit_tool: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        llm_router: LLMRouterManager | None = None,
    ) -> None:
        self.cfg = cfg
        self.roadbook = roadbook
        self.recall_engine = recall_engine
        self.on_quiet_mode = on_quiet_mode
        self.on_cockpit_tool = on_cockpit_tool
        self.llm_router = llm_router or LLMRouterManager(cfg)

        self.network_tier: str = "L1"
        self.last_rtt_ms: int = 65
        self._probe_fail_streak: int = 0
        self._probe_task: asyncio.Task[None] | None = None
        self._running = False
        self._ollama_proc: subprocess.Popen | None = None
        self._warmup_task: asyncio.Task | None = None
        self._resolved_local_model: str | None = None
        self.installed_local_models: list[str] = []
        self.ollama_ready: bool = False
        self._local_http: httpx.AsyncClient | None = None
        self._cloud_http_direct: httpx.AsyncClient | None = None
        self._cloud_http_proxy: httpx.AsyncClient | None = None
        self._no_reasoning_param_models: set[str] = set()

    @property
    def cloud_llm_configured(self) -> bool:
        return self.llm_router.resolve_cloud_endpoint("chat", "L1") is not None

    @property
    def cloud_vlm_configured(self) -> bool:
        return self.llm_router.resolve_cloud_endpoint("vision", "L1") is not None

    async def ensure_local_ollama(self) -> str:
        """探测本地离线推理服务与已装多模态模型列表；若未启动则尝试无头拉起。"""
        base_v1 = self.llm_router.offline_base_url or self.cfg.ollama_base_url
        preferred = self.llm_router.offline_preferred_model or self.cfg.ollama_text_model
        tags_url = base_v1.rstrip("/").removesuffix("/v1") + "/api/tags"
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=2.0) as hc:
                    r = await hc.get(tags_url)
                    names = [m["name"] for m in r.json().get("models", []) if m.get("name")]
                    self.installed_local_models = names
                    self.ollama_ready = bool(names)
                    if preferred in names:
                        self._resolved_local_model = preferred
                        return self._resolved_local_model
                    for cand in ("qwen3.5:9b", "qwen3.5:4b", "qwen3.5:2b", "qwen3.8:latest", "qwen3.6:27b"):
                        if cand in names:
                            self._resolved_local_model = cand
                            return cand
                    if names:
                        self._resolved_local_model = names[0]
                        return names[0]
            except Exception:
                if attempt == 0 and shutil.which("ollama") and ("127.0.0.1" in base_v1 or "localhost" in base_v1):
                    env = os.environ.copy()
                    if "OLLAMA_MODELS" not in env and os.path.isdir(r"D:\ProgramData\ollama\manifests"):
                        env["OLLAMA_MODELS"] = r"D:\ProgramData\ollama"
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    try:
                        if self._ollama_proc is not None and self._ollama_proc.poll() is None:
                            continue
                        self._ollama_proc = subprocess.Popen(
                            ["ollama", "serve"],
                            env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=creationflags,
                        )
                        await asyncio.sleep(2.2)
                    except Exception:
                        break
        return self._resolved_local_model or preferred

    async def _warmup_cloud_connection(self) -> None:
        """启动时后台预热云端大模型 TLS Keep-Alive 连接池，消除首轮对话 ~1.2s 的冷握手开销。"""
        ep = self.llm_router.resolve_cloud_endpoint("chat", "L1")
        if ep is None or ep.is_local:
            return
        try:
            hc = self._get_http_client(ep.base_url, timeout_sec=8.0)
            await hc.get(ep.base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {ep.api_key}"})
        except Exception:
            pass

    def _get_http_client(self, base_url: str, timeout_sec: float) -> httpx.AsyncClient:
        u_low = (base_url or "").lower()
        is_local = (
            ("127.0.0.1" in u_low)
            or ("localhost" in u_low)
            or ("host.docker.internal" in u_low)
            or (":11434" in u_low)
        )
        pool_limits = httpx.Limits(max_connections=12, max_keepalive_connections=6, keepalive_expiry=90.0)
        if is_local:
            if self._local_http is None or self._local_http.is_closed:
                self._local_http = httpx.AsyncClient(trust_env=False, timeout=timeout_sec * 3, limits=pool_limits)
            return self._local_http
        if _needs_system_proxy(base_url):
            if self._cloud_http_proxy is None or self._cloud_http_proxy.is_closed:
                self._cloud_http_proxy = httpx.AsyncClient(trust_env=True, timeout=timeout_sec * 3, limits=pool_limits)
            return self._cloud_http_proxy
        if self._cloud_http_direct is None or self._cloud_http_direct.is_closed:
            self._cloud_http_direct = httpx.AsyncClient(trust_env=False, timeout=timeout_sec * 3, limits=pool_limits)
        return self._cloud_http_direct

    async def start_network_probe(self, get_sim_hint: Callable[[], str | None]) -> None:
        await self.ensure_local_ollama()
        self._warmup_task = asyncio.create_task(self._warmup_cloud_connection())
        self._running = True
        self._probe_task = asyncio.create_task(self._probe_loop(get_sim_hint))

    async def stop(self) -> None:
        self._running = False
        for task in (self._probe_task, self._warmup_task):
            if task:
                task.cancel()
        await asyncio.to_thread(stop_process, self._ollama_proc)
        self._ollama_proc = None
        self.ollama_ready = False
        self._resolved_local_model = None
        for client_attr in ("_local_http", "_cloud_http_direct", "_cloud_http_proxy"):
            c = getattr(self, client_attr, None)
            if c is not None:
                await c.aclose()
                setattr(self, client_attr, None)

    def _build_probe_targets(self) -> list[tuple[str, dict[str, str]]]:
        """构建多源高可用网络探测端点列表（优先探测实际配置的主力模型网关，辅以高德/百炼/火山多源防单点抖动误降级）。"""
        targets: list[tuple[str, dict[str, str]]] = []
        ep = self.llm_router.resolve_cloud_endpoint("chat", "L1")
        if ep is not None and not ep.is_local and ep.base_url.startswith("http"):
            models_url = ep.base_url.rstrip("/") + "/models"
            hdrs = {"Authorization": f"Bearer {ep.api_key}"} if ep.api_key else {}
            targets.append((models_url, hdrs))
        for backup_url in (
            "https://restapi.amap.com",
            "https://dashscope.aliyuncs.com",
            "https://www.volcengine.com",
        ):
            if not any(backup_url in u for u, _ in targets):
                targets.append((backup_url, {}))
        return targets

    async def probe_network_once(self) -> tuple[str, int]:
        """执行单轮多源容错网络探测，连续 2 次全端点失败才降级 L3，彻底消除高速基站切换瞬时毛刺。"""
        targets = self._build_probe_targets()
        best_rtt: int | None = None
        for url, hdrs in targets:
            t0 = time.monotonic()
            try:
                hc = self._get_http_client(url, timeout_sec=2.2)
                if url.endswith("/models"):
                    resp = await hc.get(url, headers=hdrs, timeout=2.2)
                else:
                    resp = await hc.head(url, headers=hdrs, timeout=2.2)
                if resp.status_code < 500:
                    rtt_ms = max(1, int((time.monotonic() - t0) * 1000))
                    best_rtt = rtt_ms if best_rtt is None else min(best_rtt, rtt_ms)
                    # 首选端点低延迟直通则无需继续探测备用源
                    if best_rtt < 600:
                        break
            except Exception:
                continue

        if best_rtt is not None:
            self._probe_fail_streak = 0
            self.last_rtt_ms = best_rtt
            self.network_tier = "L1" if best_rtt < 850 else "L2"
            return (self.network_tier, self.last_rtt_ms)

        self._probe_fail_streak += 1
        if self._probe_fail_streak >= 2 or self.network_tier == "L3":
            self.last_rtt_ms = 9999
            self.network_tier = "L3"
        else:
            # 首次全超时先温和切 L2 观察一拍，避免偶发丢包瞬间切断云端流
            self.last_rtt_ms = max(self.last_rtt_ms, 1200)
            self.network_tier = "L2"
        return (self.network_tier, self.last_rtt_ms)

    PROBE_INTERVAL_HEALTHY_SEC = 10.0
    PROBE_INTERVAL_DEGRADED_SEC = 3.0

    async def _probe_loop(self, get_sim_hint: Callable[[], str | None]) -> None:
        while self._running:
            hint = get_sim_hint()
            if hint in ("L1", "L2", "L3"):
                self._probe_fail_streak = 0
                self.network_tier = hint
                self.last_rtt_ms = {"L1": 65, "L2": 1150, "L3": 9999}[hint]
                await asyncio.sleep(2.0)
                continue

            if not self.llm_router.has_any_cloud_task_configured():
                # 纯本地模式直接锁定零等待本地引擎，不浪费外网探测超时
                self.network_tier = "L1" if self.ollama_ready else "L3"
                self.last_rtt_ms = 12 if self.ollama_ready else 9999
                await asyncio.sleep(4.0)
                continue

            await self.probe_network_once()
            # L1 健康时降低对云端 /models 接口的探测频率；弱网/断网时保持 3s 快速恢复探测
            await asyncio.sleep(self.PROBE_INTERVAL_HEALTHY_SEC if self.network_tier == "L1" else self.PROBE_INTERVAL_DEGRADED_SEC)

    def _build_deterministic_facts(self, user_text: str, blackboard: WorldStateBlackboard) -> str:
        """L2/L3 确定性代码预检索：把安全知识、前方补给查准喂给模型，消灭小模型工具调用幻觉。"""
        facts: list[str] = []
        if any(
            k in user_text
            for k in (
                "高反", "头疼", "头晕", "头胀", "暗冰", "打滑", "雪地", "下坡", "刹车",
                "防滑链", "胎压", "横风", "侧风", "沙尘", "掉电", "低温", "暴雨", "落石",
                "塌方", "涉水", "犯困", "牦牛", "牛羊",
            )
        ):
            kb = self.roadbook.search_safety_kb(user_text)
            for item in kb[:2]:
                facts.append(f"- {item['topic']}：{item['content']}")

        if not blackboard.gps_unavailable and any(
            k in user_text
            for k in ("油", "加油", "没油", "充电", "快充", "没电", "补能", "续航", "医院", "吸氧", "供氧", "酒店", "住", "修车", "垭口", "镇")
        ):
            places = self.roadbook.search_ahead_places(blackboard.lat, blackboard.lng, category="all", max_km=160.0,
                                                       nearby_only=bool(blackboard.temporary_stop))
            if places:
                p_str = "；".join(f"{p['name']}({p['dist_km']}km,海拔{p.get('altitude_m',0)}m)" for p in places[:5])
                facts.append(f"- 160km内节点与补给（直线距离，方向未知）：{p_str}")
        if any(
            k in user_text
            for k in ("日落", "天黑", "日出", "日照金山", "夜路", "摸黑", "来得及", "赶到", "赶去", "住哪", "过夜", "落脚")
        ):
            dl = blackboard.daylight_window
            if dl:
                sol = dl.get("solar") or {}
                facts.append(
                    f"- 当地真实天光与落脚推演：日出{sol.get('sunrise_hhmm')}，日照金山黄金窗{sol.get('golden_hour_start_hhmm')}起，"
                    f"日落{sol.get('sunset_hhmm')}，彻底天黑{sol.get('civil_dusk_hhmm')}；{dl.get('advice','')}"
                )
        return "\n".join(facts)

    async def stream_reply(
        self,
        user_text: str,
        blackboard: WorldStateBlackboard,
        working_context: list[dict[str, str]],
        memory_bundle: dict[str, Any],
        media_snapshots: list[dict[str, Any]] | None = None,
        on_emotion: Callable[[str, str], Awaitable[None]] | None = None,
        moss_mode: bool = False,
        male_buddy_mode: bool = False,
        personality: str = "lively_cute",
        character_name: str = "",
        assistant_name: str = "",
        driver_address: str = "",
        driver_address_mode: str = "rare",
        assistant_self_ref: str = "auto",
        prompt_state_getter: Callable[[], dict[str, Any]] | None = None,
        preview=None,
        preparing: bool = False,
    ) -> AsyncIterator[tuple[str, str]]:
        """
        流式产出 `(单句语音文本, brain_provider)`。
        支持云端 DeepSeek-V3 与本地 Ollama Qwen3.5 原生 Function Calling 调用座舱工具，并在调用切换后即时刷新人设！
        """
        opening = user_text.startswith(OPENING) and not media_snapshots
        if preparing and (not preview or opening or media_snapshots or moss_mode
                          or inner_state.QUESTION.fullmatch(user_text.strip())):
            return
        affect_enabled = getattr(getattr(self, "cfg", None), "companion_affect_enabled", False) is True
        if (affect_enabled
                and not media_snapshots and not moss_mode and blackboard is not None
                and inner_state.QUESTION.fullmatch(user_text.strip())
                and (rapport := memory_bundle.get("rapport"))):
            state = prompt_state_getter() if prompt_state_getter else {}
            persona = "buddy" if state.get("male_buddy_mode", male_buddy_mode) else state.get("personality", personality)
            if (persona in inner_state.LINES and not state.get("moss_mode")
                    and not (state.get("trip_profile") or {}).get("custom_persona_prompt")):
                emotion, line = await inner_state.self_report(rapport, blackboard, persona, working_context)
                if not line:
                    return
                if on_emotion:
                    await on_emotion(emotion, "local_affect")
                yield line, "local_affect"
                return
        guard = []
        live = False
        owner = getattr(memory_bundle.get("rapport"), "owner", None)
        musing = getattr(owner, "musing", None)
        shop_rule = bool(musing and blackboard is not None and not media_snapshots
                         and SHOP_RULE.fullmatch(user_text) and musing.context(user_text, blackboard))
        if not opening and not media_snapshots:
            if not REPLAY.search(user_text):
                old = [_speech_key(m["content"]) for m in working_context if m["role"] == "assistant"]
                guard = [s for s in old[-6:] if len(s) >= 18]
            if not shop_rule:
                working_context, live = _dialogue_context(user_text, working_context)
        if not opening and not media_snapshots and re.fullmatch(
            r"你(?:刚才|刚刚)?(?:有|能|真的)?亲眼(?:看到|看见)(?:了)?我(?:刚才|刚刚)?(?:拍了什么|拍的什么|拍的照片|做了什么)(?:吗|了吗)?[？?。]*",
            user_text.strip(),
        ):
            if on_emotion:
                await on_emotion("calm", "local_perception")
            yield "没有，这次没收到画面，没法确认。", "local_perception"
            return
        det_facts = "" if opening else self._build_deterministic_facts(user_text, blackboard)
        primary_image_url = media_snapshots[0]["data_url"] if media_snapshots else None
        active_task = "vision" if primary_image_url else "chat"
        cloud_ep = self.llm_router.resolve_cloud_endpoint(active_task, network_tier=self.network_tier)
        use_rich_cloud_ctx = (cloud_ep is not None) and (not cloud_ep.is_local) and (self.network_tier == "L1")

        selected = select_tools(user_text) if not opening and not primary_image_url and not shop_rule else []
        if preparing and (selected or shop_rule or live or det_facts):
            return
        executed = set()

        def tools_for(endpoint):
            if not selected:
                return False
            tuned = endpoint.is_local and endpoint.model in ("qwen3.5:9b", "qwen3.5:4b")
            rapport = memory_bundle.get("rapport")
            if tuned and rapport and rapport.known_name_question(user_text, getattr(blackboard, "trip_day", 0)):
                return False
            if (tuned and working_context and re.fullmatch(r"你还记得我刚才说的.{1,8}吗[？?。]?", user_text.strip())
                    and not re.search("提醒|拍|记账|费用|时间轴|照片", user_text)):
                return False
            return should_mount_cockpit_tools(user_text, local_tuning=tuned)

        if not primary_image_url and not opening and not det_facts and (not selected or not should_mount_cockpit_tools(user_text)):
            working_context = current_topic(working_context, user_text)
        conversation_text = "" if opening else "\n".join(
            [str(msg.get("content", "")) for msg in working_context[-4:] if msg.get("role") == "user"]
            + [user_text]
        )

        def _build_current_sys_prompt(rich_flag: bool = use_rich_cloud_ctx, endpoint=cloud_ep) -> str:
            local_qwen = endpoint.is_local and endpoint.model in ("qwen3.5:9b", "qwen3.5:4b")
            cognitive_load = getattr(blackboard, "cognitive_load", "high")
            compact = bool(
                local_qwen and not live and active_task == "chat" and not tools_for(endpoint) and not det_facts
                and cognitive_load in {"low", "medium"}
            )
            st = prompt_state_getter() if prompt_state_getter else {}
            introduction = compact and re.search(r"什么样的旅伴|你的性格|介绍一下你自己",user_text)
            profile = st.get("trip_profile")
            if getattr(blackboard, "gps_unavailable", False):
                profile = {
                    **(profile or {}), "trip_title": "等待定位", "origin_name": "未知",
                    "destination_name": "计划目的地", "route_summary": "当前位置未知",
                }
            elif getattr(blackboard, "temporary_stop", None):
                profile = {**(profile or {}), "route_mode": "custom", "trip_title": "临时停靠",
                           "destination_name": blackboard.temporary_stop["name"],
                           "route_summary": "原行程暂挂，抵达或取消后恢复，仅显示直线距离。"}
            elif live and getattr(blackboard, "off_route", False):
                profile = {
                    **(profile or {}), "trip_title": "路线外行驶", "origin_name": "未知",
                    "destination_name": "原计划目的地", "route_summary": "偏离规划，当前道路未知",
                }
            memory = "" if live or (opening and local_qwen) or introduction else memory_bundle.get("memory_prompt", "")
            if (affect_enabled and compact
                    and not opening and cognitive_load == "low" and not st.get("moss_mode", moss_mode)
                    and not (profile or {}).get("custom_persona_prompt")):
                persona = "buddy" if st.get("male_buddy_mode", male_buddy_mode) else st.get("personality", personality)
                cue = inner_state.opinion(user_text, persona, memory_bundle.get("rapport"))
                if cue:
                    memory = "\n".join(filter(None, (memory, cue)))
            prompt = build_system_prompt(
                blackboard=blackboard,
                memory_block=memory,
                extra_facts=det_facts,
                moss_mode=bool(st.get("moss_mode", moss_mode)),
                male_buddy_mode=bool(st.get("male_buddy_mode", male_buddy_mode)),
                personality=str(st.get("personality", personality)),
                character_name=str(st.get("character_name", character_name)),
                assistant_name=str(st.get("assistant_name", assistant_name)),
                driver_address=str(st.get("driver_address", driver_address)),
                driver_address_mode=str(st.get("driver_address_mode", driver_address_mode)),
                assistant_self_ref=str(st.get("assistant_self_ref", assistant_self_ref)),
                rich_context=rich_flag,
                compact_chat=compact,
                card_chat=bool(memory_bundle.get("rapport") and not opening),
                flexible_dialogue=not local_qwen and cognitive_load == "low",
                conversation_text="聊聊自己" if introduction else (user_text if compact else conversation_text),
                trip_profile=profile,
                guide_snippets="" if live or (opening and local_qwen) else str(st.get("guide_snippets") or ""),
            )
            if st.get("overnight_stop"):
                prompt += f"\n今日已确认在{st['overnight_stop']}落脚，后续行程留到明天。全程终点不变，未预订酒店。"
            rapport = memory_bundle.get("rapport")
            shared = ""
            if live and blackboard is not None:
                status = ("等待真实定位，当前位置未知" if blackboard.gps_source == "waiting" else
                          "仿真数据，不能代表真实位置" if blackboard.gps_source == "mock_g318" else
                          "定位已过期，只能描述上次记录" if not blackboard.gps_fix_fresh else "定位有效")
                prompt += (f"\n定位状态：{status}。只回答本轮问题，优先一句话说清，依据最新传感器和工具结果。"
                           "不能从规划路线、摄像头状态或旧对话推断当前道路。缺少地名就说明未知。")
            if not live and rapport and active_task == "chat" and not st.get("moss_mode", moss_mode) and blackboard is not None:
                custom = (st.get("trip_profile") or {}).get("custom_persona_prompt")
                character = "buddy" if st.get("male_buddy_mode", male_buddy_mode) else st.get("personality", personality)
                shared = companion_context(
                    rapport, user_text, blackboard, character, custom,
                    conversational=not opening and not det_facts and not tools_for(endpoint),
                )
                if (st.get("expression_style") and not custom and cognitive_load == "low" and not det_facts
                        and not tools_for(endpoint) and voice_cue(user_text) != "倾听"
                        and rapport.presence.current() != "care" and rapport.state["humor"] >= 0):
                    shared += " 当前表情语气：" + st["expression_style"] + "。"
                if shared:
                    shared = "\n" + shared
            if opening and not local_qwen:
                style = "可以顺势问一句，不要连问。" if user_text.endswith(INVITE) else "只说一句陈述句，说完就停，不索要回应。"
                return prompt + shared + "\n这次由你主动搭话。题材仅供参考，结合最近的聊天自然发挥，别重复刚聊过的内容或虚构共同经历。" + style
            if opening:
                if prompt.startswith(QWEN_CHAT_STYLE) and not (st.get("trip_profile") or {}).get("custom_persona_prompt"):
                    return ("你是个会聊天的朋友。这次由你自然开启话题。按下面要求直接说一句，"
                            "像面对面聊天，三十字左右。不称呼对方，可顺着旅途聊天，不编造路况或驾驶建议。"
                            "句子里保留题材中的关键词。按要求提问或陈述，别写成散文，不编造亲身经历、身体、家乡和目击。") + shared
                return prompt + shared + (
                    "\n这是你主动开启一个新话题。优先这次给的题材，允许自然衔接旅途，像熟人刚想到一件小事，"
                    "说一句有画面的口语，最多四十字。不提沉默和任务，不给驾驶建议；不编造目击、姓名和共同经历。"
                )
            if prompt.startswith(QWEN_CHAT_STYLE):
                heard = [str(m.get("content","")) for m in working_context if m.get("role")=="assistant"]
                cue = voice_cue(user_text)
                if st.get("personality", personality) == "lively_cute" and cue in {"玩笑","倾听","喜悦"} and not driver_address and not st.get("driver_address") and not st.get("guide_snippets") and not (st.get("trip_profile") or {}).get("custom_persona_prompt") and assistant_self_ref=="auto" and st.get("assistant_self_ref","auto")=="auto":
                    prompt = (QWEN_CHAT_STYLE + "\n直接用我、你。不要报名字、加说话人前缀或复述对方的话。"
                              "没有看到过对方的动作，不扮演司机。"
                              + (("\n有关记忆："+memory_bundle["memory_prompt"]) if memory_bundle.get("memory_prompt") else ""))
                prompt += "\n" + style_for_turn(user_text, heard)
                if heard:
                    prompt += ("\n上一轮你说过的话并不能证明发生过什么。只把对方亲口确认的细节和可靠记录当事实。"
                               "不要续写动作、外貌或天气。对方补充新细节，就接新细节，别把上一句换词再说一遍。")
                if short_update(user_text,working_context):
                    prompt += "\n这是一句日常分享。你不在现场，不能补充动作或具体情节。只接一句感受，说完就停。"
                if not opening and cue != "求建议" and not (st.get("trip_profile") or {}).get("custom_persona_prompt"):
                    prompt += "\n对方只是在分享时，不喊称呼，不主动提问，像朋友一样随口回应，不给建议。"
                if introduction:
                    prompt += "\n用一个具体场景说说你和朋友怎么相处。控制在三十五字以内，不说规则、功能和限制。"
            return prompt + shared

        async def local_answer(endpoint, sys_prompt):
            if not endpoint.is_local or endpoint.model != "qwen3.5:9b" or opening or primary_image_url:
                return None
            if answer := calculate_trip_answer(user_text):
                if on_emotion:
                    await on_emotion("calm", "local_trip_math")
                return answer, "local_trip_math"
            if (re.search(r"你(?:的|自己)?(?:童年|小时候)", user_text)
                    and re.search("当真|真的吗|真有|真实经历", user_text)
                    and not re.search("提醒|记录|帮我|设置|改道", user_text)):
                return "我没有自己的童年。要是讲故事，我会先告诉你是编的。", "local_identity"
            if re.fullmatch(
                r"(?:今天|现在|我)?(?:什么都)?不想聊(?:天)?[，, ]*陪我待一会儿(?:就好)?[。！!]*",user_text.strip()
            ):
                return "嗯，我在。","local_listening"
            if re.fullmatch(
                r"(?:你是谁|你(?:自己)?叫什么(?:名字)?)[，,？? ]*(?:只说(?:你自己的|你的)?名字)?[。？?！!]*",user_text.strip()
            ):
                state = prompt_state_getter() if prompt_state_getter else {}
                moss = state.get("moss_mode",moss_mode) or state.get("personality",personality)=="moss_scifi"
                name = "MOSS" if moss else (str(state.get("assistant_name",assistant_name) or "").strip() or "小豆")
                return name, "local_identity"
            if sys_prompt.startswith(QWEN_CHAT_STYLE) and (fact := simple_explanation(user_text)):
                if on_emotion:
                    await on_emotion("calm", "local_science")
                return fact, "local_science"

        async def run_endpoint(endpoint, tag, rich, window):
            if preparing and not endpoint.is_local:
                return
            prompt = _build_current_sys_prompt(rich, endpoint)
            answer = await local_answer(endpoint, prompt)
            if answer:
                yield answer
                return
            local_qwen = endpoint.is_local and endpoint.model in ("qwen3.5:9b", "qwen3.5:4b")
            if not tools_for(endpoint) and not live and not primary_image_url:
                window = min(window, 6)
            kwargs = dict(
                executed=executed,
                base_url=endpoint.base_url,
                api_key=endpoint.api_key,
                model=endpoint.model,
                sys_prompt=prompt,
                working_context=working_context[-4:] if opening and local_qwen else working_context[-window:],
                user_text=opening_topic(user_text) if opening and not local_qwen else user_text,
                blackboard=blackboard,
                image_data_url=primary_image_url,
                provider_tag=tag,
                route="offline" if endpoint is not cloud_ep else ("local" if endpoint.is_local else "cloud"),
                on_emotion=on_emotion,
                enable_tools=endpoint.enable_tools and tools_for(endpoint),
                first_token_timeout=endpoint.timeout_sec,
                sys_prompt_rebuilder=lambda: _build_current_sys_prompt(rich, endpoint),
            )
            if (musing and blackboard is not None and not opening and not live
                    and not primary_image_url and not kwargs["enable_tools"]
                    and (scene := musing.context(user_text, blackboard)) and scene in prompt):
                if preparing:
                    return
                draft = ""
                async with aclosing(self._stream_openai_compatible(**kwargs)) as stream:
                    async for part in stream:
                        draft += part
                        if re.search("[。！？!?]", draft) or len(draft) > 46:
                            break
                if draft and scene == musing.context(user_text, blackboard):
                    line = musing.phrase(draft, user_text, blackboard.trip_day, time.monotonic())
                    if line:
                        yield line, tag if line in draft else "local_imagination"
                return
            if opening:
                # The first streamed chunk may be only a clause. Validate a full line, then stop.
                subject = opening_topic(user_text).strip("。")
                style = "直接问对方一个小问题，以问号结尾" if user_text.endswith(INVITE) else "只说陈述句，不问问题"
                if local_qwen:
                    kwargs["user_text"] = OPENING + subject + "。" + style + "，二十来个字。围绕原话里的物件开个小玩笑，不换场景。"
                for _ in range(2 if local_qwen else 1):
                    line = ""
                    async with aclosing(self._stream_openai_compatible(**kwargs)) as stream:
                        async for part in stream:
                            line += part
                            if re.search("[。！？!?]", line) or len(line) > 48:
                                break
                    first = re.split(r"(?<=[。！？!?])", line, maxsplit=1)[0]
                    if spoken := natural_opening(user_text, first, match_subject=local_qwen):
                        yield spoken, tag
                        return
                    kwargs["sys_prompt"] += "紧扣题材中的具体词，说一句家常话，不编造亲身往事。" + style
                return
            if preparing:
                preview.prime(self._stream_openai_compatible, kwargs)
                return
            started = time.monotonic()
            for attempt in range(2):
                pending = []
                prefix = ""
                checking = bool(guard)
                received = False
                source = (preview.stream(self._stream_openai_compatible, kwargs)
                          if preview and not attempt else self._stream_openai_compatible(**kwargs))
                async with aclosing(source) as stream:
                    async for sent in stream:
                        received = True
                        if checking:
                            pending.append(sent)
                            prefix += _speech_key(sent)
                            if any(old.startswith(prefix) or prefix.startswith(old) for old in guard):
                                if len(prefix) >= 24:
                                    break
                                continue
                            checking = False
                            for part in pending:
                                yield part, tag
                            pending.clear()
                        else:
                            yield sent, tag
                if not received and not attempt and local_qwen and not kwargs["enable_tools"] and not primary_image_url:
                    # Some local decodes end after an emotion tag. Never repeat a tool call.
                    kwargs["sys_prompt"] += "\n请直接用一句能朗读的口语回答，不加表情标签。"
                    continue
                if not pending or len(prefix) < 18:
                    for part in pending:
                        yield part, tag
                    logger.info("llm_done provider=%s elapsed_ms=%d", tag, (time.monotonic() - started) * 1000)
                    return
                logger.warning("llm_duplicate provider=%s attempt=%d", tag, attempt + 1)
                # Never replay tools that could mutate the trip.
                if attempt or (kwargs["enable_tools"] and not live):
                    yield "刚才的回答重复了，我没法确认这次的答案。", "duplicate_guard"
                    return
                kwargs["enable_tools"] = False
                kwargs["working_context"] = []
                kwargs["sys_prompt"] += "\n此前回答有误。仅按最新问题和可验证数据重新简短作答。"

        provider_used = ""
        if cloud_ep is not None:
            started = time.monotonic()
            tag = f"{active_task}_{cloud_ep.model}_{self.network_tier.lower()}"
            try:
                async for sent, provider_used in run_endpoint(
                    cloud_ep, tag, use_rich_cloud_ctx, 6 if self.network_tier == "L2" else 24
                ):
                    yield sent, provider_used
            except Exception as exc:
                logger.warning("llm_failure provider=%s error=%s partial=%s elapsed_ms=%d",
                               tag, type(exc).__name__, bool(provider_used), (time.monotonic() - started) * 1000)
                if provider_used:
                    return

        if preparing:
            # Never start Ollama, fail over, or generate a fallback for a partial transcript.
            if cloud_ep is None:
                endpoint = self.llm_router.resolve_local_endpoint(active_task, resolved_local_model=self._resolved_local_model or "")
                async for _ in run_endpoint(endpoint, f"local_ollama_{endpoint.model}", False, 10):
                    pass
            return
        if not provider_used and executed:
            yield "操作已提交，没能确认结果，请核对记录。", "tool_interrupted"
            return
        if not provider_used:
            started = time.monotonic()
            logger.info("llm_route target=offline reason=%s", "no_primary" if cloud_ep is None else "primary_unavailable")
            try:
                local_model = self._resolved_local_model or await self.ensure_local_ollama()
                local_ep = self.llm_router.resolve_local_endpoint(active_task, resolved_local_model=local_model)
                tag = f"local_ollama_{local_ep.model}"
                async for sent, provider_used in run_endpoint(local_ep, tag, False, 10):
                    yield sent, provider_used
            except Exception as exc:
                logger.warning("llm_failure provider=offline error=%s partial=%s elapsed_ms=%d",
                               type(exc).__name__, bool(provider_used), (time.monotonic() - started) * 1000)
                if provider_used:
                    return

        # 3. 终极零外部依赖路书+跨天记忆融合应答器 (永不报错保底)
        if not provider_used and executed:
            yield "操作已提交，没能确认结果，请核对记录。", "tool_interrupted"
            return
        if not provider_used and opening:
            if fallback := offline_opening(user_text):
                yield fallback, "local_opening"
            return
        if not provider_used:
            logger.warning("llm_route target=roadbook reason=offline_unavailable")
            emo, fallback_sents = self._build_resilient_companion_fallback(
                user_text=user_text,
                blackboard=blackboard,
                memory_bundle=memory_bundle,
                media_snapshots=media_snapshots,
                det_facts=det_facts,
                moss_mode=moss_mode,
            )
            tag = "offline_companion_fallback"
            if on_emotion:
                await on_emotion(emo, tag)
            for s in fallback_sents:
                yield (s, tag)

    async def _stream_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        model: str,
        sys_prompt: str,
        working_context: list[dict[str, str]],
        user_text: str,
        blackboard: WorldStateBlackboard,
        image_data_url: str | None,
        provider_tag: str,
        on_emotion: Callable[[str, str], Awaitable[None]] | None,
        enable_tools: bool = False,
        first_token_timeout: float | None = None,
        sys_prompt_rebuilder: Callable[[], str] | None = None,
        route: str = "cloud",
        executed: set | None = None,
    ) -> AsyncIterator[str]:
        timeout_sec = first_token_timeout or self.llm_router.first_token_timeout_sec
        http_client = self._get_http_client(base_url, timeout_sec)

        async with AsyncExitStack() as cleanup:
            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout_sec * 3,
                max_retries=0,
                http_client=http_client,
            )

            tuned_chat = (model in ("qwen3.5:9b", "qwen3.5:4b") and not enable_tools and not image_data_url
                          and (sys_prompt.startswith(QWEN_CHAT_STYLE) or user_text.startswith(OPENING)))
            if not tuned_chat:
                sys_prompt += "\n不要复述历史里的打断标记。"
            messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
            original_question = user_text
            if tuned_chat and short_update(user_text, working_context):
                # A new anecdote can stand alone. Resolve pronouns from the nearest user turn.
                if re.match("它|他|她|那|这|其实|还|我其实", user_text):
                    last = next((m for m in reversed(working_context) if m.get("role") == "user"), None)
                    if last:
                        messages.append(last)
            elif tuned_chat and re.search(r"记得我|我.*到底是什么|我说过|我之前|我刚才",user_text):
                # Keep the user's own words, never promote invented assistant details to evidence.
                reported = [str(m["content"]) for m in working_context if m.get("role")=="user"]
                if reported:
                    user_text = "此前我说过：" + "；".join(reported) + "\n当前问题：" + user_text
            else:
                messages.extend(working_context)

            if not image_data_url and not tuned_chat and messages[-1]["role"] == "user":
                recent = []
                while messages[-1]["role"] == "user":
                    recent.append(messages.pop()["content"])
                user_text = "此前我问：" + "；".join(reversed(recent)) + "\n当前问题：" + user_text
            if image_data_url:
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": image_data_url}},
                            {"type": "text", "text": user_text},
                        ],
                    }
                )
            else:
                messages.append({"role": "user", "content": user_text})

            create_kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "temperature": 0.25 if (enable_tools and not image_data_url) else 0.72,
            }
            guard_short = False
            if tuned_chat:
                cue = voice_cue(original_question)
                guard_short = (cue in {"玩笑","倾听","求建议"} and not user_text.startswith(OPENING)
                               and not re.search(r"怎么做|怎么办|帮我|如何|危险|安全|紧急|救|疲劳|犯困|刹车|开车|想死|自杀|自残|伤害|不想活", user_text))
                temperature = 0.68 if user_text.startswith(OPENING) else 0.55
                if cue == "倾听":
                    temperature = 0.48
                if cue == "解释" and not user_text.startswith(OPENING):
                    temperature = 0.25
                create_kwargs.update(temperature=temperature, top_p=0.85, presence_penalty=0.1, max_tokens=192)
            if _should_disable_reasoning(model) and model not in self._no_reasoning_param_models:
                create_kwargs["reasoning_effort"] = "none"
            allowed = select_tools(original_question) if enable_tools and not image_data_url else []
            if allowed:
                create_kwargs["tools"] = allowed
            if executed is None:
                executed = set()

            requested = time.monotonic()
            first_text = True
            stream = stream_chat(
                client, create_kwargs, task="vision" if image_data_url else "chat", route=route,
                base_url=base_url, timeout=timeout_sec, no_reasoning_models=self._no_reasoning_param_models,
            )
            await cleanup.enter_async_context(aclosing(stream))
            buf = ""
            emotion_dispatched = False
            first_clause_yielded = False
            tool_calls_acc: dict[int, dict[str, str]] = {}

            async for chunk in stream:
                delta = chunk.choices[0].delta

                if getattr(delta, "tool_calls", None):
                    for tc in delta.tool_calls:
                        tc_id = getattr(tc, "id", None) or ""
                        key = tc.index if tc.index is not None else 0
                        if tc_id and key in tool_calls_acc and tool_calls_acc[key]["id"] and tool_calls_acc[key]["id"] != tc_id:
                            key = max(tool_calls_acc.keys()) + 1
                        entry = tool_calls_acc.setdefault(key, {"id": tc_id, "name": "", "args": ""})
                        if tc_id and not entry["id"]:
                            entry["id"] = tc_id
                        if tc.function and tc.function.name:
                            entry["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            entry["args"] += tc.function.arguments
                    continue

                token = delta.content or ""
                if not token:
                    continue
                if first_text:
                    logger.info("llm_first_text provider=%s elapsed_ms=%d", provider_tag,
                                (time.monotonic() - requested) * 1000)
                    first_text = False
                buf += token

                plain = bool(buf.strip()) and not buf.lstrip().startswith(("[", "<", "【"))
                if not emotion_dispatched and (plain or "]" in buf or len(buf) > 16):
                    emo, buf = extract_emotion_and_clean(buf)
                    if guard_short:
                        emo = "happy" if cue == "玩笑" else "care"
                    emotion_dispatched = True
                    if on_emotion:
                        await on_emotion(emo, provider_tag)

                if guard_short:
                    if cue != "求建议" and len(buf.strip()) >= 8 and re.search(r"[。？！!?]$", buf):
                        break
                    continue
                if emotion_dispatched:
                    ready, buf = split_speech_buffer(buf, first=not first_clause_yielded)
                    for sentence in ready:
                        first_clause_yielded = True
                        yield sentence

            if tool_calls_acc:
                tool_results = []
                recalled_photo_url: str | None = None
                validated = []
                for tc in tool_calls_acc.values():
                    schema = next((s["function"] for s in allowed if s["function"]["name"] == tc["name"]), None)
                    try:
                        args = json.loads(tc["args"] or "{}")
                    except ValueError:
                        args = None
                    if not valid_args(schema, args):
                        yield "这次没确认好操作和参数，请再说具体一点。"
                        return
                    validated.append((tc, (tc["name"], json.dumps(args, sort_keys=True))))
                for tc, key in validated:
                    if key in executed:
                        continue
                    executed.add(key)
                    res = await self._execute_l1_tool(tc["name"], tc["args"], blackboard)
                    if isinstance(res, dict) and tc["name"] == "recall_timeline_moment":
                        # 提取时间轴存档照片给支持多模态的模型直接重看，同时避免超长 base64 塞进纯文本 JSON
                        clean_moments = []
                        for mom in res.get("moments") or []:
                            m_copy = dict(mom)
                            p_url = str(m_copy.pop("photo_data_url", "") or "")
                            if p_url and not recalled_photo_url:
                                recalled_photo_url = p_url
                            clean_moments.append(m_copy)
                        res = {**res, "moments": clean_moments}
                    tool_results.append(f"[{tc['name']}返回]: {json.dumps(res, ensure_ascii=False)}")
                # 工具执行可能已切换人物形象、音色、性格或动态路线，立即重建最新人设 System Prompt 让新状态当场生效！
                refreshed_sys_prompt = sys_prompt_rebuilder() if sys_prompt_rebuilder else sys_prompt
                followup = (
                    f"车主刚才说：{user_text}\n"
                    f"根据以下真实返回回答，失败或未确认不得声称已成功：\n"
                    + "\n".join(tool_results)
                    + "\n请直接以当前生效的最新角色身份与性格口吻，用1~3句自然鲜活的口语回应车主（不要暴露JSON或函数名）："
                )
                can_attach_recalled_img = bool(
                    recalled_photo_url
                    and (
                        (
                            "127.0.0.1" in base_url
                            or "localhost" in base_url
                            or "host.docker.internal" in base_url
                            or ":11434" in base_url
                        )
                        or (self.llm_router.resolve_cloud_endpoint("chat", "L1") and self.llm_router.resolve_cloud_endpoint("chat", "L1").supports_vision)
                    )
                )
                async for s in self._stream_openai_compatible(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    sys_prompt=refreshed_sys_prompt,
                    working_context=working_context,
                    user_text=followup,
                    blackboard=blackboard,
                    image_data_url=recalled_photo_url if can_attach_recalled_img else None,
                    provider_tag=provider_tag,
                    route=route,
                    on_emotion=on_emotion,
                    enable_tools=False,
                    first_token_timeout=timeout_sec,
                ):
                    yield s
                return

            if buf.strip():
                if not emotion_dispatched:
                    emo, buf = extract_emotion_and_clean(buf)
                    if on_emotion:
                        await on_emotion(emo, provider_tag)
                clean_tail = clean_for_speech(buf)
                if clean_tail:
                    if guard_short:
                        previous=[m["content"] for m in working_context if m.get("role")=="assistant"][-5:]
                        clean_tail=check_short_reply(original_question,clean_tail,previous)
                    yield clean_tail

    async def _execute_l1_tool(self, name: str, raw_args: str, blackboard: WorldStateBlackboard) -> Any:
        try:
            args = json.loads(raw_args) if raw_args else {}
        except Exception:
            args = {}

        if name == "search_ahead_places" and blackboard.gps_unavailable:
            return {"source": "stale_gps", "note": "等待定位，无法确认前方地点"}
        if name == "search_ahead_places":
            cat = str(args.get("category", "all"))
            max_km = float(args.get("max_km", 80))
            offline_items = self.roadbook.search_ahead_places(
                blackboard.lat,
                blackboard.lng,
                category=cat,
                max_km=max_km,
                nearby_only=bool(blackboard.temporary_stop),
            )
            kw_map = {"gas_92": "加油站", "hospital": "医院", "oxygen_hotel": "酒店"}
            kw = str(args.get("keyword") or kw_map.get(cat, "")).strip()
            amap_pois: list[dict[str, Any]] = []
            if kw and self.network_tier == "L1" and self.cfg.event_places_online and self.cfg.amap_web_key:
                try:
                    amap_res = await self.roadbook.query_amap_weather_or_poi(
                        "poi", kw, blackboard.lat, blackboard.lng, radius_m=int(min(50, max_km) * 1000)
                    )
                    amap_pois = amap_res.get("pois") or []
                except Exception:
                    amap_pois = []
            if blackboard.is_cruise_mode or blackboard.temporary_stop:
                return {"amap_nearby_pois": amap_pois, "local_nearby": offline_items[:5],
                        "note": "仅为附近地点与直线距离，方向、车程和可达性未知。"}
            return {"amap_nearby_pois": amap_pois, "g318_roadbook_ahead": offline_items[:5]}

        if name == "query_live_weather_and_location":
            target_city = str(args.get("target_city") or "").strip()
            action = "weather" if (target_city and target_city not in ("当前", "这里", "本地", "附近")) else "regeo"
            if action == "regeo" and blackboard.gps_unavailable:
                return {"source": "stale_gps", "current_street_address": "", "note": "定位过期，无法确认当前位置"}
            if action == "regeo" and (blackboard.network_tier != "L1" or not self.cfg.event_places_online):
                return {"current_street_address": blackboard.current_address or blackboard.current_place,
                        "live_weather": blackboard.local_weather, "source": "local_or_cached"}
            try:
                res = await self.roadbook.query_amap_weather_or_poi(
                    action, target_city, blackboard.lat, blackboard.lng, online=blackboard.network_tier != "L3"
                )
                return {
                    "current_street_address": res.get("formatted_address") or "",
                    "live_weather": res.get("weather_live"),
                    "source": res.get("source"),
                }
            except Exception as exc:
                return {"source": "offline_fallback", "error": str(exc)}
        if name == "remember_companion_fact":
            self.recall_engine.upsert_companion_memory(
                category=str(args.get("category", "user_preference")),
                mem_key=str(args.get("mem_key", f"fact_{int(time.time())}")),
                content=str(args.get("content", "")),
                origin_day=blackboard.trip_day,
            )
            return {"remembered": True}
        if name == "toggle_quiet_mode":
            mins = int(args.get("duration_minutes", 30))
            if self.on_quiet_mode:
                self.on_quiet_mode(mins)
            return {"quiet_minutes": mins}
        if self.on_cockpit_tool:
            return await self.on_cockpit_tool(name, args)
        return {"ok": True}

    def _build_resilient_companion_fallback(
        self,
        user_text: str,
        blackboard: WorldStateBlackboard,
        memory_bundle: dict[str, Any],
        media_snapshots: list[dict[str, Any]] | None,
        det_facts: str,
        moss_mode: bool = False,
    ) -> tuple[str, list[str]]:
        """零依赖旅伴兜底核：即便断网且未开 Ollama，也能融合跨天记忆、专属梗与当前海拔鲜活对答。"""
        nearest = blackboard.nearest_milestone or {}
        ahead = blackboard.ahead_milestones[0] if blackboard.ahead_milestones else nearest
        alt = int(blackboard.altitude_m)
        jokes = memory_bundle.get("inside_jokes") or []
        joke_tail = f"咱们的{jokes[0]['content'][:22]}今天状态依旧拉满！" if jokes else ""

        if (not moss_mode and not media_snapshots and not det_facts and blackboard.cognitive_load == "low"
                and voice_cue(user_text) == "倾听" and not should_mount_cockpit_tools(user_text)
                and not re.search("危险|安全|紧急|救|疲劳|犯困|刹车|开车|想死|自杀|自残|伤害|不想活", user_text)):
            return "care", ["嗯，我在听。"]
        if blackboard.gps_source == "waiting":
            return "calm", ["正在等待真实定位，暂时无法确认当前位置。"]
        if blackboard.off_route or blackboard.gps_unavailable:
            if not blackboard.gps_fix_fresh:
                return "calm", ["定位信号已经中断，暂时无法确认当前路段。"]
            return "calm", ["当前坐标在规划路线外，离线路书无法确认这里的道路和前方情况。"]

        if moss_mode:
            risk = ahead.get("winter_ice_risk", "low")
            emo = "warn" if risk in ("high", "extreme") else "calm"
            tip = ahead.get("driving_tips", "路面附着力处于安全包线内，请维持巡航车距。")
            if media_snapshots:
                slots_str = "、".join(m["camera_slot"] for m in media_snapshots)
                return (
                    "calm",
                    [
                        f"MOSS光学阵列已完成{slots_str}视角采样，实时海拔{alt}米坐标已封存至Day{blackboard.trip_day}航行黑匣子。",
                        f"当前位于{blackboard.current_section}，前方{ahead.get('direct_dist_km', 5)}公里抵达{ahead.get('name', '下一航路点')}。",
                    ],
                )
            return (
                emo,
                [
                    f"外部通信链路受限，MOSS已切换至本地离线领航协议：当前位于{blackboard.current_section}，实时海拔{alt}米。",
                    f"距离前方{ahead.get('name', '下一航路点')}还有{ahead.get('direct_dist_km', 5)}公里，{tip}",
                ],
            )

        if media_snapshots:
            slots_str = "、".join(m["camera_slot"] for m in media_snapshots)
            return (
                "excited",
                [
                    f"帮你把{slots_str}视角的画面连同海拔{alt}米坐标一块钉进Day{blackboard.trip_day}手账胶囊啦！",
                    f"咱们正开在{blackboard.current_section}，前面{ahead.get('direct_dist_km', 3)}公里就是{ahead.get('name', '观景台')}。",
                ],
            )

        recalled = memory_bundle.get("recalled_capsules") or []
        if recalled and any(k in user_text for k in ("昨天", "前天", "之前", "记得", "回忆")):
            rc = recalled[0]
            return (
                "happy",
                [
                    f"当然记得！Day{rc['trip_day']}咱们在{rc['nearest_milestone']}海拔{rc['altitude_m']}米那会儿，你可是记过「{rc['user_raw_text'][:32]}」呢。",
                    f"一转眼今天都Day{blackboard.trip_day}开到{blackboard.current_section}啦！{joke_tail}".strip(),
                ],
            )

        if det_facts:
            first_fact = det_facts.splitlines()[0].lstrip("- ")
            return (
                "care",
                [
                    f"咱现在海拔{alt}米，{first_fact[:68]}",
                    f"前面{ahead.get('direct_dist_km', 5)}公里到{ahead.get('name', '下一节点')}，稳住节奏咱不急！",
                ],
            )

        risk = ahead.get("winter_ice_risk", "low")
        emo = "warn" if risk in ("high", "extreme") else "happy"
        return (
            emo,
            [
                f"Day{blackboard.trip_day}咱们正巡航在{blackboard.current_section}，实时海拔{alt}米！",
                f"前方{ahead.get('direct_dist_km', 5)}公里就是{ahead.get('name', '前方路段')}，{ahead.get('driving_tips', '视野开阔，随时跟我唠两句~')}",
            ],
        )
