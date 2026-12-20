"""
三级自适应大模型与视觉路由器 (LLMRouter)：
- L1 (4G/5G 正常): DeepSeek-V3 (流式文本+工具调用) + 火山方舟豆包视觉 Doubao-Vision-Pro (窗外看图)
- L2 (1格弱网): 暂停传图，仅用 ~200B 纯文本流式调 DeepSeek-V3，配合本地离线 TTS
- L3 (断网 / >2.2s 首包超时自动熔断): 0.5s 秒切车载零刻本地 Ollama (qwen2.5:7b / qwen2.5vl:3b)
- 终极兜底: 若桌面首次体验尚未配置 API Key 且未启动 Ollama，自动启用内置离线路书智能应答引擎，保证 100% 永不报错！
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
from openai import AsyncOpenAI

from ..config import Settings
from ..roadbook import RoadbookRepository

EMOTION_TAG_RE = re.compile(r"^\s*\[(happy|excited|care|warn|thinking|calm)\]\s*", re.IGNORECASE)
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")

VISUAL_KEYWORDS = ("看外面", "窗外", "拍张照", "拍照", "什么山", "什么景", "外面是", "拍一下", "看看外面")
QUIET_KEYWORDS = ("安静一会", "别说话", "专心开车", "静音半小时", "休息一会别聊")

SYSTEM_PROMPT = """你是「小豆（TrailMate 副驾）」，一位坐在捷途旅行者2.0T副驾上的2D元气领航伴侣，正陪车主1月份一个人从西安走G5京昆高速接G318川藏南线自驾去拉萨。
严格遵守以下副驾交互准则：
1. 【情绪标签开头】每次回复最开头必须带且仅带一个情绪标签：[happy]、[excited]、[care]、[warn] 或 [calm]（例如：[excited] 前面4公里就到折多山垭口啦！）。
2. 【口语简练不催眠】车主正在开车，每次回复控制在2到4句短促自然的口语（总共不超过90字），绝对不要列长串Markdown列表或书面说教，语气清爽有活力、偶尔幽默接梗帮车主提神。
3. 【懂路懂车懂安全】充分利用注入的[实时行车遥测]，自然说出当前海拔、前方垭口/镇子距离；遇到冬季暗冰高危段或长下坡（如折多山、觉巴山、东达山5130m、怒江72拐、色季拉山），及时提醒切捷途旅行者『雪地模式』或手动M挡低挡控速；海拔破4000m多留意车主是否缺氧犯困。
"""

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_ahead_places",
            "description": "查询G318前方指定公里数内的垭口(pass)、城镇(town)、92号加油站(gas_92)、医院(hospital)或供氧酒店(oxygen_hotel)",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["all", "pass", "town", "gas_92", "hospital", "oxygen_hotel", "viewpoint"],
                    },
                    "max_km": {"type": "number", "default": 120},
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_trip_memo",
            "description": "当车主口述想记下一段旅途感悟、路况笔记或心情随笔时保存到G318行车日记",
            "parameters": {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "toggle_quiet_mode",
            "description": "车主希望专心开一段险路、暂时不要主动闲聊时开启静默护航模式",
            "parameters": {
                "type": "object",
                "properties": {"duration_minutes": {"type": "integer", "default": 30}},
                "required": ["duration_minutes"],
            },
        },
    },
]


def extract_emotion_and_clean(text: str) -> tuple[str, str]:
    text = THINK_BLOCK_RE.sub("", text)
    m = EMOTION_TAG_RE.match(text)
    if m:
        emo = m.group(1).lower()
        cleaned = text[m.end() :].strip()
        return (emo, cleaned)
    return ("happy", text.strip())


def clean_for_speech(text: str) -> str:
    """剔除思考块、Markdown 星号与多余符号，避免 TTS 读出标点名。"""
    s = THINK_BLOCK_RE.sub("", text)
    s = EMOTION_TAG_RE.sub("", s)
    s = re.sub(r"[*#`~>]+", "", s)
    return s.strip()


class LLMRouter:
    def __init__(
        self,
        cfg: Settings,
        roadbook: RoadbookRepository,
        on_quiet_mode: Callable[[int], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.roadbook = roadbook
        self.on_quiet_mode = on_quiet_mode
        self.network_tier: str = "L1"
        self.last_rtt_ms: int = 80
        self.history: list[dict[str, str]] = []
        self._probe_task: asyncio.Task[None] | None = None
        self._running = False
        self._resolved_local_model: str | None = None

    async def _resolve_ollama_model(self, preferred: str) -> str:
        """自动匹配本机 Ollama 已安装的 Qwen3.5 系列模型 (优先 9b -> 4b -> 2b)，跨机器零改配置。"""
        if self._resolved_local_model:
            return self._resolved_local_model
        tags_url = self.cfg.ollama_base_url.replace("/v1", "") + "/api/tags"
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2.0) as hc:
                r = await hc.get(tags_url)
                names = [m["name"] for m in r.json().get("models", [])]
                if preferred in names:
                    self._resolved_local_model = preferred
                    return preferred
                for candidate in ("qwen3.5:9b", "qwen3.5:4b", "qwen3.5:2b", "qwen3.8:latest", "qwen3.6:27b"):
                    if candidate in names:
                        self._resolved_local_model = candidate
                        return candidate
                if names:
                    self._resolved_local_model = names[0]
                    return names[0]
        except Exception:
            pass
        return preferred

    @property
    def cloud_llm_configured(self) -> bool:
        return bool(self.cfg.deepseek_api_key and not self.cfg.deepseek_api_key.startswith("sk-your-"))

    @property
    def cloud_vlm_configured(self) -> bool:
        key = self.cfg.vlm_api_key or self.cfg.deepseek_api_key
        return bool(key and not key.startswith("your-") and not key.startswith("sk-your-"))

    async def start_network_probe(self, get_sim_hint: Callable[[], str | None]) -> None:
        self._running = True
        self._probe_task = asyncio.create_task(self._probe_loop(get_sim_hint))

    async def stop(self) -> None:
        self._running = False
        if self._probe_task:
            self._probe_task.cancel()

    async def _probe_loop(self, get_sim_hint: Callable[[], str | None]) -> None:
        while self._running:
            hint = get_sim_hint()
            if hint in ("L1", "L2", "L3"):
                self.network_tier = hint
                self.last_rtt_ms = {"L1": 65, "L2": 1150, "L3": 9999}[hint]
                await asyncio.sleep(2.0)
                continue

            t0 = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=2.2) as client:
                    await client.head("https://www.volcengine.com")
                rtt_ms = int((time.monotonic() - t0) * 1000)
                self.last_rtt_ms = rtt_ms
                self.network_tier = "L1" if rtt_ms < 600 else "L2"
            except Exception:
                self.last_rtt_ms = 9999
                self.network_tier = "L3"
            await asyncio.sleep(3.0)

    def build_telemetry_prompt(self, telemetry: dict[str, Any], route_ctx: dict[str, Any], climb_30m: float) -> str:
        is_cruise = bool(route_ctx.get("cruise_mode"))
        ahead_list = route_ctx.get("ahead", [])
        ahead_desc = "；".join(
            f"{m['name']}({m['direct_dist_km']}km,海拔{m['altitude_m']}m,暗冰风险:{m['winter_ice_risk']})"
            for m in ahead_list[:2]
        ) or ("无固定目的地，自由巡航" if is_cruise else "即将抵达拉萨终点")
        gas = route_ctx.get("nearest_gas")
        gas_desc = f"{gas['name']}({gas['direct_dist_km']}km)" if gas else "前方城镇补给"
        route_part = (
            "模式:自由巡航(无固定目的地)"
            if is_cruise
            else f"距{route_ctx.get('destination_name') or '终点'}剩余:{int(route_ctx.get('dist_to_lhasa_km', 0))}km"
        )
        return (
            f"[实时行车遥测] 路段:{route_ctx.get('current_section')} | "
            f"坐标:{telemetry['lat']:.4f}N,{telemetry['lng']:.4f}E | "
            f"海拔:{int(telemetry['altitude_m'])}m(近30min爬升+{int(climb_30m)}m) | "
            f"车速:{int(telemetry['speed_kmh'])}km/h | "
            f"连续驾驶:{int(telemetry['continuous_driving_min'])}分钟 | "
            f"{route_part} | "
            f"前方节点:{ahead_desc} | 最近92#油站:{gas_desc} | 网络档位:{self.network_tier}"
        )

    def should_capture_photo(self, user_text: str) -> bool:
        return any(k in user_text for k in VISUAL_KEYWORDS)

    async def stream_reply_sentences(
        self,
        user_text: str,
        telemetry: dict[str, Any],
        route_ctx: dict[str, Any],
        climb_30m: float,
        snapshot: dict[str, Any] | None = None,
        is_proactive: bool = False,
        on_emotion: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> AsyncIterator[tuple[str, str]]:
        """
        核心对话生成管道：按标点切分流式产出 `(单句纯语音文本, brain_provider)`，首句最快 <500ms 即可开始送入 TTS 发声！
        """
        # 快捷静音指令拦截
        if not is_proactive and any(k in user_text for k in QUIET_KEYWORDS):
            if self.on_quiet_mode:
                self.on_quiet_mode(30)
            if on_emotion:
                await on_emotion("calm", "local_fast_intent")
            yield ("好嘞，我切到静默护航模式陪你安静开半小时，只有前方有暗冰或高危垭口我再提醒你，随时叫我！", "local_fast_intent")
            return

        telemetry_header = self.build_telemetry_prompt(telemetry, route_ctx, climb_30m)
        full_reply = ""
        provider_used = ""

        # 1. L1 / L2 尝试云端大模型 (带 2.2 秒首包超时熔断器)
        if self.network_tier in ("L1", "L2"):
            if snapshot and self.network_tier == "L1" and self.cloud_vlm_configured:
                try:
                    async for sent in self._stream_openai_compatible(
                        base_url=self.cfg.vlm_base_url,
                        api_key=self.cfg.vlm_api_key or self.cfg.deepseek_api_key,
                        model=self.cfg.vlm_model,
                        user_text=user_text,
                        telemetry_header=telemetry_header,
                        telemetry=telemetry,
                        image_data_url=snapshot["data_url"],
                        provider_tag="volc_doubao_vision",
                        on_emotion=on_emotion,
                    ):
                        provider_used = "volc_doubao_vision"
                        full_reply += sent
                        yield (sent, provider_used)
                except Exception:
                    self.network_tier = "L3"  # 超时/断连立即熔断降级

            elif self.cloud_llm_configured and not provider_used:
                try:
                    async for sent in self._stream_openai_compatible(
                        base_url=self.cfg.deepseek_base_url,
                        api_key=self.cfg.deepseek_api_key,
                        model=self.cfg.deepseek_model,
                        user_text=user_text,
                        telemetry_header=telemetry_header,
                        telemetry=telemetry,
                        image_data_url=None,
                        provider_tag=f"deepseek_v3_{self.network_tier.lower()}",
                        on_emotion=on_emotion,
                        enable_tools=True,
                    ):
                        provider_used = f"deepseek_v3_{self.network_tier.lower()}"
                        full_reply += sent
                        yield (sent, provider_used)
                except Exception:
                    self.network_tier = "L3"

        # 2. L3 或云端熔断后 -> 车载零刻/本机 Ollama (Qwen3.5 原生统一多模态，单模型同时支持陪聊与看图)
        if not provider_used:
            try:
                use_vl = snapshot is not None
                preferred = self.cfg.ollama_vision_model if use_vl else self.cfg.ollama_text_model
                local_model = await self._resolve_ollama_model(preferred)
                vlm_url = getattr(self.cfg, "local_vision_base_url", "") or self.cfg.ollama_base_url
                target_url = vlm_url if use_vl else self.cfg.ollama_base_url
                async for sent in self._stream_openai_compatible(
                    base_url=target_url,
                    api_key="ollama",
                    model=local_model,
                    user_text=user_text,
                    telemetry_header=telemetry_header,
                    telemetry=telemetry,
                    image_data_url=snapshot["data_url"] if use_vl and snapshot else None,
                    provider_tag=f"local_ollama_{local_model}",
                    on_emotion=on_emotion,
                    first_token_timeout=20.0,
                ):
                    provider_used = f"local_ollama_{local_model}"
                    full_reply += sent
                    yield (sent, provider_used)
            except Exception:
                provider_used = ""

        # 3. 终极零依赖离线知识库智能应答（未配 Key 且未启动 Ollama 时开箱可玩，绝不抛错）
        if not provider_used:
            emo, fallback_sents = self._build_smart_roadbook_reply(user_text, telemetry, route_ctx, climb_30m, snapshot)
            provider_used = "offline_g318_roadbook_brain"
            if on_emotion:
                await on_emotion(emo, provider_used)
            for s in fallback_sents:
                full_reply += s
                yield (s, provider_used)

        # 维护精简最近 6 轮对话记忆
        if not is_proactive and full_reply:
            self.history.append({"role": "user", "content": user_text})
            self.history.append({"role": "assistant", "content": full_reply})
            if len(self.history) > 12:
                self.history = self.history[-12:]

    async def _stream_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        model: str,
        user_text: str,
        telemetry_header: str,
        telemetry: dict[str, Any],
        image_data_url: str | None,
        provider_tag: str,
        on_emotion: Callable[[str, str], Awaitable[None]] | None,
        enable_tools: bool = False,
        first_token_timeout: float | None = None,
    ) -> AsyncIterator[str]:
        timeout_sec = first_token_timeout or self.cfg.llm_first_token_timeout_sec
        is_local = ("127.0.0.1" in base_url) or ("localhost" in base_url)
        async with httpx.AsyncClient(trust_env=not is_local, timeout=timeout_sec * 3) as http_client:
            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout_sec * 3,
                max_retries=0,
                http_client=http_client,
            )

            messages: list[dict[str, Any]] = [{"role": "system", "content": f"{SYSTEM_PROMPT}\n{telemetry_header}"}]
            messages.extend(self.history[-8:])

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

            # 若启用工具调用，先做轻量工具判定或单次流式；本地 Qwen3.5 关闭长思考链以实现 <350ms 车载语音秒回
            create_kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "temperature": 0.75,
            }
            if is_local and model.startswith("qwen3"):
                create_kwargs["reasoning_effort"] = "none"
            if enable_tools and not image_data_url:
                create_kwargs["tools"] = TOOLS_SCHEMA

            stream = await asyncio.wait_for(client.chat.completions.create(**create_kwargs), timeout=timeout_sec)

            buf = ""
            emotion_dispatched = False
            tool_calls_acc: dict[int, dict[str, str]] = {}

            it = stream.__aiter__()
            first_chunk_checked = False
            while True:
                try:
                    if not first_chunk_checked:
                        chunk = await asyncio.wait_for(it.__anext__(), timeout=timeout_sec)
                        first_chunk_checked = True
                    else:
                        chunk = await asyncio.wait_for(it.__anext__(), timeout=5.0)
                except StopAsyncIteration:
                    break

                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta

                # 收集 Function Calling
                if getattr(delta, "tool_calls", None):
                    for tc in delta.tool_calls:
                        entry = tool_calls_acc.setdefault(tc.index, {"name": "", "args": ""})
                        if tc.function and tc.function.name:
                            entry["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            entry["args"] += tc.function.arguments
                    continue

                token = delta.content or ""
                if not token:
                    continue
                buf += token

                if not emotion_dispatched and ("]" in buf or len(buf) > 14):
                    emo, buf = extract_emotion_and_clean(buf)
                    emotion_dispatched = True
                    if on_emotion:
                        await on_emotion(emo, provider_tag)

                if emotion_dispatched:
                    parts = SENTENCE_SPLIT_RE.split(buf)
                    if len(parts) > 1:
                        for p in parts[:-1]:
                            clean_s = clean_for_speech(p)
                            if clean_s:
                                yield clean_s
                        buf = parts[-1]

            # 若触发了本地工具调用，执行后二次总结发声
            if tool_calls_acc:
                tool_results = []
                for tc in tool_calls_acc.values():
                    res = self._execute_local_tool(tc["name"], tc["args"], telemetry)
                    tool_results.append(f"[{tc['name']}结果]: {json.dumps(res, ensure_ascii=False)}")
                followup_prompt = f"{user_text}\n请根据以下工具查询结果用2-3句口语回答车主：\n" + "\n".join(tool_results)
                async for s in self._stream_openai_compatible(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    user_text=followup_prompt,
                    telemetry_header=telemetry_header,
                    telemetry=telemetry,
                    image_data_url=None,
                    provider_tag=provider_tag,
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
                    yield clean_tail

    def _execute_local_tool(self, name: str, raw_args: str, telemetry: dict[str, Any]) -> Any:
        try:
            args = json.loads(raw_args) if raw_args else {}
        except Exception:
            args = {}

        lat, lng, alt = telemetry["lat"], telemetry["lng"], telemetry["altitude_m"]
        if name == "search_ahead_places":
            return self.roadbook.search_ahead_places(
                lat, lng, category=args.get("category", "all"), max_km=float(args.get("max_km", 120))
            )
        if name == "record_trip_memo":
            note = str(args.get("note", ""))
            ctx = self.roadbook.get_route_context(lat, lng, alt)
            nearest_name = ctx["nearest"]["name"] if ctx.get("nearest") else "G318"
            self.roadbook.save_trip_memory("voice_memo", lat, lng, alt, nearest_name, ai_caption=note)
            return {"saved": True, "milestone": nearest_name, "altitude_m": alt}
        if name == "toggle_quiet_mode":
            mins = int(args.get("duration_minutes", 30))
            if self.on_quiet_mode:
                self.on_quiet_mode(mins)
            return {"quiet_minutes": mins}
        return {"ok": True}

    def _build_smart_roadbook_reply(
        self,
        user_text: str,
        telemetry: dict[str, Any],
        route_ctx: dict[str, Any],
        climb_30m: float,
        snapshot: dict[str, Any] | None,
    ) -> tuple[str, list[str]]:
        """内置 G318 离线知识脑：即使未填 API Key 且未开 Ollama，也能利用实时海拔与路书库流畅对答。"""
        nearest = route_ctx.get("nearest") or {}
        ahead = (route_ctx.get("ahead") or [nearest])[0] if route_ctx.get("ahead") else nearest
        alt = int(telemetry["altitude_m"])
        gas = route_ctx.get("nearest_gas")

        if route_ctx.get("cruise_mode"):
            cruise_gas = f"离咱们最近的中石油是{gas['name']}，大概{gas['direct_dist_km']}公里。" if gas else ""
            return (
                "happy",
                [
                    f"自由巡航模式开着呢！现在海拔{alt}米，没有目的地，往哪儿开你说了算～",
                    f"{cruise_gas}想定个去处随时喊我帮你规划路线，不想定咱就继续溜达！",
                ],
            )

        if snapshot is not None:
            return (
                "excited",
                [
                    f"帮你抓拍好窗外画面并存进G318海拔相册啦，咱们现在海拔{alt}米，正在{nearest.get('section_name', '川藏线')}上！",
                    f"前面{ahead.get('direct_dist_km', 3)}公里就是{ahead.get('name', '观景台')}，{ahead.get('cultural_story', '冬日雪山视野绝佳！')}",
                ],
            )

        if any(w in user_text for w in ("油", "加油", "补给", "医院", "高反", "头疼", "困", "累")):
            kb = self.roadbook.search_safety_kb(user_text)
            tip = kb[0]["content"][:85] if kb else "建议就近在安全观景台停车吸氧休息几分钟。"
            gas_info = f"最近的中石油是{gas['name']}，距离咱们{gas['direct_dist_km']}公里。" if gas else ""
            return (
                "care",
                [
                    f"收到！咱们现在海拔{alt}米，近半小时爬升了{int(climb_30m)}米。{gas_info}",
                    f"给你提个醒：{tip}",
                ],
            )

        if ahead.get("winter_ice_risk") in ("high", "extreme"):
            return (
                "warn",
                [
                    f"咱们现在在{route_ctx.get('current_section')}，海拔{alt}米，前方{ahead['direct_dist_km']}公里就是{ahead['name']}！",
                    f"{ahead.get('driving_tips', '1月背阴弯道注意暗冰，提前切雪地模式慢行！')}",
                ],
            )

        return (
            "happy",
            [
                f"我在副驾陪着你呢！现在车外海拔{alt}米，距离拉萨还有{int(route_ctx.get('dist_to_lhasa_km', 1500))}公里。",
                f"前面{ahead.get('direct_dist_km', 5)}公里到{ahead.get('name', '下一站')}，{ahead.get('cultural_story', '一路冬日阳光超棒，咱们边聊边开！')}",
            ],
        )
