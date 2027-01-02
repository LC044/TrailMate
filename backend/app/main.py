"""
TrailMate Agent 2.0 车载边缘主控网关 (FastAPI + 全双工 WebSocket 音画/遥测/记忆协同总线)。
单端口 (:8000) 统一承载：
- 世界状态黑板 (WorldStateBlackboard) + 盘山弯道负荷感知；
- 四层跨天时空记忆库 (L0 sentence_ack 打断对齐 / L1 原味碎碎念多视角胶囊 / L2 每日编年史 / L3 共同梗库)；
- 快慢双脑协同 (System 1 鲜活旅伴人格垫词并发 + System 2 后台提炼与有网囤粮) + P0/P1/P2 注意力仲裁器；
- 编译后的零外部 CDN 副驾 MatePad Pro 10.8" OLED 暗黑防眩光 HUD。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import mimetypes
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

# 修复 Windows 注册表默认将 .mjs 识别为 text/plain 导致浏览器拒绝加载 ONNX Runtime Web ES Module 的问题
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/wasm", ".wasm")

from fastapi import FastAPI, File, Form, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .power import CabinPower, StandbyGate
from .audio import LocalASRVADService
from .audio.dialogue import VoiceRequests, addressed, repair, resume_requested
from .audio.speculation import ReplyDraft, casual, loopback
from .auth import AccessGateMiddleware, access_password_enabled, is_ws_authorized
from .auth import router as auth_router
from .blackboard import WorldStateBlackboard
from .diagnostics import build_preflight_report
from .brain import (
    AttentionGatekeeper,
    CompanionProfileStore,
    FastBrain,
    LLMRouterManager,
    ManeuverAndVisionScout,
    PriorityTier,
    SlowBrain,
    build_instant_filler,
    classify_turn_intent,
    resolve_identity,
)
from .brain.companion import TripCompanion
from .brain.cognition_demo import replay_cognition
from .sensors.phone_imu import PhoneImu
from .brain.drive_events import DriveEvents, archive as archive_drive, day_summary
from .brain.expression import STATES, STYLES, custom_command, expression_command
from .brain.playback import Playback
from .brain.gatekeeper import event_position
from .brain.initiative import PROFILES
from .brain.parking import ParkingStateManager
from .roadbook.surroundings import Surroundings
from .roadbook.daily_drives import DailyDrives
from .roadbook.temporary_stop import TemporaryStop
from .brain.cockpit_tools import AVATAR_CATALOG, PERSONALITY_CATALOG, direct_gesture
from .config import ROOT_DIR, settings
from .agent.api import agent_router
from .agent.dialogue import delegate
from .brain.dispatch import direct_reply
from .agent.supervisor import Supervisor
from .database import migrate_database
from .llm_usage import usage_report
from .mcp_g318 import create_g318_mcp_server
from .memory import (
    CapsuleService,
    MemoryRecallEngine,
    TimelineService,
    WorkingMemory,
    ensure_trip,
    get_or_set_trip_day,
)
from .roadbook import (
    BlackboxArchiver,
    ExpenseAndRangeService,
    RoadbookRepository,
    TimelapseReelAndImportService,
    TripManager,
)
from .sensors import SIM_SCENARIOS, CameraRigService, GPSService
from .tts import TTSRouter


class ChatRequest(BaseModel):
    text: str
    capture_photo: bool = False
    camera_slots: list[str] | None = None


class GPSModeRequest(BaseModel):
    mode: Literal["real", "simulation", "auto"]


def load_gps_mode() -> str:
    try:
        path = settings.trips_dir / "gps_mode.json"
        mode = json.loads(path.read_text(encoding="utf-8"))["mode"]
    except FileNotFoundError:
        mode = settings.gps_mode
    except (OSError, ValueError, KeyError, TypeError):
        return "real"
    return mode if mode in ("real", "simulation", "auto") else "real"


class SimControlRequest(BaseModel):
    scenario: str = "zheduoshan"
    speed_multiplier: float = 8.0
    forced_network_tier: str | None = None
    sync_default_day: bool = False


class AdvanceDayRequest(BaseModel):
    target_day: int | None = None
    scenario: str | None = None


class QuietModeRequest(BaseModel):
    minutes: int = 30


class ProactiveDemoRequest(BaseModel):
    kind: str = "silence_icebreak"


class CameraSnapRequest(BaseModel):
    slots: list[str] | None = None


class CameraSelectRequest(BaseModel):
    slot: str = "front"
    source: str = "mock"


class VoicePresetRequest(BaseModel):
    preset: str | None = None
    avatar_id: str | None = None
    personality: str | None = None
    auto_moss_hazard: bool | None = None
    preview: bool = False


class VoiceprintToggleRequest(BaseModel):
    enabled: bool


class WakewordConfigRequest(BaseModel):
    enabled: bool | None = None
    follow_avatar: bool | None = None
    custom_keywords: list[str] | str | None = None
    awake_window_sec: float | None = None
    sensitivity: str | None = None
    action: str | None = None  # "wake" | "standby" | None


class TTSLexiconRequest(BaseModel):
    entries: dict[str, str]
    preview: bool = False
    preview_text: str = ""


class ASRVocabUpdateRequest(BaseModel):
    raw_text: str = ""
    hotwords: list[str] | None = None
    replacements: dict[str, str] | None = None
    auto_route_hotwords: bool | None = None


class ASRVocabTestRequest(BaseModel):
    text: str


class LLMTestRequest(BaseModel):
    slot: str = "chat"
    draft_slot: dict[str, Any] | None = None
    draft_slots: dict[str, Any] | None = None
    draft_connections: list[dict[str, Any]] | None = None


class LLMConnectionQueryRequest(BaseModel):
    conn_id: str = ""
    draft_conn: dict[str, Any] | None = None
    model: str = ""


class TTSTestRequest(BaseModel):
    text: str = "你好呀，当前语音合成引擎已就绪，随时准备出发！"
    draft_tts: dict[str, Any] | None = None


class AmapTestRequest(BaseModel):
    amap_web_key: str = ""
    city: str = "康定市"


class TripCreateRequest(BaseModel):
    trip_title: str = ""
    origin_name: str = ""
    destination_name: str = ""
    vehicle_name: str = "我的自驾座驾"
    template_id: str = ""
    started_date: str | None = None
    custom_persona_prompt: str = ""
    custom_guide_doc: str = ""
    route_mode: str = ""


class TripSwitchRequest(BaseModel):
    trip_id: str


class TripTemplateRequest(BaseModel):
    template_id: str


class TripResetRequest(BaseModel):
    started_date: str | None = None
    clear_companion_facts: bool = False


class CapsulePatchRequest(BaseModel):
    user_raw_text: str | None = None
    nearest_milestone: str | None = None
    tags: str | None = None


class CustomTriggerCreateRequest(BaseModel):
    trigger_kind: str = "delay_minutes"
    remind_message: str
    delay_minutes: float = 15.0
    clock_hhmm: str = ""
    target_place: str = ""
    radius_km: float = 15.0
    altitude_threshold_m: float = 0.0
    altitude_direction: str = "above"


class ScoutDemoRequest(BaseModel):
    kind: str = "slow_car"


class SimVideoSourceRequest(BaseModel):
    slot: str = "front"
    video_path: str = ""
    speed_multiplier: float = 1.0
    start_sec: float = 0.0
    loop: bool = True
    reset_scout_memory: bool = True


class ExpenseCreateRequest(BaseModel):
    category: str = "other"
    amount_cny: float = 0.0
    title: str = ""
    note: str = ""
    trip_day: int | None = None
    remaining_range_km: float | None = None


class RangeUpdateRequest(BaseModel):
    remaining_range_km: float
    full_range_km: float | None = None


class TimelapseSynthesizeRequest(BaseModel):
    trip_day: int | None = None
    fps: int = 10


# Only speech without a dedicated timeline writer needs an additional anchor.
SPOKEN_EVENTS = {
    **{kind: profile[0] for kind, profile in PROFILES.items()
       if kind not in ("morning_departure_brief", "drive_note", "scout_periodic_discovery")},
    "geofence_p0_safety": "险段预警", "altitude_p1_care": "高海拔关怀",
    "fatigue_p1_rest": "疲劳提醒", "ahead_weather_alert": "前方天气预警",
    "parking_alarm": "休息闹钟", "scout_slow_lead_vehicle": "跟车提醒",
    "road_radio": "旅途电台",
}


class TrailMateOrchestrator:
    def __init__(self) -> None:
        migrate_database(settings.db_path)
        self.trip_manager = TripManager(settings.db_path, settings.trips_dir, amap_key=settings.amap_web_key)
        self.archiver = BlackboxArchiver(settings.db_path, settings.trips_dir)
        self.active_trip_id = self.trip_manager.get_active_trip_id(settings.trip_id)
        initial_day = ensure_trip(settings.db_path, self.active_trip_id)
        self._cached_trip_profile = self.trip_manager.get_trip_profile(self.active_trip_id)

        self.roadbook = RoadbookRepository(
            settings.db_path,
            amap_key=settings.amap_web_key,
            active_trip_id=self.active_trip_id,
        )
        self.trip_manager.corridor_prefetch.roadbook = self.roadbook
        self.roadbook.sync_trip_mode(
            self._cached_trip_profile["trip_id"],
            self._cached_trip_profile["route_mode"],
            self._cached_trip_profile["destination_name"],
        )
        self.blackboard = WorldStateBlackboard(
            trip_id=self.active_trip_id,
            trip_day=initial_day,
            destination_name=self._cached_trip_profile["destination_name"],
        )
        self.working_memory = WorkingMemory(settings.db_path, self.active_trip_id)
        self.capsules = CapsuleService(settings.db_path, self.active_trip_id, settings.journals_dir)
        self.recall = MemoryRecallEngine(settings.db_path, self.active_trip_id)
        self.drive_events = DriveEvents()
        self.phone_imu = PhoneImu()
        self.timeline = TimelineService(settings.db_path, self.active_trip_id)
        self.surroundings = Surroundings(self.roadbook)
        self.temporary = TemporaryStop(self.roadbook, self.active_trip_id)
        self.drives = DailyDrives(self.timeline)
        self.ledger = ExpenseAndRangeService(settings.db_path)
        self.media_studio = TimelapseReelAndImportService(settings.db_path, settings.trips_dir)

        self.gps = GPSService(
            mode=load_gps_mode(),
            run_mode=settings.run_mode,
            serial_port=settings.gps_serial_port,
            baudrate=settings.gps_baudrate,
            initial_day=initial_day,
        )
        self.camera_rig = CameraRigService(
            trips_dir=settings.trips_dir,
            slot_mapping=settings.parsed_camera_slots(),
            run_mode=settings.run_mode,
        )
        self.tts = TTSRouter(
            volc_appid=settings.volc_tts_appid,
            volc_access_token=settings.volc_tts_access_token,
            volc_cluster=settings.volc_tts_cluster,
            volc_voice_type=settings.volc_tts_voice_type,
            custom_remote_tts_url=settings.custom_remote_tts_url,
            sherpa_tts_dir=settings.sherpa_tts_model_dir,
            voice_preset=settings.edge_tts_voice_preset,
            lexicon_path=settings.tts_lexicon_path,
        )
        self.asr_vad = LocalASRVADService(
            model_dir=settings.sherpa_asr_model_dir,
            silero_vad_path=settings.silero_vad_model_path,
            ten_vad_path=settings.ten_vad_model_path,
            gtcrn_path=settings.gtcrn_denoiser_model_path,
            speaker_model_path=settings.speaker_embedding_model_path,
            voiceprint_store_path=settings.voiceprint_path,
            kws_model_dir=settings.sherpa_kws_model_dir,
            wakeword_store_path=settings.wakeword_config_path,
            asr_vocab_path=settings.asr_vocab_path,
            mic_device_name=settings.mic_device_name,
            run_mode=settings.run_mode,
        )
        self.gatekeeper = AttentionGatekeeper(
            cfg=settings,
            blackboard=self.blackboard,
            roadbook=self.roadbook,
            recall_engine=self.recall,
            on_dispatch=self._handle_proactive_dispatch,
            timeline_service=self.timeline,
            ledger_service=self.ledger,
            is_moss_fn=self.is_moss_active,
        )
        self.gatekeeper.gps_events_enabled = True
        self.gatekeeper.proactivity_level = self._cached_trip_profile["proactivity_level"]
        self._playback: Playback | None = None
        self._dispatching = False
        self.companion = TripCompanion(
            settings.db_path, self.active_trip_id, relationship_enabled=settings.companion_relationship_enabled,
            musing_persona=self._musing_persona if settings.companion_musing_enabled else None,
        )
        self.companion.returns.agent_enabled = settings.slow_agent_mode=="active" and "topic_plan" in settings.slow_agent_tasks
        self.gatekeeper.companion = self.companion
        self.parking = ParkingStateManager(settings, self.companion, self.timeline, self.gatekeeper)
        self.llm_router = LLMRouterManager(settings)
        self.fast_brain = FastBrain(
            cfg=settings,
            roadbook=self.roadbook,
            recall_engine=self.recall,
            on_quiet_mode=self.gatekeeper.set_quiet_mode,
            on_cockpit_tool=self.handle_cockpit_tool,
            llm_router=self.llm_router,
        )
        self.slow_brain = SlowBrain(
            cfg=settings,
            blackboard=self.blackboard,
            roadbook=self.roadbook,
            working_memory=self.working_memory,
            capsule_service=self.capsules,
            recall_engine=self.recall,
            resolve_local_model=self.fast_brain.ensure_local_ollama,
            llm_router=self.llm_router,
        )
        self.gatekeeper.cognition = self.slow_brain.bind_companion(self.companion)
        self.gatekeeper.cognition_busy = lambda: self.trailmate_status != "idle" or self._playback is not None
        self.slow_brain.dialogue_busy = self.gatekeeper.cognition_busy
        self.slow_brain.can_prepare_chat = lambda: (
            self.gatekeeper.proactivity_level != "quiet_guard" and not self.gatekeeper.quiet_listeners
            and not self.gatekeeper.chat_hold(time.monotonic())
            and not self.gatekeeper.receiving_speech(time.monotonic()) and not self.parking.suppress_chat
            and not self.companion.radio and not self.companion.game and not self.is_moss_active()
        )
        self.vision_scout = ManeuverAndVisionScout(
            cfg=settings,
            blackboard=self.blackboard,
            camera_rig=self.camera_rig,
            llm_router=self.llm_router,
            timeline_service=self.timeline,
            resolve_local_model=self.fast_brain.ensure_local_ollama,
            on_proactive_speak=self._handle_scout_dispatch,
            is_busy_fn=lambda: self.trailmate_status != "idle" or self._playback is not None,
            gatekeeper=self.gatekeeper,
            on_visual_snapshot=self._handle_scout_snapshot,
            on_silent_save=self._sync_scout_memory,
            on_scene=self._queue_live_scene,
            on_glance=self._silent_glance,
            is_moss_fn=self.is_moss_active,
        )

        # 挂载标准 MCP Server 实例 (支持 Open-LLM-VTuber / 外部 MCP 客户端与进程内双模复用)
        self.mcp_server = create_g318_mcp_server(self)

        # 绑定端侧语音生命周期：t=0ms 开口锁帧 + >250ms 毫秒级打断 + 唤醒应答 + 说完转字
        self.asr_vad.on_speech_onset = self.handle_speech_onset
        self.asr_vad.on_barge_in = self.user_interrupt
        self._recording_clients: set[str] = set()
        self._recognizing = 0
        self.gatekeeper.input_busy = lambda: bool(self._recording_clients) or self._recognizing > 0 or self.asr_vad.mic_active
        self.asr_vad.on_utterance = self._handle_mic_utterance
        self.asr_vad.on_wake_event = self._handle_wake_event

        self.clients: set[WebSocket] = set()
        self.trailmate_status: str = "idle"
        # 伴侣身份档案全局持久化（助手名字 / 对主驾称呼 / 形象 / 性格 / 险段自动 MOSS），重启不丢
        self.companion_store = CompanionProfileStore(self.companion_profile_path)
        _cprof = self.companion_store.get()
        self.active_avatar_id: str = str(_cprof.get("avatar_id") or "mao_pro")
        self.companion_personality: str = str(_cprof.get("personality") or "lively_cute")
        self.expression_until = 0.0
        self.choosing_mao = False
        self.expression = _cprof["expression"]
        self.auto_moss_hazard: bool = bool(_cprof.get("auto_moss_hazard", False))
        self._explicit_voice_set_in_turn: bool = False
        self._active_http_port: int = 8000
        self._startup_check_announced: bool = False
        self.latest_snapshot: dict[str, Any] | None = None
        self.latest_recall_badge: dict[str, Any] | None = None
        self.voice_requests = VoiceRequests()
        self.preview_requests = VoiceRequests()
        self._draft: ReplyDraft | None = None
        self.follow_up_until = 0.0
        self.resume_until = 0.0
        self.resume_lines: list[str] = []
        self._speak_task: asyncio.Task[None] | None = None
        self._telemetry_task: asyncio.Task[None] | None = None
        self._started: bool = False
        self._background: set[asyncio.Task] = set()
        self._log_counter = 0

        self._load_persisted_engine_settings()
        self.tts.set_voice_preset(_cprof["voice_preset"])
        if self.expression in STATES:
            preset = STATES[self.expression]
            self.active_avatar_id = "mao_pro" if _cprof["mao_expression"] else preset.avatar
            self.companion_personality = preset.personality
            self.tts.set_voice_preset(preset.voice)
        self._sync_companion_runtime()
        self._sync_blackboard()

    @property
    def engine_settings_path(self) -> Path:
        return settings.trips_dir / "engine_settings.json"

    @property
    def companion_profile_path(self) -> Path:
        return settings.trips_dir / "companion_profile.json"

    def get_companion_identity(self, force_moss: bool = False) -> dict[str, Any]:
        """全系统唯一的伴侣身份视图（助手名 / 对主驾称呼 / 自称方式 / 唤醒词 / MOSS 状态）。"""
        profile = self.companion_store.get()
        identity = resolve_identity(
            profile,
            avatar_id=self.active_avatar_id,
            personality=self.companion_personality,
            voice_preset=str(getattr(self.tts, "voice_preset", "") or ""),
            force_moss=force_moss,
        )

        identity["expression"] = self.expression
        identity["mao_expression"] = profile["mao_expression"]
        preset = STATES.get(self.expression)
        identity["expression_label"] = preset.label if preset else ""
        identity["expression_emotion"] = preset.emotion if preset else ""
        return identity

    async def switch_expression(self, key: str, mao: bool | None = None) -> str:
        if key != "auto" and key not in STATES:
            return ""
        self.expression_until = 0.0
        was_mao = self.companion_store.get()["mao_expression"]
        if mao is None:
            mao = was_mao
        if key == self.expression and (key == "auto" or mao == was_mao):
            await self.broadcast({"type": "expression_picker_close"})
            return "已经是当前表情了。"
        if self.expression == "auto":
            self._persist_companion_state()
        state = STATES.get(key)
        base = self.companion_store.get()
        self.active_avatar_id = ("mao_pro" if mao else state.avatar) if state else base["avatar_id"]
        self.companion_personality = state.personality if state else base["personality"]
        self.tts.set_voice_preset(state.voice if state else base["voice_preset"])
        self.expression = key
        self.companion_store.update({"expression": key, "mao_expression": mao})
        await self._broadcast_appearance()
        return state.line if state else "已恢复自动表情。"

    async def _broadcast_appearance(self) -> None:
        identity = self._sync_companion_runtime()
        await self.broadcast({
            "type": "cockpit_control", "avatar_id": self.active_avatar_id,
            "avatar_label": AVATAR_CATALOG[self.active_avatar_id]["name"],
            "voice_preset": self.tts.voice_preset, "personality": self.companion_personality,
            "companion_identity": identity, "wakeword": self.asr_vad.wakeword.get_status(),
        })

    async def _appearance_command(self, text: str) -> str | None:
        name = self.get_companion_identity().get("assistant_name", "")
        star = text.strip().startswith("星瞳")
        choosing = time.monotonic() < self.expression_until
        key = expression_command(text, "星瞳" if star else name, choosing=choosing)
        self.expression_until = 0.0
        if key == "choose":
            if self.blackboard.cognitive_load == "high":
                return "等路况轻松些再选吧。"
            self.choosing_mao = star or (self.expression == "auto" and self.active_avatar_id == "mao_pro")
            self.expression_until = time.monotonic() + 20
            await self.broadcast({"type": "expression_picker"})
            return "有" + "、".join(item.label for item in STATES.values()) + "，选哪一个？"
        if key:
            return await self.switch_expression(key, True if star or (choosing and self.choosing_mao) else None)
        selected = custom_command(text, name, AVATAR_CATALOG, PERSONALITY_CATALOG)
        if not selected:
            return None
        avatar = selected.get("avatar", self.active_avatar_id)
        if avatar == "moss_core" and "avatar" not in selected:
            avatar = "mao_pro"
        meta = AVATAR_CATALOG[avatar]
        voice = selected.get("voice", self.tts.voice_preset)
        personality = selected.get("personality", self.companion_personality)
        if "voice" not in selected and ("avatar" in selected or voice == "moss"):
            voice = meta["recommended_voice"]
        if selected.get("personality") == "buddy" and "voice" not in selected:
            voice = "yunxi"
        if "personality" not in selected and personality == "moss_scifi":
            personality = "calm_veteran" if meta["gender"] == "male" else "lively_cute"
        if avatar == "moss_core" or personality == "moss_scifi":
            voice, personality = "moss", "moss_scifi"
        self.active_avatar_id = avatar
        self.tts.set_voice_preset(voice)
        self.companion_personality = personality
        self._persist_companion_state()
        await self._broadcast_appearance()
        return "好，已经换好了。"

    def _persist_companion_state(self) -> None:
        """把当前形象 / 性格 / 险段自动 MOSS 状态回写 companion_profile.json。"""
        self.expression = "auto"
        self.companion_store.update(
            {
                "expression": "auto",
                "voice_preset": self.tts.voice_preset,
                "avatar_id": self.active_avatar_id,
                "personality": self.companion_personality,
                "auto_moss_hazard": bool(self.auto_moss_hazard),
            }
        )

    def _sync_companion_runtime(self) -> dict[str, Any]:
        """身份相关的热更新总入口（无需重启）：
        唤醒词 KWS 重编译 + ASR 纠偏词库重索引 + 手账命令头/署名刷新。"""
        ident = self.get_companion_identity()
        custom_name = str(ident.get("custom_assistant_name") or "")
        self.asr_vad.wakeword.sync_avatar_context(
            self.active_avatar_id,
            force_moss=bool(ident.get("moss_mode")),
            custom_name=custom_name,
        )
        self.asr_vad.vocab.sync_companion_terms(custom_name)
        self.capsules.set_assistant_name(str(ident.get("assistant_name") or "小豆"))
        return ident

    @staticmethod
    def _mask_api_secret(raw: str) -> str:
        s = (raw or "").strip()
        if not s or s.startswith("your-"):
            return ""
        return ("****" + s[-2:]) if len(s) <= 8 else f"{s[:4]}****{s[-4:]}"

    def _load_persisted_engine_settings(self) -> None:
        p = self.engine_settings_path
        if not p.is_file():
            return
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
            if isinstance(saved.get("asr"), dict):
                self.asr_vad.apply_engine_settings(saved["asr"])
            if isinstance(saved.get("tts"), dict):
                self.tts.apply_engine_settings(saved["tts"])
            ext = saved.get("external_apis")
            if isinstance(ext, dict):
                self.roadbook.weather = self.roadbook.weather.updated(ext)
            if isinstance(ext, dict) and "amap_web_key" in ext:
                k = str(ext.get("amap_web_key") or "").strip()
                settings.amap_web_key = k
                self.trip_manager.amap_key = k
                self.roadbook.amap_key = k
        except Exception:
            pass

    def _save_persisted_engine_settings(self) -> None:
        payload = {
            "asr": {
                "preferred_precision": self.asr_vad.preferred_asr_precision,
                "preferred_vad_engine": self.asr_vad.preferred_vad_engine,
                "enable_gtcrn_denoiser": self.asr_vad.enable_gtcrn_denoiser,
                "enable_echo_shield": self.asr_vad.enable_echo_shield,
            },
            "tts": {
                "preferred_engine": self.tts.preferred_engine,
                "preferred_offline_model": self.tts.preferred_offline_model,
                "voice_preset": self.tts.voice_preset,
                "edge_timeout_sec": self.tts.edge_timeout_sec,
                "custom_remote_tts_url": self.tts.custom_remote_tts_url,
                "volc_appid": self.tts.volc_appid,
                "volc_access_token": self.tts.volc_access_token,
                "volc_cluster": self.tts.volc_cluster,
                "volc_voice_type": self.tts.volc_voice_type,
            },
            "external_apis": {
                **self.roadbook.weather.options(),
                "amap_web_key": settings.amap_web_key,
            },
        }
        try:
            self.engine_settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.engine_settings_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get_engines_public_dict(self) -> dict[str, Any]:
        amap_k = (settings.amap_web_key or "").strip()
        has_amap = bool(amap_k and not amap_k.startswith("your-"))
        return {
            "asr": self.asr_vad.get_engine_config_dict(),
            "tts": self.tts.get_engine_config_dict(),
            "external_apis": {
                **self.roadbook.weather.options(public=True),
                "has_amap_key": has_amap,
                "amap_key_masked": self._mask_api_secret(amap_k),
            },
        }

    def update_engines_from_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return self.get_engines_public_dict()
        ext = payload.get("external_apis")
        if isinstance(ext, dict):
            try:
                weather = self.roadbook.weather.updated(ext)
            except (ValueError, TypeError, AttributeError):
                return {"error": "请检查天气优先级与和风 API Host（应以 .qweatherapi.com 结尾）"}
        if isinstance(payload.get("asr"), dict):
            self.asr_vad.apply_engine_settings(payload["asr"])
        if isinstance(payload.get("tts"), dict):
            self.tts.apply_engine_settings(payload["tts"])
        if isinstance(ext, dict):
            self.roadbook.weather = weather
            if ext.get("clear_amap_key") is True:
                settings.amap_web_key = ""
                self.trip_manager.amap_key = ""
                self.roadbook.amap_key = ""
            elif "amap_web_key" in ext:
                new_k = str(ext.get("amap_web_key") or "").strip()
                if new_k and "****" not in new_k:
                    settings.amap_web_key = new_k
                    self.trip_manager.amap_key = new_k
                    self.roadbook.amap_key = new_k
        self._save_persisted_engine_settings()
        return self.get_engines_public_dict()

    def spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        self._startup_check_announced = False
        self.trailmate_status = "idle"
        await self.gps.start()
        await self.camera_rig.start()
        await self.fast_brain.start_network_probe(self.gps.get_network_hint)
        await self.asr_vad.start_mic_listener()
        self._sync_wakeword_avatar_context()
        self.spawn(self.tts.ensure_local_cosyvoice_service(ROOT_DIR))
        self.spawn(self.tts.probe_edge_availability())
        self._refresh_trip_profile_cache()
        self._sync_blackboard()
        self.spawn(self.trip_manager.compute_and_cache_driving_route(self.active_trip_id))
        await self.maybe_auto_rollover_calendar_day()
        await self.slow_brain.start()
        await self.gatekeeper.start()
        self._telemetry_task = self.spawn(self._telemetry_broadcast_loop())
        self.spawn(self._event_places_loop())
        self.spawn(self._daily_memory_loop())
        self.spawn(self._surroundings_loop())
        if self is agent_service.host:
            agent_service.start()

    async def _daily_memory_loop(self):
        refresh = 0
        while self._started:
            parking = self.parking
            key = parking.memory_key()
            if key != parking.daily_key or time.monotonic() >= refresh:
                try:
                    daily = await asyncio.to_thread(parking.read_memory, key)
                    if parking is self.parking and parking.memory_key() == key:
                        parking.daily, parking.daily_key = daily, key
                        refresh = time.monotonic() + 30
                except Exception as exc:
                    logging.getLogger(__name__).debug("Daily overview deferred (%s)", type(exc).__name__)
            await asyncio.sleep(2)

    async def _surroundings_loop(self):
        while self._started:
            bb = self.blackboard
            if bb.gps_fix_fresh and not bb.gps_unavailable:
                try:
                    await self.surroundings.refresh(
                        (self.active_trip_id, bb.gps_source), (bb.lat, bb.lng), bb.speed_kmh,
                        settings.event_places_online and bb.network_tier == "L1")
                except Exception as exc:
                    logging.getLogger(__name__).debug("Surroundings deferred (%s)", type(exc).__name__)
            await asyncio.sleep(2)

    async def _event_places_loop(self):
        places = self.surroundings.places
        while self._started:
            trip, parking = self.active_trip_id, self.parking
            try:
                online = settings.event_places_online and self.blackboard.network_tier == "L1"
                changes = await places.resolve(trip, online)
                if changes and parking is self.parking and trip == self.active_trip_id:
                    parking.update_places(changes)
                    await self.broadcast({"type": "event_places", "trip_id": trip,
                                          "changes": changes, "spot": parking.state.last_spot})
            except Exception as exc:
                logging.getLogger(__name__).warning("Event place update deferred (%s)", type(exc).__name__)
            await asyncio.sleep(2)

    async def shutdown(self) -> None:
        self.discard_draft()
        if not self._started:
            return
        self._started = False
        errors = []
        if self is agent_service.host:
            await agent_service.stop()
        try:
            self.parking.save(True)
            self.drives.flush(True)
        except Exception as exc:
            errors.append(exc)
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        results = await asyncio.gather(
            self.gatekeeper.stop(), self.slow_brain.stop(), self.asr_vad.stop(),
            self.camera_rig.stop(), self.gps.stop(), self.fast_brain.stop(),
            asyncio.to_thread(self.tts.stop_managed_cosyvoice),
            return_exceptions=True,
        )
        errors.extend(result for result in results if isinstance(result, Exception))
        if errors:
            raise ExceptionGroup("Cabin shutdown failed", errors)

    def _sync_gps_active_route(self, activate: bool = False) -> dict[str, Any]:
        """将当前激活旅程的里程碑与规划折线同步编译进桌面仿真器 `active_route` 剧本。"""
        prof = self._cached_trip_profile
        if prof["route_mode"] == "cruise":
            nodes: list[dict[str, Any]] = []
        elif prof["route_mode"] == "custom":
            nodes = prof["custom_milestones"]
        else:
            from .memory import connect_memory_db

            with connect_memory_db(settings.db_path) as conn:
                try:
                    nodes = [dict(r) for r in conn.execute("SELECT * FROM milestones ORDER BY route_order ASC").fetchall()]
                except Exception:
                    nodes = []
        if hasattr(self, "asr_vad"):
            self.asr_vad.vocab.sync_route_context_terms(
                [str(n.get("name") or "") for n in nodes],
                str(prof.get("vehicle_name") or ""),
            )
        geom = (
            {"polyline": []}
            if prof["route_mode"] == "cruise"
            else self.trip_manager.get_cached_route_geometry(self.active_trip_id, fallback_nodes=nodes)
        )
        return self.gps.sync_active_route(
            trip_title=str(prof.get("trip_title") or ""),
            route_nodes=nodes,
            polyline=geom.get("polyline") or [],
            activate=activate,
        )

    def _refresh_trip_profile_cache(self) -> dict[str, Any]:
        prof = self.trip_manager.get_trip_profile(self.active_trip_id)
        self._cached_trip_profile = prof
        self.gatekeeper.proactivity_level = prof["proactivity_level"]
        self.blackboard.destination_name = prof["destination_name"]
        self.blackboard.is_cruise_mode = prof.get("route_mode") == "cruise"
        self.roadbook.sync_trip_mode(prof["trip_id"], prof["route_mode"], prof["destination_name"])
        self._sync_gps_active_route(activate=False)
        return prof

    def reset_companion(self):
        self.discard_draft()
        if self._speak_task and not self._speak_task.done():
            self._speak_task.cancel()
        self._playback = None
        self.working_memory.interrupt_active_turn()
        self.resume_lines = []
        self.expression_until = self.follow_up_until = self.resume_until = 0.0
        self.gatekeeper.reset_session()
        self.vision_scout.reset_session_state()
        self.gps.mock_parked = False
        self.blackboard._load_estimator.reset()
        self.companion = TripCompanion(
            settings.db_path, self.active_trip_id, relationship_enabled=settings.companion_relationship_enabled,
            musing_persona=self._musing_persona if settings.companion_musing_enabled else None,
        )
        self.companion.returns.agent_enabled = settings.slow_agent_mode=="active" and "topic_plan" in settings.slow_agent_tasks
        self.gatekeeper.companion = self.companion
        self.gatekeeper.cognition = self.slow_brain.bind_companion(self.companion)
        self.parking = ParkingStateManager(settings, self.companion, self.timeline, self.gatekeeper)

    def switch_active_trip_context(self, new_trip_id: str) -> dict[str, Any]:
        self.parking.save(True)
        self.drives.flush(True)
        clean_tid = self.trip_manager.set_active_trip_id(new_trip_id)
        self.active_trip_id = clean_tid
        self.reset_companion()
        self.roadbook.active_trip_id = clean_tid
        self.blackboard.trip_id = clean_tid
        self.working_memory.trip_id = clean_tid
        self.working_memory.restore_recent_from_db()
        self.capsules.trip_id = clean_tid
        self.recall.trip_id = clean_tid
        self.timeline.trip_id = clean_tid
        self.drives = DailyDrives(self.timeline)
        self.temporary = TemporaryStop(self.roadbook, clean_tid)
        prof = self._refresh_trip_profile_cache()
        self.blackboard.trip_day = int(prof["current_day"])
        self.gps.set_trip_day(int(prof["current_day"]))
        self._sync_blackboard()
        return prof

    async def maybe_auto_rollover_calendar_day(self, today_override: str | None = None) -> dict[str, Any] | None:
        expected_day = self.trip_manager.check_calendar_rollover_needed(self.active_trip_id, today_override=today_override)
        if expected_day is None:
            return None
        res = await self.advance_trip_day(target_day=expected_day)
        if res.get("error") or self._cached_trip_profile["is_cruise_mode"]:
            return res
        loc_nm = (
            self.blackboard.nearest_milestone["name"]
            if self.blackboard.nearest_milestone
            else self.blackboard.current_section
        )
        self.timeline.record_event(
            trip_day=expected_day,
            event_type="departure",
            title=f"🌅 自然日自动跨入 Day {expected_day}",
            summary=f"已自动结算昨日编年史并切入 Day {expected_day}",
            location_name=loc_nm,
            lat=self.blackboard.lat,
            lng=self.blackboard.lng,
            altitude_m=self.blackboard.altitude_m,
            speed_kmh=self.blackboard.speed_kmh,
        )
        self._refresh_trip_profile_cache()
        return res

    def _sync_blackboard(self) -> dict[str, Any]:
        self.gps.state.continuous_driving_min = round(self.parking.state.drive / 60, 1)
        tel = self.gps.hud_telemetry()
        if tel["gps_fix_fresh"]:
            simulated_day = tel["gps_source"] == "mock_g318" and tel.get("scenario_name") == "highway"
            point = (tel["lat"], tel["lng"])
            query = self.roadbook.cruise_context if self.temporary.target else self.roadbook.get_route_context
            route_ctx = query(*point, tel["altitude_m"], now_hhmm="10:30" if simulated_day else None)
            route_ctx["temporary_stop"] = self.temporary.view(point)
            self.surroundings.apply((self.active_trip_id, tel["gps_source"]), point, route_ctx, tel["speed_kmh"])
            if route_ctx.get("current_section") == "自由巡航":
                route_ctx["current_section"] = "沿途 · 地名待确认"
            climb_30m = self.roadbook.get_altitude_climb_30m(
                tel["altitude_m"], trip_id=self.active_trip_id, is_simulated=tel["simulated"],
            )
        else:
            route_ctx = {
                "current_section": "等待真实定位" if tel["gps_source"] == "waiting" else "定位已过期",
                "dist_to_lhasa_km": None, "nearest": None, "ahead": [], "nearest_gas": None,
                "nearest_charger": None, "nearest_hospital": None, "nearest_oxygen_hotel": None,
                "off_route": False, "off_route_hint": "", "no_photo_zone": self.blackboard.no_photo_zone, "daylight_window": {},
                "cruise_mode": self.roadbook.route_mode == "cruise",
                "temporary_stop": {"name": self.temporary.target["name"]} if self.temporary.target else None,
            }
            climb_30m = 0.0
        frames = self.camera_rig.recent_scout_frames()
        if tel["gps_source"] != "mock_g318":
            hardware = self.camera_rig.hud_camera_status()["live"]
            frames = {key: frame for key, frame in frames.items() if key in hardware}
        self.blackboard.live_views = tuple(frames)
        self.blackboard.update_from_sensors(
            telemetry=tel,
            route_ctx=route_ctx,
            climb_30m=climb_30m,
            network_tier=self.fast_brain.network_tier,
            rtt_ms=self.fast_brain.last_rtt_ms,
            quiet_remaining_min=self.gatekeeper.quiet_remaining_min,
            last_user_active_mono=self.gatekeeper.last_user_active_mono,
            available_cameras=self.camera_rig.available_slots,
            prefetched_brief="" if not tel["gps_fix_fresh"] or route_ctx.get("off_route") else self.recall.get_active_prefetch_brief(route_ctx.get("ahead") or []),
        )
        if getattr(self, "_started", False):
            self._observe_drive(tel, frames)
        return route_ctx

    def imu_scope(self):
        return (self.active_trip_id, self.blackboard.trip_day, self.gps.state.gps_source,
                self.gps.state.phone_device)

    def _observe_drive(self, tel, frames):
        fix = self.gps.motion_fix
        if not fix or not tel["gps_fix_fresh"] or not 0 <= time.monotonic() - fix[0] <= 5:
            return
        bb = self.blackboard
        scope = (self.active_trip_id, bb.trip_day, bb.gps_source, tel.get("phone_device"), tel.get("scenario_name"))
        observed, speed, heading = fix
        if (tel.get("gps_accuracy_m") or 0) > 60:
            speed = None
        if speed is None:
            self.gatekeeper.drive_note = None
        events = self.drive_events.sample(scope, observed, speed, heading, bb.altitude_m, bb.altitude_source,
                                          bb.driving.label == "反复走停")
        if not events:
            return
        if not tel.get("simulated"):
            events = [self.phone_imu.confirm(e, observed, self.imu_scope()) for e in events]
        for event in events:
            self.gatekeeper.observe_drive(event.kind, observed)
        position = dict(location_name=bb.current_section, lat=bb.lat, lng=bb.lng,
                        altitude_m=bb.altitude_m, speed_kmh=bb.speed_kmh, now_mono=observed)
        profile = self._cached_trip_profile
        photo = frames.get("front") if profile["enable_vision_scout"] and not bb.no_photo_zone else None
        self.spawn(self._save_drive(self.active_trip_id, bb.trip_day, events, position,
                                    time.strftime("%Y-%m-%d %H:%M:%S"), self.camera_rig.trips_dir, photo,
                                    float(profile.get("timelapse_min_free_gb", 2.0))))

    async def _save_drive(self, trip, day, *args):
        rows = await asyncio.to_thread(archive_drive, settings.db_path, trip, day, *args)
        if rows and self.active_trip_id == trip and self.blackboard.trip_day == day:
            await self.broadcast({"type": "drive_events", "events": rows})

    async def broadcast(self, payload: dict[str, Any], *, exclude: WebSocket | None = None) -> None:
        if not self.clients:
            return
        if payload.get("type") == "interrupt":
            # A stalled secondary tablet must not delay the playback client.
            clients = [ws for ws in self.clients if ws is not exclude]
            results = await asyncio.gather(
                *(asyncio.wait_for(ws.send_json(payload), timeout=.035) for ws in clients),
                return_exceptions=True,
            )
            for ws, result in zip(clients, results):
                if isinstance(result, BaseException):
                    self.clients.discard(ws)
            return
        stale: list[WebSocket] = []
        for ws in list(self.clients):
            if ws is exclude:
                continue
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.clients.discard(ws)

    def _resolve_next_supply_hint(self) -> tuple[float | None, str]:
        if self.blackboard.nearest_gas and self.blackboard.nearest_gas.get("direct_dist_km") is not None:
            return (
                float(self.blackboard.nearest_gas["direct_dist_km"]),
                str(self.blackboard.nearest_gas.get("name") or "前方加油站"),
            )
        sup_node = next(
            (m for m in self.blackboard.ahead_milestones if m.get("category") in ("supply", "city")),
            None,
        )
        if sup_node and sup_node.get("direct_dist_km") is not None:
            return (float(sup_node["direct_dist_km"]), str(sup_node.get("name") or "前方补给点"))
        return (None, "")

    def get_live_ledger_summary(self, current_driven_km: float | None = None) -> dict[str, Any]:
        sup_km, sup_name = self._resolve_next_supply_hint()
        return self.ledger.get_ledger_and_range_summary(
            trip_id=self.active_trip_id,
            current_driven_km=current_driven_km,
            next_supply_km=sup_km,
            next_supply_name=sup_name,
        )

    def build_hud_state(self, route_ctx=None) -> dict[str, Any]:
        if route_ctx is None:
            route_ctx = self._sync_blackboard()
        tel = self.gps.hud_telemetry()
        tel["drive_motion"] = self.drive_events.hud(time.monotonic()) if tel["gps_fix_fresh"] else None
        prof = self._cached_trip_profile
        range_status = self.get_live_ledger_summary()["range_status"]
        return {
            "type": "telemetry_tick",
            "parking": self.parking.hud(),
            "copilot_status": self.trailmate_status,
            "network_tier": self.fast_brain.network_tier,
            "rtt_ms": self.fast_brain.last_rtt_ms,
            "quiet_remaining_min": self.gatekeeper.quiet_remaining_min,
            "avatar_id": self.active_avatar_id,
            "personality": self.companion_personality,
            "voice_preset": self.tts.voice_preset,
            "auto_moss_hazard": self.auto_moss_hazard,
            "companion_identity": self.get_companion_identity(),
            "trip_profile": {
                "driving_date": time.strftime("%Y-%m-%d"),
                "overnight_stop": self.gatekeeper.cognition.planner.current(self.blackboard) if self.gatekeeper.cognition else "",
                "trip_id": prof["trip_id"],
                "trip_title": prof["trip_title"],
                "origin_name": prof["origin_name"],
                "destination_name": prof["destination_name"],
                "vehicle_name": prof["vehicle_name"],
                "started_date": prof["started_date"],
                "current_day": self.blackboard.trip_day,
                "auto_day_rollover": prof["auto_day_rollover"],
                "route_mode": prof["route_mode"],
                "is_cruise_mode": prof["route_mode"] == "cruise",
                "route_summary": prof["route_summary"],
                "proactivity_level": prof["proactivity_level"],
                "timelapse_interval_sec": prof["timelapse_interval_sec"],
                "timelapse_min_free_gb": prof.get("timelapse_min_free_gb", 2.0),
                "timelapse_skip_dark": prof.get("timelapse_skip_dark", True),
                "timelapse_camera_mode": prof.get("timelapse_camera_mode", "front"),
                "gps_dense_interval_sec": prof["gps_dense_interval_sec"],
                "enable_vision_scout": prof["enable_vision_scout"],
                "archive_dir": prof["archive_dir"],
                "custom_guide_chars": prof["custom_guide_chars"],
                "corridor_pois": prof.get("corridor_pois", {"total_pois": 0, "amap_online_pois": 0, "by_type": {}}),
            },
            "archive_stats": self.archiver.get_archive_stats(
                self.active_trip_id,
                self.blackboard.trip_day,
                prof["archive_dir"],
            ),
            "range_status": range_status,
            "scout_report": self.vision_scout.last_scout_report,
            "video_replay": self.camera_rig.get_video_replay_status(),
            "telemetry": tel,
            "climb_30m": self.blackboard.climb_30m_m,
            "route_context": route_ctx,
            "blackboard": self.blackboard.to_hud_dict(),
            "altitude_history": self.gps.altitude_history[-45:],
            "scenarios": self.gps.get_scenarios_catalog(),
            "preflight": build_preflight_report(self, port=self._active_http_port),
            "voiceprint": self.asr_vad.get_voiceprint_status(),
            "wakeword": self.asr_vad.wakeword.get_status(),
            "capabilities": {
                "volc_doubao_tts": self.tts.volc_configured,
                "cloud_deepseek": self.fast_brain.cloud_llm_configured,
                "cloud_vlm": self.fast_brain.cloud_vlm_configured,
                "local_ollama_qwen35": self.fast_brain.ollama_ready,
                "local_sherpa_asr": self.asr_vad.sherpa_ready,
                "local_sherpa_kws": self.asr_vad.kws_ready,
                "local_silero_vad": self.asr_vad.silero_vad_ready,
                "local_ten_vad": self.asr_vad.ten_vad_ready,
                "local_gtcrn_denoiser": self.asr_vad.gtcrn_ready,
                "local_3dspeaker": self.asr_vad.speaker_verify_ready,
                "local_sherpa_tts": self.tts.sherpa_tts_ready,
                "camera_status": self.camera_rig.hud_camera_status(),
                "live_uvc_cameras": self.camera_rig.live_uvc_slots,
            },
        }

    def build_memory_overview(self) -> dict[str, Any]:
        prof = self._refresh_trip_profile_cache()
        return {
            "trip_id": self.active_trip_id,
            "trip_day": self.blackboard.trip_day,
            "trip_profile": prof,
            "chronicles": self.recall.list_chronicles(),
            "capsules": self.capsules.list_capsules(limit=24),
            "timeline_events": self.timeline.list_events(trip_day=self.blackboard.trip_day, limit=40),
            "custom_triggers": self.gatekeeper.list_custom_triggers(self.active_trip_id, include_fired=False),
            "companion_memories": self.recall.list_companion_memories(),
            "prefetched_brief": self.blackboard.prefetched_brief,
            "archive_stats": self.archiver.get_archive_stats(
                self.active_trip_id,
                self.blackboard.trip_day,
                prof["archive_dir"],
            ),
            "ledger_summary": self.get_live_ledger_summary(),
            "timelapse_videos": self.media_studio.list_videos(self.active_trip_id),
        }

    async def _telemetry_broadcast_loop(self) -> None:
        while True:
            self._log_counter += 1
            if self._log_counter % 15 == 0:
                self._refresh_trip_profile_cache()
            if self._log_counter % 45 == 0:
                await self.maybe_auto_rollover_calendar_day()

            prof = self._cached_trip_profile
            ctx = self._sync_blackboard()
            parking = self.parking
            try:
                parking.degraded = False
                parking.tick(self.blackboard, self.gps.state.gps_source, self.gps.fix_fresh,
                             multiplier=self.gps.driving_clock_scale)
            except Exception:
                parking.degraded = True
                parking.fresh = False
            try:
                if self.temporary.arrived(self.blackboard, accuracy=self.gps.hud_telemetry().get("gps_accuracy_m")):
                    self.finish_temporary("已到达")
                    ctx = self._sync_blackboard()
                self.drives.tick(self.blackboard, parking, time.time())
            except Exception as exc:
                parking.degraded = True
                logging.getLogger(__name__).warning("Drive update deferred (%s)", type(exc).__name__)
            self.gps.state.continuous_driving_min = self.blackboard.continuous_driving_min = round(parking.state.drive / 60, 1)
            tel_dict = self.gps.state.to_dict()
            if self._playback and not self._playback_allowed():
                await self.interrupt_speaking()
                self.trailmate_status = "idle"

            # 1. 高密自适应 GPS 轨迹归档 (弯道1s / 巡航2.5s / 停车3min自动休眠)
            if parking.fresh and self.gps.fix_fresh:
                self.archiver.maybe_log_dense_gps(
                    trip_id=self.active_trip_id,
                    telemetry=tel_dict,
                    network_tier=self.fast_brain.network_tier,
                    dense_interval_sec=float(prof["gps_dense_interval_sec"]),
                )

            # 2. 后台静默延时拍照归档 (0 大模型 Token 消耗)
            nearest_place = (
                self.blackboard.nearest_milestone["name"]
                if self.blackboard.nearest_milestone
                else self.blackboard.current_section
            )
            v = parking.state.visit
            interval = parking.photo_interval(int(prof["timelapse_interval_sec"]), self.blackboard.no_photo_zone)
            try:
                frame = await self.archiver.maybe_capture_timelapse(
                    trip_id=self.active_trip_id,
                    trip_day=self.blackboard.trip_day,
                    camera_rig=self.camera_rig,
                    telemetry=tel_dict,
                    nearest_place=nearest_place,
                    archive_dir_override=str(prof["archive_dir"]),
                    interval_sec=interval if self.gps.fix_fresh else 0,
                    parking_key=f"{parking.trip}/{v.start}" if v and not v.sunset else "",
                    skip_dark_frames=bool(prof.get("timelapse_skip_dark", True)),
                    no_photo_zone=bool(self.blackboard.no_photo_zone),
                    min_free_gb=float(prof.get("timelapse_min_free_gb", 2.0)),
                    camera_mode=str(prof.get("timelapse_camera_mode", "front")),
                )

                if self.parking is not parking:
                    continue
                if v and parking.state.visit is v:
                    parking.photo(frame)
            except Exception:
                parking.degraded = True
            if tel_dict["gps_source"] != self.gps.state.gps_source:
                # A mode switch or a physical fix superseded this in-flight sample.
                continue
            state_msg = self.build_hud_state(ctx)
            # 3. 车速动力学 + 任务 5 后台视觉观察哨联动检测
            self.spawn(
                self.vision_scout.on_telemetry_tick(
                    telemetry=tel_dict,
                    enable_vision_scout=bool(prof["enable_vision_scout"]) and parking.fresh and not v
                    and (tel_dict["gps_source"] == "mock_g318" or "front" in self.blackboard.live_views),
                    proactivity_level=str(prof["proactivity_level"]),
                )
            )

            await self.broadcast(state_msg)
            await asyncio.sleep(1.0)

    async def handle_speech_onset(self) -> dict[str, Any]:
        """主驾开口初帧 (t=0ms)：立即冻结多视角相机画面与此刻海拔经纬度！"""
        self.discard_draft()
        self.gatekeeper.voice_onset()
        self.vision_scout.yield_to_dialogue()
        self.slow_brain.yield_to_dialogue()
        tel = self.gps.state
        nearest_name = (
            self.blackboard.nearest_milestone["name"]
            if self.blackboard.nearest_milestone
            else (self.blackboard.current_section or "当前路段")
        )
        latch = self.camera_rig.latch_on_speech_start(
            lat=tel.lat,
            lng=tel.lng,
            altitude_m=tel.altitude_m,
            heading_deg=tel.heading_deg,
            milestone_name=nearest_name,
        )
        return {
            "latched": True,
            "captured_at": latch.captured_at,
            "altitude_m": latch.altitude_m,
            "slots": list(latch.frames.keys()),
        }

    async def user_interrupt(self):
        self.gatekeeper.voice_onset()
        if self._playback and self._playback.priority == "P2":
            self.gatekeeper.interrupted(time.monotonic())
        return await self.interrupt_speaking()

    async def interrupt_speaking(self) -> dict[str, Any] | None:
        """毫秒级本地打断 (Barge-in)：终止当前生成协程、按 sentence_ack 截断记忆并通知平板静音。"""
        self.discard_draft()
        if self._speak_task and not self._speak_task.done():
            self._speak_task.cancel()
        if not self._playback and self.blackboard.cognitive_load != "high":
            remaining = self.working_memory.unplayed()
            if remaining:
                self.resume_lines = remaining
                self.resume_until = time.monotonic() + 120
        self.asr_vad.clear_tts_playing_window()
        self._playback = None
        pending_writes = []
        trunc_info = self.working_memory.interrupt_active_turn(deferred_writes=pending_writes)
        self.trailmate_status = "listening"
        try:
            await self.broadcast({"type": "interrupt"})
        finally:
            for record in pending_writes:
                await asyncio.to_thread(self.working_memory.persist_assistant_turn, record)
        return trunc_info

    def _musing_persona(self):
        if self.is_moss_active() or self._cached_trip_profile.get("custom_persona_prompt"):
            return None
        return self.companion_personality

    def is_moss_active(self) -> bool:
        """判断当前座舱是否处于 MOSS (550W) 声线/形象/性格或险段自动接管模式。"""
        hazard_moss = getattr(self, "auto_moss_hazard", False) and (
            self.blackboard.persona_stance == "focused_buddy" or self.blackboard.cognitive_load == "high"
        )
        return bool(
            hazard_moss
            or self.tts.voice_preset == "moss"
            or getattr(self, "companion_personality", "") == "moss_scifi"
            or getattr(self, "active_avatar_id", "") == "moss_core"
        )

    def _sync_wakeword_avatar_context(self) -> None:
        ident = self.get_companion_identity()
        self.asr_vad.wakeword.sync_avatar_context(
            self.active_avatar_id,
            force_moss=bool(ident.get("moss_mode")),
            custom_name=str(ident.get("custom_assistant_name") or ""),
        )

    def _build_wake_ack_line(self) -> tuple[str, str]:
        """生成零大模型延迟的角色专属『我在』唤醒短应答与情绪（自定义名字热生效）。"""
        ident = self.get_companion_identity()
        use_moss = bool(ident.get("moss_mode"))
        custom_name = str(ident.get("custom_assistant_name") or "")
        if use_moss:
            moss_name = str(ident.get("assistant_name") or "MOSS")
            return (f"{moss_name}在线，请下达指令。", "calm")
        if custom_name:
            return (f"哎，{custom_name}在呢！", "happy")
        if self.active_avatar_id == "wanko":
            return ("汪！我在呢，请讲！", "happy")
        if self.active_avatar_id == "zhongli":
            return ("我在，请讲。", "calm")
        meta = AVATAR_CATALOG.get(self.active_avatar_id, AVATAR_CATALOG["mao_pro"])
        if meta.get("gender") == "male" or self.tts.voice_preset in ("yunxi", "yunjian"):
            return ("我在，你说！", "happy")
        if self.tts.voice_preset == "xiaoni":
            return ("哎，我在呢，你说嗷！", "happy")
        return ("哎，我在呢！", "happy")

    def _build_sleep_ack_line(self) -> tuple[str, str]:
        ident = self.get_companion_identity()
        if bool(ident.get("moss_mode")):
            moss_name = str(ident.get("assistant_name") or "MOSS")
            return (f"{moss_name}转入静默守候，随时待命。", "calm")
        meta = AVATAR_CATALOG.get(self.active_avatar_id, AVATAR_CATALOG["mao_pro"])
        if meta.get("gender") == "male" or self.tts.voice_preset in ("yunxi", "yunjian"):
            return ("好嘞，有事随时叫我。", "calm")
        return ("好嘞，有需要随时喊我呀~", "calm")

    async def _handle_wake_event(self, res: dict[str, Any]) -> None:
        """处理语音唤醒事件：广播 HUD 唤醒提示音/倒计时胶囊，并在仅喊唤醒词或喊『退下』时秒回短语音。"""
        ww_status = self.asr_vad.wakeword.get_status()
        if res.get("sleep_dismiss"):
            await self.broadcast(
                {
                    "type": "wakeword_event",
                    "event": "standby",
                    "wakeword": ww_status,
                }
            )
            line, emo = self._build_sleep_ack_line()
            if res.get("raw_text"):
                await self.broadcast({"type": "user_transcript", "text": str(res["raw_text"])})
            self.spawn(self.speak_preview_line(line, emotion=emo))
            return

        matched_kw = str(res.get("wake_word") or ww_status.get("last_woken_keyword") or "")
        is_wake_only = bool(res.get("wake_only"))
        await self.broadcast(
            {
                "type": "wakeword_event",
                "event": "woken" if is_wake_only else "woken_with_command",
                "wake_word": matched_kw,
                "wakeword": ww_status,
            }
        )
        if is_wake_only:
            if matched_kw:
                await self.broadcast({"type": "user_transcript", "text": matched_kw})
            line, emo = self._build_wake_ack_line()
            self.spawn(self.speak_preview_line(line, emotion=emo, refresh_wake_window=True))

    async def _handle_mic_utterance(self, text: str, voice_emotion: str) -> None:
        if voice_emotion == "tired":
            self.blackboard.driver_mood_hint = "tired"
        prefix = "(车主声音略显疲惫) " if voice_emotion == "tired" else ""
        await self.submit_dialogue(
            f"{prefix}{text}",
            is_proactive=False,
            voice_emotion=voice_emotion,
            from_voice=True,
        )

    def _queue_live_scene(self, kind, prompt, captured, lifetime):
        return self.gatekeeper.queue_scene(kind, prompt, time.monotonic(), captured=captured, lifetime=lifetime)

    async def _silent_glance(self, slot):
        now = time.monotonic()
        gate = self.gatekeeper
        if (slot not in ("left", "right") or now < getattr(self, "_next_glance", 0)
                or gate.cognition_busy() or gate.receiving_speech(now) or gate.quiet_listeners
                or gate.proactivity_level == "quiet_guard" or now < gate.quiet_until_mono
                or now < self.companion.rest_until or self.parking.suppress_chat
                or self.blackboard.cognitive_load != "low" or self.blackboard.gps_unavailable
                or self.blackboard.persona_stance == "focused_buddy" or self.blackboard.no_photo_zone):
            return
        self._next_glance = now + 180
        await self.broadcast({"type": "silent_glance", "slot": slot})

    async def _handle_scout_snapshot(self, snapshot_payload: dict[str, Any]) -> None:
        self.latest_snapshot = snapshot_payload
        await self.broadcast(snapshot_payload)
        await self._sync_scout_memory()

    async def _sync_scout_memory(self) -> None:
        await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})

    def _playback_allowed(self) -> bool:
        p = self._playback
        if not p or time.monotonic() >= p.deadline:
            return False
        if p.priority == "P0":
            return True
        if p.kind == "personal_thought" and (
            not self.companion.musing or not self.companion.musing.candidate(self.blackboard, time.monotonic())
        ):
            return False
        if p.start_before and (p.section != self.blackboard.current_section or
                               (not p.first_audio and time.monotonic() >= p.start_before)):
            return False
        if not p.sent and self.gatekeeper.receiving_speech(time.monotonic()):
            return False
        if p.kind in ("scout_periodic_discovery", "scout_tunnel_exit") and (
            self.blackboard.no_photo_zone or self.blackboard.gps_unavailable
        ):
            return False
        if p.kind == "drive_note" and (self.blackboard.speed_kmh < 12 or self.blackboard.persona_stance == "focused_buddy"):
            return False
        if p.kind == "cognition_offer":
            engine, offer = self.gatekeeper.cognition, self.gatekeeper.active_offer
            if not engine or not offer or not engine.valid(offer, self.blackboard, time.monotonic()):
                return False
        parking = self.gatekeeper.parking
        if parking and (parking.sleeping or (p.priority == "P2" and parking.suppress_chat)):
            return False
        if parking and p.kind == "parking_alarm" and (not parking.state.visit or parking.last_speed >= 2):
            return False
        quiet = self.gatekeeper.quiet_listeners or time.monotonic() < self.gatekeeper.quiet_until_mono
        if self.blackboard.cognitive_load == "high" or (p.kind != "parking_alarm" and quiet):
            return False
        return p.priority == "P1" or (
            self.gatekeeper.proactivity_level != "quiet_guard" and self.gatekeeper.load_allows(p.kind)
            and not self.blackboard.gps_unavailable and not self.gatekeeper.chat_hold(time.monotonic())
            and (p.kind != "travel_wish" or bool(self.blackboard.live_views) and not self.blackboard.no_photo_zone)
        )

    def _finish_playback(self):
        p = self._playback
        if p and p.complete:
            self._playback = None
            self.working_memory.finalize_active_turn()
            self.gatekeeper.record_external_proactive(p.priority, track_unanswered=p.asks and p.question_heard)
            if self.gatekeeper.parking:
                self.gatekeeper.parking.save(True)
            self.asr_vad.wakeword.mark_ai_turn_finished(is_proactive=True)

    def on_sentence_ack(self, turn_uid: str, sentence_index: int, spoken_text: str):
        p = self._playback
        if p:
            if not self._playback_allowed() or not p.acknowledge(turn_uid, sentence_index):
                return
            if len(p.heard) == 1 and p.timeline_anchor:
                anchor = p.timeline_anchor
                if anchor["trip_id"] == self.active_trip_id:
                    timeline = TimelineService(self.timeline.db_path, anchor["trip_id"])
                    self.spawn(asyncio.to_thread(
                        timeline.record_event, **anchor["event"], summary=spoken_text[:160], turn_uids=[turn_uid]
                    ))
            if p.priority == "P2" and p.first_audio:
                now = time.monotonic()
                self.gatekeeper.initiative.airtime.append((now, max(0, now - p.first_audio)))
                p.first_audio = now
            p.question_heard |= any(mark in spoken_text for mark in ("？", "?", "要不要", "还是", "好吗", "吗。"))
            if len(p.heard) == 1 and p.kind.startswith(("scout_", "maneuver_")):
                self.gatekeeper.record_external_proactive(p.priority, track_unanswered=False)
        if self.working_memory.ack_sentence(turn_uid, sentence_index, spoken_text):
            if companion := getattr(self, "companion", None):
                companion.rapport.heard(spoken_text, self.blackboard.trip_day)
                if musing := getattr(companion, "musing", None):
                    musing.confirm(spoken_text, self.blackboard.trip_day, time.monotonic())
                if relationship := getattr(companion, "relationship", None):
                    relationship.heard(turn_uid, self.blackboard.trip_day, time.monotonic())
            self.follow_up_until = time.monotonic() + 12 if spoken_text.endswith(("？", "?")) else 0.0
        self._finish_playback()

    async def _handle_scout_dispatch(self, kind, priority, prompt, auto_photo):
        if priority == "P2" and kind in ("scout_periodic_discovery", "scout_tunnel_exit"):
            return self.gatekeeper.queue_scene(kind, prompt, time.monotonic())
        return await self._handle_proactive_dispatch(kind, priority, prompt, auto_photo)

    async def _handle_proactive_dispatch(
        self, trigger_type: str, priority: PriorityTier, prompt: str, auto_photo: bool,
    ) -> Playback | bool:
        if not self.clients or self._dispatching:
            return False
        if self._playback and (priority != "P0" or self._playback.priority == "P0"):
            return False
        if priority != "P0" and (self.trailmate_status in ("thinking", "speaking")
                                 or (self._speak_task and not self._speak_task.done())):
            return False
        if not self.gatekeeper.can_emit_proactive(priority, kind=trigger_type):
            return False
        self._dispatching = True
        try:
            receipt = Playback(trigger_type, priority, time.monotonic() + 90)
            if trigger_type in SPOKEN_EVENTS and not self.blackboard.gps_unavailable:
                receipt.timeline_anchor = {
                    "trip_id": self.active_trip_id,
                    "event": dict(**event_position(self.blackboard), title=SPOKEN_EVENTS[trigger_type],
                                  event_type="proactive_care", now_mono=time.monotonic()),
                }
            await self.submit_dialogue(prompt, force_photo=auto_photo, is_proactive=True, proactive_kind=trigger_type)
            self._playback = receipt
            return receipt
        finally:
            self._dispatching = False

    async def advance_trip_day(self, target_day: int | None = None, scenario: str | None = None) -> dict[str, Any]:
        """跨天结算：将当前天浓缩为《Day N 共同经历编年史》，并推进至下一天行程。"""
        old_day = self.blackboard.trip_day
        if self._playback:
            await self.interrupt_speaking()
        self.gatekeeper._pending_p1 = None
        self.companion.game = None
        self.companion.returns.clear()
        session = self.companion
        chronicle = await self.slow_brain.compile_day_chronicle(old_day, allow_llm_polish=not self.blackboard.is_cruise_mode)
        if session is not self.companion:
            return {"ok": False, "error": "trip_changed"}

        next_day = int(target_day) if target_day is not None else (old_day + 1)
        next_day = get_or_set_trip_day(settings.db_path, self.active_trip_id, new_day=next_day)
        self._refresh_trip_profile_cache()
        self.gps.set_trip_day(next_day)
        if scenario and scenario in SIM_SCENARIOS and self.gps.state.simulated:
            self.gps.set_simulation(scenario, speed_multiplier=10.0, sync_default_day=False)
            self.gps.set_trip_day(next_day)

        self._sync_blackboard()
        await self.slow_brain.compile_pending_chronicles()

        payload = {
            "type": "memory_sync",
            "overview": self.build_memory_overview(),
        }
        await self.broadcast(payload)
        await self.broadcast(self.build_hud_state())
        return {
            "ok": True,
            "settled_day": old_day,
            "new_day": next_day,
            "compiled_chronicle": chronicle,
        }

    async def _synthesize_sentence_chunks(
        self,
        sentence: str,
        voice_override: str | None = None,
    ) -> list[tuple[bytes, str, str]]:
        chunks_buffer: list[tuple[bytes, str, str]] = []
        async for audio_bytes, mime_type, tts_provider in self.tts.synthesize_sentence_stream(
            sentence,
            network_tier=self.fast_brain.network_tier,
            voice_override=voice_override,
        ):
            chunks_buffer.append((audio_bytes, mime_type, tts_provider))
        return chunks_buffer

    async def _deliver_synthesized_sentence(
        self,
        turn_uid: str,
        sentence_index: int,
        sentence: str,
        brain_provider: str,
        chunks_buffer: list[tuple[bytes, str, str]],
        voice_override: str | None = None,
        moss_takeover: bool = False,
        send_subtitle: bool = True,
    ) -> None:
        self.trailmate_status = "speaking"
        effective_style = voice_override if voice_override else self.tts.voice_preset
        # 提前向回声护盾登记本次 AI 即将外放的文本与音色声纹，即便未录主驾声纹也能 100% 拦截扬声器自回声自问自答
        self.asr_vad.register_tts_spoken_text(sentence)
        for audio_bytes, mime_type, _provider in chunks_buffer:
            if mime_type == "audio/wav" and len(audio_bytes) >= 24000:
                asyncio.get_running_loop().run_in_executor(
                    None,
                    self.asr_vad.register_tts_reference_wav,
                    effective_style,
                    audio_bytes,
                )
                break

        if send_subtitle:
            await self.broadcast(
                {
                    "type": "assistant_sentence",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "text": sentence,
                    "brain_provider": brain_provider,
                    "network_tier": self.fast_brain.network_tier,
                    "persona_stance": self.blackboard.persona_stance,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                }
            )

        total_chunks = len(chunks_buffer)
        for idx, (audio_bytes, mime_type, tts_provider) in enumerate(chunks_buffer):
            await self.broadcast(
                {
                    "type": "audio_chunk",
                    "initiative": self._playback.kind if self._playback and self._playback.turn == turn_uid else "",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "is_sentence_tail": (idx == total_chunks - 1),
                    "mime": mime_type,
                    "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                    "tts_provider": tts_provider,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                    "text": sentence,
                }
            )
        if total_chunks == 0 and not self.clients:
            self.working_memory.ack_sentence(turn_uid, sentence_index, sentence)

    async def _stream_sentence_to_hud(
        self,
        turn_uid: str,
        sentence_index: int,
        sentence: str,
        brain_provider: str,
        voice_override: str | None = None,
        moss_takeover: bool = False,
        send_subtitle: bool = True,
        tone: str = "",
        preview: ReplyDraft | None = None,
    ) -> None:
        """单块前瞻实时流式音频推送：CosyVoice2 / 豆包流式首片到达即刻推给前端发声，无需等整句合成完！"""
        self.trailmate_status = "speaking"
        effective_style = voice_override if voice_override else self.tts.voice_preset
        if self._playback and self._playback.turn == turn_uid:
            self._playback.planned.add(sentence_index)
        self.asr_vad.register_tts_spoken_text(sentence)
        spoken_variant = self.tts.lexicon.apply(sentence)
        if spoken_variant != sentence:
            self.asr_vad.register_tts_spoken_text(spoken_variant)

        if send_subtitle:
            await self.broadcast(
                {
                    "type": "assistant_sentence",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "text": sentence,
                    "brain_provider": brain_provider,
                    "network_tier": self.fast_brain.network_tier,
                    "persona_stance": self.blackboard.persona_stance,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                }
            )

        registered_ref = False
        sent_count = 0
        tts_started = time.monotonic()
        tts_prov = "none"

        def normal_audio():
            return self.tts.synthesize_sentence_stream(
                sentence, network_tier=self.fast_brain.network_tier, voice_override=voice_override,
                tone="" if self.blackboard.cognitive_load == "high" else (
                    STATES[self.expression].emotion if self.expression in STATES and tone not in ("warn", "care") else tone
                ),
            )

        packets = (preview.packets(sentence, normal_audio)
                   if preview and not voice_override and self.blackboard.cognitive_load == "low" else normal_audio())
        async for audio_bytes, raw_mime, tts_prov in packets:
            if (not sent_count and self._playback and self._playback.kind == "agent_result"
                    and not await agent_service.notice_current()):
                return
            if not sent_count:
                logging.getLogger("uvicorn.error").info(
                    "tts_first_audio turn=%s sentence=%d provider=%s elapsed_ms=%d",
                    turn_uid, sentence_index, tts_prov, (time.monotonic() - tts_started) * 1000,
                )
            is_part = ";part=1" in raw_mime
            if self._playback and self._playback.turn == turn_uid:
                if not self._playback_allowed():
                    return
                if not self._playback.first_audio:
                    self._playback.first_audio = time.monotonic()
                if not is_part:
                    self._playback.sent.add(sentence_index)
            clean_mime = raw_mime.split(";", 1)[0]
            if not registered_ref and clean_mime == "audio/wav" and len(audio_bytes) >= 24000:
                registered_ref = True
                asyncio.get_running_loop().run_in_executor(
                    None,
                    self.asr_vad.register_tts_reference_wav,
                    effective_style,
                    audio_bytes,
                )
            await self.broadcast(
                {
                    "type": "audio_chunk",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "is_sentence_tail": (not is_part),
                    "mime": clean_mime,
                    "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                    "tts_provider": tts_prov,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                    "text": sentence,
                }
            )
            sent_count += 1

        logging.getLogger("uvicorn.error").info(
            "tts_done turn=%s sentence=%d provider=%s elapsed_ms=%d chunks=%d",
            turn_uid, sentence_index, tts_prov, (time.monotonic() - tts_started) * 1000, sent_count,
        )
        if sent_count == 0 and not self.clients and not self._playback:
            self.working_memory.ack_sentence(turn_uid, sentence_index, sentence)

    def discard_draft(self, voice_id: str = ""):
        if getattr(self, "_draft", None) and (not voice_id or self._draft.voice_id == voice_id):
            self._draft.close()
            self._draft = None

    def _chat_memory(self, text, icebreak=False):
        bundle = self.recall.recall_for_turn(
            user_text=text, current_day=self.blackboard.trip_day, current_alt_m=self.blackboard.altitude_m,
            current_section=self.blackboard.current_section, is_proactive_icebreak=icebreak,
            rich_mode=(self.fast_brain.network_tier == "L1"
                       and self.llm_router.resolve_cloud_endpoint("chat", "L1") is not None),
            joke_filter=self.companion.rapport.allows,
        )
        bundle["rapport"] = self.companion.rapport
        return bundle

    def _can_prepare(self):
        return (not self._playback and (not self._speak_task or self._speak_task.done())
                and self.blackboard.cognitive_load == "low" and not self.blackboard.quiet_remaining_min
                and self.blackboard.persona_stance != "focused_buddy"
                and self.tts.voice_preset != "moss" and self.companion_personality != "moss_scifi"
                and not self.asr_vad.voiceprint_enabled and not self.asr_vad.wakeword.enabled)

    async def prepare_chat(self, voice_id, text):
        if not casual(text) or not self._can_prepare():
            return
        intent = classify_turn_intent(text, self.blackboard)
        if intent.is_journal or intent.need_photo or intent.is_append_prev_capsule or intent.is_quiet_cmd or intent.is_unquiet_cmd:
            return
        ep = self.llm_router.resolve_cloud_endpoint("chat", self.fast_brain.network_tier)
        if ep is None:
            ep = self.llm_router.resolve_local_endpoint("chat", resolved_local_model=self.fast_brain._resolved_local_model or "")
        if not ep.is_local or not loopback(ep.base_url):
            return
        self.discard_draft()
        draft = self._draft = ReplyDraft(voice_id, self.active_trip_id, text, self.tts, self.discard_draft)
        state = self.current_prompt_state(user_query=text)
        context = self.working_memory.get_context_messages(limit_messages=24)
        async for _ in self.fast_brain.stream_reply(
            user_text=text, blackboard=self.blackboard, memory_bundle=self._chat_memory(text),
            working_context=self.companion.rapport.filter_history(context),
            prompt_state_getter=lambda: state, personality=self.companion_personality,
            male_buddy_mode=state["male_buddy_mode"], character_name=state["character_name"],
            assistant_name=state["assistant_name"], driver_address=state["driver_address"],
            driver_address_mode=state["driver_address_mode"], assistant_self_ref=state["assistant_self_ref"],
            preview=draft, preparing=True,
        ):
            pass

    async def submit_dialogue(
        self,
        user_text: str,
        force_photo: bool = False,
        camera_slots: list[str] | None = None,
        is_proactive: bool = False,
        proactive_kind: str = "",
        voice_emotion: str = "neutral",
        from_voice: bool = False,
        voice_id: str = "",
        preview: ReplyDraft | None = None,
    ) -> None:
        await self.interrupt_speaking()
        if not is_proactive:
            self.gatekeeper.mark_user_active(text=user_text)
            self.slow_brain.yield_to_dialogue()
            await self.broadcast({"type": "user_transcript", "text": user_text, "voice_id": voice_id,
                                  "voice_emotion": voice_emotion})

        self._speak_task = self.spawn(
            self._run_dialogue_pipeline(
                user_text=user_text,
                force_photo=force_photo,
                requested_slots=camera_slots,
                is_proactive=is_proactive,
                proactive_kind=proactive_kind,
                voice_emotion=voice_emotion,
                from_voice=from_voice,
                **({"preview": preview} if preview else {}),
            )
        )
        if preview:
            self._speak_task.add_done_callback(lambda _: preview.close())

    def current_prompt_state(self, force_moss: bool = False, user_query: str = "") -> dict[str, Any]:
        meta = AVATAR_CATALOG.get(self.active_avatar_id, AVATAR_CATALOG["mao_pro"])
        ident = self.get_companion_identity(force_moss=force_moss)
        use_moss = bool(ident["moss_mode"])
        is_male = not use_moss and self.companion_personality == "buddy"
        ahead_names = [m["name"] for m in self.blackboard.ahead_milestones[:2] if m.get("name")]
        guide_snippets = self.trip_manager.retrieve_guide_snippets(
            self.active_trip_id,
            user_query=user_query,
            current_section=self.blackboard.current_section,
            ahead_names=ahead_names,
        ) if user_query else ""
        return {
            "moss_mode": use_moss,
            "male_buddy_mode": is_male,
            "expression_style": STYLES.get(self.expression, ""),
            "personality": self.companion_personality,
            "character_name": meta["name"],
            "assistant_name": ident["assistant_name"],
            "driver_address": ident["driver_address"],
            "driver_address_mode": ident["driver_address_mode"],
            "assistant_self_ref": ident["assistant_self_ref"],
            "trip_profile": self._cached_trip_profile,
            "guide_snippets": guide_snippets,
            "overnight_stop": self.gatekeeper.cognition.planner.current(self.blackboard) if self.gatekeeper.cognition else "",
        }

    def finish_temporary(self, reason):
        name = self.temporary.target["name"]
        self.temporary.set(None)
        self.timeline.record_event(**event_position(self.blackboard), event_type="temporary_stop",
                                   title=f"{reason} · {name}", summary="已恢复原驾驶模式")

    async def temporary_destination(self, name):
        stop, bb = self.temporary, self.blackboard
        if not name:
            if not stop.target:
                return "当前没有临时目的地。"
            self.finish_temporary("取消临时目的地")
            self._sync_blackboard()
            return "已取消临时目的地，恢复原来的行程。"
        if not bb.gps_fix_fresh or bb.gps_unavailable:
            return "定位还没准备好，暂时无法设置临时目的地。"
        version, source = stop.revision, bb.gps_source
        target = await stop.resolve(name, (bb.lat, bb.lng), settings.event_places_online and bb.network_tier == "L1")
        if (self.temporary is not stop or stop.revision != version or source != bb.gps_source
                or not bb.gps_fix_fresh or not target):
            return "暂时没能确认这个地点，原行程保持不变。"
        stop.set(target)
        if getattr(self.gatekeeper._pending_p1, "trigger_type", "") in (
                "winter_night_pass_p1_guard", "ahead_weather_alert"):
            self.gatekeeper._pending_p1 = None
        self._sync_blackboard()
        self.timeline.record_event(**event_position(bb), event_type="temporary_stop",
                                   title=f"临时前往 · {target['name']}", summary="保留原行程")
        distance = stop.view((bb.lat, bb.lng))["direct_dist_km"]
        return f"临时目的地设为{target['name']}，直线约{distance:g}公里。到达后恢复原行程。"

    async def add_reminder(self, **args):
        stop = self.temporary
        if args["trigger_kind"] == "near_place" and args.get("target_place"):
            bb = self.blackboard
            if bb.gps_fix_fresh and not bb.gps_unavailable:
                match = await stop.resolve(args["target_place"], (bb.lat, bb.lng),
                                           settings.event_places_online and bb.network_tier == "L1")
                if stop is not self.temporary:
                    return None
                if match:
                    args.update(target_lat=match["lat"], target_lng=match["lng"])
        return self.gatekeeper.create_custom_trigger(trip_id=self.active_trip_id, **args)

    async def handle_cockpit_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """执行 AI 自主调用的座舱控制工具，并立即通过 WebSocket 推送前端无触屏更新。"""
        if name == "switch_avatar_model":
            aid = str(args.get("avatar_id", "")).strip()
            if aid not in AVATAR_CATALOG:
                return {"ok": False, "error": f"unknown_avatar_id:{aid}"}
            self.active_avatar_id = aid
            meta = AVATAR_CATALOG[aid]
            if not self._explicit_voice_set_in_turn:
                self.tts.set_voice_preset(meta["recommended_voice"])
            if aid == "moss_core":
                self.companion_personality = "moss_scifi"
            elif self.companion_personality == "moss_scifi":
                self.companion_personality = "calm_veteran" if meta["gender"] == "male" else "lively_cute"
            self._persist_companion_state()
            ident = self._sync_companion_runtime()

            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "avatar_id": self.active_avatar_id,
                    "avatar_label": meta["name"],
                    "voice_preset": self.tts.voice_preset,
                    "personality": self.companion_personality,
                    "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                    "auto_moss_hazard": self.auto_moss_hazard,
                    "companion_identity": ident,
                    "gesture": "greeting",
                    "wakeword": self.asr_vad.wakeword.get_status(),
                }
            )
            return {
                "ok": True,
                "switched_avatar": meta["name"],
                "active_voice": self.tts.voice_preset,
                "personality": PERSONALITY_CATALOG[self.companion_personality]["label"],
                "assistant_name": ident["assistant_name"],
            }

        if name == "switch_voice_preset":
            vp = str(args.get("voice_preset", "")).strip()
            info = self.tts.set_voice_preset(vp)
            self._explicit_voice_set_in_turn = True
            if info["preset"] == "moss":
                self.companion_personality = "moss_scifi"
            self._persist_companion_state()
            ident = self._sync_companion_runtime()
            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "voice_preset": self.tts.voice_preset,
                    "voice_label": info["label"],
                    "personality": self.companion_personality,
                    "companion_identity": ident,
                    "wakeword": self.asr_vad.wakeword.get_status(),
                }
            )
            return {"ok": True, **info}

        if name == "switch_companion_personality":
            p = str(args.get("personality", "")).strip()
            if p in PERSONALITY_CATALOG:
                self.companion_personality = p
                if p == "moss_scifi" and not self._explicit_voice_set_in_turn:
                    self.tts.set_voice_preset("moss")
                elif p != "moss_scifi":
                    if self.active_avatar_id == "moss_core":
                        self.active_avatar_id = "mark" if p == "buddy" else "hiyori"
                    if not self._explicit_voice_set_in_turn:
                        if p == "buddy":
                            self.tts.set_voice_preset("yunxi")
                        elif self.tts.voice_preset == "moss":
                            self.tts.set_voice_preset(AVATAR_CATALOG[self.active_avatar_id]["recommended_voice"])
            if "auto_moss_hazard" in args and args["auto_moss_hazard"] is not None:
                self.auto_moss_hazard = bool(args["auto_moss_hazard"])
            if p in PERSONALITY_CATALOG:
                self._persist_companion_state()
            else:
                self.companion_store.update({"auto_moss_hazard": self.auto_moss_hazard})
            ident = self._sync_companion_runtime()
            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "avatar_id": self.active_avatar_id,
                    "personality": self.companion_personality,
                    "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                    "voice_preset": self.tts.voice_preset,
                    "auto_moss_hazard": self.auto_moss_hazard,
                    "companion_identity": ident,
                    "wakeword": self.asr_vad.wakeword.get_status(),
                }
            )
            return {
                "ok": True,
                "personality": self.companion_personality,
                "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                "auto_moss_hazard": self.auto_moss_hazard,
                "assistant_name": ident["assistant_name"],
            }

        if name == "set_companion_identity":
            patch: dict[str, Any] = {}
            for key in ("assistant_name", "driver_address", "driver_address_mode", "assistant_self_ref"):
                if key in args and args[key] is not None:
                    patch[key] = str(args[key])
            if not patch:
                return {"ok": False, "error": "empty_identity_patch"}
            ok, errors, _prof = self.companion_store.update(patch)
            if not ok:
                return {
                    "ok": False,
                    "errors": errors,
                    "companion_identity": self.get_companion_identity(),
                    "hint": "名字或称呼不符合要求，请用温和口吻告知车主原因并建议换一个（名字 2~8 字，称呼 1~6 字，不能含退下/闭嘴/静音等控制词）。",
                }
            ident = self._sync_companion_runtime()
            await self.broadcast(
                {
                    "type": "companion_identity_sync",
                    "companion_identity": ident,
                    "wakeword": self.asr_vad.wakeword.get_status(),
                }
            )
            note = "已立即热生效并持久化，无需重启；后续回复请立即使用新的名字/称呼。"
            if ident.get("moss_mode") and "assistant_name" in patch:
                note = (
                    "称呼设置已热生效；但当前为 MOSS 模式，固定称为「MOSS」，数字人昵称不生效"
                    "（已保存，切回其他形象/声线后自动恢复）。"
                )
            return {
                "ok": True,
                "assistant_name": ident["assistant_name"],
                "driver_address": ident["driver_address"],
                "driver_address_mode": ident["driver_address_mode"],
                "assistant_self_ref": ident["assistant_self_ref"],
                "wake_words": ident["wake_words"],
                "note": note,
            }

        if name == "trigger_avatar_gesture":
            g = str(args.get("gesture"))
            if g in {"cover", "look_left", "look_right"}:
                if self.active_avatar_id != "mao_pro":
                    return {"ok": False, "error": "requires_mao"}
            elif g not in {"greeting", "special", "walk", "wave", "spin", "cancel"}:
                return {"ok": False, "error": "unknown_gesture"}
            if g != "cancel" and (self.blackboard.cognitive_load == "high" or self.blackboard.persona_stance == "focused_buddy"):
                return {"ok": False, "error": "focused_driving"}
            await self.broadcast({"type": "cockpit_control", "gesture": g})
            return {"ok": True, "gesture_played": g}

        if name == "run_system_preflight_check":
            rep = build_preflight_report(self, port=self._active_http_port)
            return {
                "ready_count": rep["ready_count"],
                "total_count": rep["total_count"],
                "all_ready": rep["all_ready"],
                "unconfigured_gaps": rep["gaps"],
                "ready_modules": [x["name"] for x in rep["items"] if x["status"] == "ready"],
            }

        if name == "update_trip_itinerary":
            if self.temporary.target:
                return {"ok": False, "error": "temporary_stop_active", "note": "临时停靠期间保留原路书，修改前请先取消临时目的地。"}
            waypoints = args.get("waypoints") or []
            if not isinstance(waypoints, list) or not waypoints:
                return {"ok": False, "error": "empty_waypoints"}
            mode = str(args.get("mode") or "append_or_reroute_ahead")
            updated_prof = await self.trip_manager.apply_dynamic_itinerary(
                trip_id=self.active_trip_id,
                waypoints=waypoints,
                mode=mode,
                trip_title=args.get("trip_title"),
                origin_name=args.get("origin_name"),
                destination_name=args.get("destination_name"),
                route_summary=args.get("route_summary"),
                current_lat=self.blackboard.lat,
                current_lng=self.blackboard.lng,
            )
            self._refresh_trip_profile_cache()
            self._sync_blackboard()
            wp_chain = " ➔ ".join(str(w.get("name") or "") for w in waypoints[:6] if w.get("name"))
            self.timeline.record_event(
                trip_day=self.blackboard.trip_day,
                event_type="route_change",
                title=f"🗺️ 动态改道前往 {updated_prof['destination_name']}",
                summary=f"更新行程：{wp_chain}（距终点约 {int(self.blackboard.dist_to_lhasa_km)}km）",
                location_name=self.blackboard.current_section,
                lat=self.blackboard.lat,
                lng=self.blackboard.lng,
                altitude_m=self.blackboard.altitude_m,
                speed_kmh=self.blackboard.speed_kmh,
                starred=True,
            )
            await self.broadcast(self.build_hud_state())
            await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})
            return {
                "ok": True,
                "trip_title": updated_prof["trip_title"],
                "destination_name": updated_prof["destination_name"],
                "dist_to_destination_km": self.blackboard.dist_to_lhasa_km,
                "route_summary": updated_prof["route_summary"],
                "ahead_milestones": [m["name"] for m in self.blackboard.ahead_milestones[:4]],
            }

        if name == "create_custom_trigger":
            created_tr = await self.add_reminder(
                trigger_kind=str(args.get("trigger_kind") or "delay_minutes"),
                remind_message=str(args.get("remind_message") or "车主预设提醒"),
                delay_minutes=float(args.get("delay_minutes") or 15.0),
                clock_hhmm=str(args.get("clock_hhmm") or ""),
                target_place=str(args.get("target_place") or ""),
                radius_km=float(args.get("radius_km") or 15.0),
                altitude_threshold_m=float(args.get("altitude_threshold_m") or 0.0),
                altitude_direction=str(args.get("altitude_direction") or "above"),
            )
            if not created_tr:
                return {"ok": False, "error": "trip_changed"}
            await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})
            return {
                "ok": True,
                "trigger_id": created_tr.get("id"),
                "label": created_tr.get("label"),
                "remind_message": created_tr.get("remind_message"),
            }

        if name == "recall_timeline_moment":
            q_str = str(args.get("query_or_time") or "")
            t_day = int(args["trip_day"]) if args.get("trip_day") is not None else None
            return self.timeline.recall_moment_detail(query_or_time=q_str, trip_day=t_day)

        if name == "query_daylight_and_lodging_plan":
            if self.blackboard.gps_unavailable:
                return {"ok": False, "note": "等待真实定位，无法计算当地天光与落脚点"}
            ref_hhmm = str(args.get("reference_hhmm") or "").strip() or None
            context = self.roadbook.cruise_context if self.temporary.target else self.roadbook.get_route_context
            r_ctx = context(
                self.blackboard.lat,
                self.blackboard.lng,
                self.blackboard.altitude_m,
                now_hhmm=ref_hhmm,
            )
            dl = r_ctx.get("daylight_window") or {}
            engine = self.gatekeeper.cognition
            evidence = {}
            if engine and not ref_hhmm:
                try:
                    await asyncio.wait_for(engine.planner.prepare(self.blackboard), 6)
                except TimeoutError:
                    pass
                if engine is self.gatekeeper.cognition:
                    evidence = {"confirmed_stop": engine.planner.current(self.blackboard),
                                "map_options":engine.planner.view(self.blackboard),
                                "inventory":"仅为地图或路书地点，未核实空房，不得声称已预订"}
            return {
                "ok": True,
                "current_section": r_ctx.get("current_section"),
                "current_altitude_m": int(self.blackboard.altitude_m),
                **dl,
                **evidence,
            }

        if name == "record_expense_or_energy":
            loc_nm = (
                self.blackboard.nearest_milestone["name"]
                if self.blackboard.nearest_milestone
                else self.blackboard.current_section
            )
            amt = float(args.get("amount_cny") or 0.0)
            rem_km = float(args.get("remaining_range_km") or 0.0)
            res = self.ledger.record_entry(
                trip_id=self.active_trip_id,
                trip_day=self.blackboard.trip_day,
                category=str(args.get("category") or "other"),
                amount_cny=amt,
                title=str(args.get("title") or ""),
                note=str(args.get("note") or ""),
                location_name=loc_nm,
                lat=self.blackboard.lat,
                lng=self.blackboard.lng,
                remaining_range_km=rem_km if rem_km > 0 else None,
            )
            entry = res.get("entry") or {}
            ev_title = (
                f"⛽ 油电补能：¥{amt:g}" + (f"（续航 {rem_km:.0f}km）" if rem_km > 0 else "")
                if entry.get("category") == "fuel_energy" or rem_km > 0
                else f"💰 旅途记账：{entry.get('title', '支出')} ¥{amt:g}"
            )
            self.timeline.record_event(
                trip_day=self.blackboard.trip_day,
                event_type="proactive_care",
                title=ev_title,
                summary=f"当前旅程累计总花费 ¥{res['total_cny']:g}",
                location_name=loc_nm,
                lat=self.blackboard.lat,
                lng=self.blackboard.lng,
                altitude_m=self.blackboard.altitude_m,
                speed_kmh=self.blackboard.speed_kmh,
            )
            await self.broadcast(self.build_hud_state())
            await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})
            live_sum = self.get_live_ledger_summary()
            return {
                "ok": True,
                "recorded_entry": entry,
                "trip_total_cny": live_sum["total_cny"],
                "range_status": live_sum["range_status"],
            }

        if name == "query_expense_ledger":
            live_sum = self.get_live_ledger_summary()
            return {
                "ok": True,
                "total_cny": live_sum["total_cny"],
                "expense_count": live_sum["expense_count"],
                "daily_avg_cny": live_sum["daily_avg_cny"],
                "by_category": [c for c in live_sum["by_category"] if c["amount_cny"] > 0],
                "recent_items": live_sum["items"][:8],
                "range_status": live_sum["range_status"],
            }

        if name == "configure_wakeword_mode":
            en = bool(args.get("enabled", True))
            kw_arg = args.get("custom_keywords")
            follow_av = args.get("follow_avatar")
            win_sec = args.get("awake_window_sec")
            ww = self.asr_vad.wakeword.update_config(
                enabled=en,
                follow_avatar=bool(follow_av) if follow_av is not None else None,
                custom_keywords=kw_arg if isinstance(kw_arg, (list, str)) else None,
                awake_window_sec=float(win_sec) if win_sec is not None else None,
            )
            if en and ww["awake_window_sec"] > 0:
                # 口头刚开启唤醒模式时，留出本轮连续对话缓冲，说完后优雅归入待唤醒
                self.asr_vad.wakeword.wake_up(ww["primary_keyword"], wake_only=False)
                ww = self.asr_vad.wakeword.get_status()
            await self.broadcast({"type": "wakeword_sync", "wakeword": ww})
            return {"ok": True, "wakeword": ww}

        return {"ok": False, "error": f"unknown_tool:{name}"}

    async def announce_startup_preflight_if_needed(self, force: bool = False) -> dict[str, Any]:
        report = build_preflight_report(self, port=self._active_http_port)
        if not force:
            if self._startup_check_announced:
                return report
            await asyncio.sleep(1.4)
            if self.parking.sleeping or self.parking.state.visit or self._playback:
                return report
            if self._startup_check_announced or not self.clients or self.trailmate_status != "idle":
                return report
        self._startup_check_announced = True
        report = build_preflight_report(self, port=self._active_http_port)
        emo = "happy" if report["all_ready"] else ("calm" if self.tts.voice_preset == "moss" else "care")
        self.spawn(self.speak_preview_line(report["spoken_brief"], emotion=emo))
        return report

    async def speak_preview_line(
        self,
        text: str,
        emotion: str = "happy",
        voice_override: str | None = None,
        refresh_wake_window: bool = False,
    ) -> None:
        await self.interrupt_speaking()
        if refresh_wake_window:
            await self.broadcast({"type": "cockpit_control", "gesture": "greeting"})
        turn_uid = f"preview_{int(asyncio.get_running_loop().time() * 1000)}"
        await self.broadcast(
            {
                "type": "avatar_emotion",
                "emotion": emotion,
                "brain_provider": "voice_preview",
                "network_tier": self.fast_brain.network_tier,
            }
        )
        await self._stream_sentence_to_hud(
            turn_uid,
            0,
            text,
            "voice_preview",
            voice_override=voice_override,
            moss_takeover=bool(voice_override == "moss" and self.tts.voice_preset != "moss"),
        )
        if refresh_wake_window and self.asr_vad.wakeword.enabled:
            self.asr_vad.wakeword.wake_up(
                self.asr_vad.wakeword._last_woken_keyword,
                wake_only=(self.asr_vad.wakeword.awake_window_sec <= 0),
            )
            await self.broadcast({"type": "wakeword_sync", "wakeword": self.asr_vad.wakeword.get_status()})
        self.trailmate_status = "idle"
        await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})

    def _generation_finished(self, proactive: bool):
        if proactive and self._playback:
            self._playback.generated = True
            if self._playback.sent != self._playback.planned or not self._playback.sent:
                self._playback = None
                self.working_memory.interrupt_active_turn()
                self.asr_vad.wakeword.mark_ai_turn_finished(is_proactive=False)
            else:
                self._finish_playback()
        else:
            self.working_memory.finish_generation()
            self.asr_vad.wakeword.mark_ai_turn_finished(is_proactive=proactive)

    async def _run_dialogue_pipeline(
        self,
        user_text: str,
        force_photo: bool = False,
        requested_slots: list[str] | None = None,
        is_proactive: bool = False,
        proactive_kind: str = "",
        voice_emotion: str = "neutral",
        from_voice: bool = False,
        preview: ReplyDraft | None = None,
    ) -> None:
        try:
            if is_proactive and self._playback:
                await self.broadcast({"type": "proactive_notice", "trigger_type": proactive_kind,
                                      "priority": self._playback.priority})
            self.asr_vad.wakeword.mark_ai_turn_started(from_awake_dialogue=(not is_proactive))
            self.trailmate_status = "thinking"
            if not is_proactive:
                self.vision_scout.yield_to_dialogue()
            await self.broadcast({"type": "status", "copilot_status": "thinking"})
            self._sync_blackboard()

            prior_context = self.working_memory.get_context_messages(limit_messages=24)
            intent = classify_turn_intent(user_text, self.blackboard, force_photo=force_photo or bool(requested_slots))

            expression_reply = None if is_proactive else await self._appearance_command(user_text)
            # 判断当轮是否启用《流浪地球》MOSS 550W 科幻领航协议：
            self._explicit_voice_set_in_turn = False
            lower_txt = user_text.lower()
            explicit_moss = ("moss" in lower_txt) or ("550w" in lower_txt)
            hazard_moss = self.auto_moss_hazard and (
                self.blackboard.persona_stance == "focused_buddy" or self.blackboard.cognitive_load == "high"
            )
            use_moss = (
                (self.tts.voice_preset == "moss")
                or (self.companion_personality == "moss_scifi")
                or explicit_moss
                or hazard_moss
            )
            p_state = self.current_prompt_state(force_moss=(explicit_moss or hazard_moss))
            is_male_buddy = bool(p_state["male_buddy_mode"])
            turn_voice_override = "moss" if use_moss else None
            is_moss_takeover = bool(use_moss and self.tts.voice_preset != "moss")

            user_turn_uid = ""
            prepared_reply = None
            if not is_proactive:
                user_turn_uid = self.working_memory.append_user_turn(user_text, self.blackboard.trip_day)
                if relationship := getattr(self.companion, "relationship", None):
                    relationship.receive(user_turn_uid, user_text, self.blackboard, time.monotonic())
                # Resolve this one-turn reference for all consumers, preserving the original transcript.
                user_text = self.companion.resolve_withdrawal(user_text)
                self.companion.last_subject = ""
                if not (expression_reply or force_photo or requested_slots or intent.need_photo):
                    prepared_reply = await direct_reply(self, user_text)
                    if (not prepared_reply and not intent.is_quiet_cmd and not intent.is_unquiet_cmd
                            and self is agent_service.host):
                        prepared_reply = await delegate(agent_service, user_text, user_turn_uid)
                if self.gatekeeper.cognition:
                    engine = self.gatekeeper.cognition
                    if not (prepared_reply or expression_reply or force_photo or requested_slots):
                        prepared_reply = engine.prepared_reply(user_text, self.blackboard, time.monotonic())
                        if not prepared_reply:
                            prepared_reply = await engine.planner.listen(user_text, self.blackboard)
                        if engine is not self.gatekeeper.cognition:
                            return
                    engine.observe(user_text, self.blackboard.trip_day, user_turn_uid, time.monotonic())

            turn_uid = self.working_memory.begin_assistant_turn(self.blackboard.trip_day, require_ack=is_proactive or bool(self.clients))
            if is_proactive and self._playback:
                self._playback.turn = turn_uid
            if (not is_proactive and resume_requested(user_text) and self.resume_lines
                    and time.monotonic() < self.resume_until and self.blackboard.cognitive_load != "high"):
                # Replaying speech must never re-run an earlier tool call.
                lines, self.resume_lines = self.resume_lines, []
                for line in lines:
                    self.working_memory.add_planned_sentence(turn_uid, line)
                for idx, line in enumerate(lines):
                    await self._stream_sentence_to_hud(turn_uid, idx, line, "local_resume")
                self._generation_finished(False)
                self.trailmate_status = "idle"
                await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})
                return

            local_reply = expression_reply or prepared_reply
            if self.blackboard.no_photo_zone and not is_proactive and (intent.need_photo or force_photo or requested_slots):
                local_reply = "这里是禁拍区域，已暂停拍摄。"
            gesture = None if is_proactive or force_photo or requested_slots or local_reply else direct_gesture(user_text)
            if gesture:
                kind, reply = gesture
                result = await self.handle_cockpit_tool("trigger_avatar_gesture", {"gesture": kind})
                local_reply = reply if result["ok"] else "先专心看路，等会儿再表演。"
                if result.get("error") == "requires_mao":
                    local_reply = "这个动作需要切到星瞳的二维形象。"
            elif not is_proactive and not local_reply:
                if (from_voice and self.blackboard.cognitive_load == "low"
                        and user_text.strip("。！？?， ") in {"你在听吗", "你在听我说吗", "听我说", "我想想", "让我想想"}):
                    local_reply = "嗯，我在听。" if "听" in user_text else "好，慢慢想。"
                else:
                    local_reply = self.parking.listen(user_text, self.blackboard)
                if local_reply and self.parking.state.visit and self.parking.state.visit.sunset and not self._cached_trip_profile["timelapse_interval_sec"]:
                    self.parking.state.visit.sunset = False
                    local_reply = "延时摄影目前已关闭，可以在设置里开启。"
                if not local_reply:
                    local_reply = self.companion.listen(
                        user_text, self.blackboard, voice_emotion, time.monotonic(),
                        continuity_persona=None if use_moss or self._cached_trip_profile.get("custom_persona_prompt")
                        else ("buddy" if is_male_buddy else self.companion_personality),
                    )
            elif is_proactive and proactive_kind == "agent_result" and not await agent_service.notice_current():
                self._generation_finished(True)
                return
            elif is_proactive and proactive_kind in ("drive_note", "morning_departure_brief", "sunset_golden_hour", "agent_result", "personal_thought", "conversation_return", "cruise_aside", "road_radio", "travel_story", "travel_wish", "parking_alarm", "parking_welcome", "cognition_offer"):
                local_reply = user_text

            # 1. 极速静默切换快筛拦截 (<5ms)
            if local_reply or (not is_proactive and (intent.is_quiet_cmd or intent.is_unquiet_cmd)):
                if local_reply:
                    reply = local_reply
                elif intent.is_quiet_cmd:
                    self.gatekeeper.set_quiet_mode(30)
                    reply = "好嘞，切到静默护航模式陪你专心开半小时，只有前方极高危暗冰长下坡我再吭声，随时喊我！"
                else:
                    self.gatekeeper.set_quiet_mode(0)
                    reply = "满血归位啦！这段路视野不错，想唠啥或者拍窗外随时招呼我~"
                local_emotion = "calm" if intent.is_quiet_cmd or reply == "好。" or use_moss else "happy"
                if not use_moss and self.blackboard.cognitive_load == "low":
                    local_emotion = self.companion.rapport.presence.tone(local_emotion)
                if is_proactive and proactive_kind in ("agent_result", "personal_thought", "conversation_return", "cruise_aside", "travel_story", "cognition_offer"):
                    local_emotion = "care" if proactive_kind == "cognition_offer" and not use_moss else "calm"
                await self.broadcast(
                    {
                        "type": "avatar_emotion",
                        "emotion": local_emotion,
                        "brain_provider": "local_fast_intent",
                        "network_tier": self.fast_brain.network_tier,
                    }
                )
                s_idx = self.working_memory.add_planned_sentence(turn_uid, reply)
                await self._stream_sentence_to_hud(turn_uid, s_idx, reply, "local_fast_intent",
                                                   tone="care" if voice_emotion == "tired" else local_emotion)
                if not self.clients and not is_proactive:
                    self.working_memory.ack_sentence(turn_uid, s_idx, reply)
                self._generation_finished(is_proactive)
                self.trailmate_status = "idle"
                await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})
                return

            # 2. 多视角抓拍 (支持 t=0ms 开口锁帧 + 先播自然垫词再并发跑 VLM!)
            media_items: list[dict[str, Any]] = []
            need_photo = not self.blackboard.no_photo_zone and (force_photo or bool(requested_slots) or (not is_proactive and intent.need_photo))
            if need_photo:
                slots = requested_slots or intent.camera_slots or ["front"]
                nearest_name = (
                    self.blackboard.nearest_milestone["name"]
                    if self.blackboard.nearest_milestone
                    else self.blackboard.current_section
                )

                # 先取锁帧抓拍并推送到 HUD 拍立得，同时若为主驾交互则秒播一句自然口语垫词消除视觉模型等待感
                capture_coro = self.camera_rig.capture_views(
                    slots=slots,
                    lat=self.blackboard.lat,
                    lng=self.blackboard.lng,
                    altitude_m=self.blackboard.altitude_m,
                    milestone_name=nearest_name,
                    trip_day=self.blackboard.trip_day,
                    prefer_onset_latch=(not is_proactive),
                )

                if not is_proactive:
                    filler = build_instant_filler(
                        slots,
                        intent.is_journal,
                        moss_mode=use_moss,
                        assistant_name=str(self.get_companion_identity().get("assistant_name") or ""),
                    )
                    await self.broadcast(
                        {
                            "type": "avatar_emotion",
                            "emotion": "calm" if use_moss else "excited",
                            "brain_provider": "fast_brain_filler",
                            "network_tier": self.fast_brain.network_tier,
                        }
                    )
                    f_idx = self.working_memory.add_planned_sentence(turn_uid, filler)
                    media_items, _ = await asyncio.gather(
                        capture_coro,
                        self._stream_sentence_to_hud(
                            turn_uid,
                            f_idx,
                            filler,
                            "fast_brain_filler",
                            voice_override=turn_voice_override,
                            moss_takeover=is_moss_takeover,
                        ),
                    )
                    if not self.clients:
                        self.working_memory.ack_sentence(turn_uid, f_idx, filler)
                else:
                    media_items = await capture_coro

                if media_items:
                    primary = media_items[0]
                    self.latest_snapshot = primary
                    await self.broadcast(
                        {
                            "type": "window_snapshot",
                            "data_url": primary["data_url"],
                            "filename": primary["filename"],
                            "altitude_m": primary["altitude_m"],
                            "milestone_name": primary["milestone_name"],
                            "size_kb": primary["size_kb"],
                            "camera_slot": primary["camera_slot"],
                            "used_onset_latch": primary["used_onset_latch"],
                            "all_views": [
                                {
                                    "camera_slot": m["camera_slot"],
                                    "data_url": m["data_url"],
                                    "captured_at": m["captured_at"],
                                    "used_onset_latch": m["used_onset_latch"],
                                }
                                for m in media_items
                            ],
                        }
                    )

            # 3. L1 时空碎碎念胶囊写入或 35 秒内跨轮补充合并 (100% 保留车主原话温度)
            active_capsule_id: int | None = None
            if not is_proactive and intent.is_append_prev_capsule:
                prev_cid = self.blackboard.get_mergeable_capsule_id(window_sec=35.0)
                if prev_cid is not None:
                    merged_cap = self.capsules.append_to_capsule(
                        capsule_id=prev_cid,
                        extra_user_text=user_text,
                        extra_media=media_items,
                    )
                    if merged_cap:
                        active_capsule_id = int(merged_cap["id"])
                        self.blackboard.mark_recent_capsule(active_capsule_id)
                        await self.broadcast({"type": "capsule_created", "capsule": merged_cap, "merged": True})

            elif (not is_proactive and (intent.is_journal or media_items)) or (is_proactive and media_items):
                voice_path = ""
                if from_voice and settings.save_voice_postcards:
                    voice_path = self.asr_vad.save_last_voice_postcard(
                        settings.voices_dir, self.blackboard.trip_day, self.blackboard.altitude_m
                    )
                nearest_name = (
                    self.blackboard.nearest_milestone["name"]
                    if self.blackboard.nearest_milestone
                    else self.blackboard.current_section
                )
                src_mode = "geofence_auto" if is_proactive else "explicit_journal"
                created_cap = self.capsules.create_capsule(
                    trip_day=self.blackboard.trip_day,
                    source_mode=src_mode,
                    section_name=self.blackboard.current_section,
                    nearest_milestone=nearest_name,
                    lat=media_items[0]["lat"] if media_items else self.blackboard.lat,
                    lng=media_items[0]["lng"] if media_items else self.blackboard.lng,
                    altitude_m=media_items[0]["altitude_m"] if media_items else self.blackboard.altitude_m,
                    speed_kmh=self.blackboard.speed_kmh,
                    user_raw_text="" if is_proactive else user_text,
                    media_items=media_items,
                    voice_clip_path=voice_path,
                    voice_emotion=voice_emotion,
                )
                active_capsule_id = int(created_cap["id"])
                if not is_proactive:
                    self.blackboard.mark_recent_capsule(active_capsule_id)
                ev_kind = "milestone_pass" if (is_proactive and "geofence" in proactive_kind) else "journal_snap"
                ev_title = (
                    f"🏔️ 打卡地标：{nearest_name}"
                    if ev_kind == "milestone_pass"
                    else f"📸 随手记：{nearest_name}"
                )
                self.timeline.record_event(
                    trip_day=self.blackboard.trip_day,
                    event_type=ev_kind,
                    title=ev_title,
                    summary=str(created_cap.get("user_raw_text") or "定格窗外风景与海拔印记")[:120],
                    location_name=nearest_name,
                    lat=float(created_cap.get("lat") or self.blackboard.lat),
                    lng=float(created_cap.get("lng") or self.blackboard.lng),
                    altitude_m=float(created_cap.get("altitude_m") or self.blackboard.altitude_m),
                    speed_kmh=self.blackboard.speed_kmh,
                    capsule_id=active_capsule_id,
                    photo_path=media_items[0]["saved_path"] if media_items else "",
                    thumb_data_url=media_items[0]["data_url"] if media_items else "",
                    turn_uids=[u for u in (user_turn_uid, turn_uid) if u],
                    starred=(not is_proactive),
                )
                if is_proactive and self._playback and self._playback.turn == turn_uid:
                    self._playback.timeline_anchor = None
                await self.broadcast({"type": "capsule_created", "capsule": created_cap, "merged": False})

            if intent.is_journal or media_items:
                self.blackboard.persona_stance = "shared_awe"

            # 4. 四层跨天时空记忆混合召回 (L1 + L2 + L3；高速云端大模型自动开启深度历史与当日足迹召回)
            if preview and (preview.trip != self.active_trip_id or preview.text != user_text or use_moss
                            or media_items or self.blackboard.cognitive_load != "low" or self.blackboard.quiet_remaining_min):
                preview.close()
                preview = None
            memory_bundle = self._chat_memory(user_text, "icebreak" in proactive_kind)
            badge = memory_bundle.get("recall_badge")
            self.latest_recall_badge = badge
            await self.broadcast({"type": "memory_recall_badge", "badge": badge})

            # 5. 快脑流式生成与逐句语音推送
            tone = "care" if voice_emotion == "tired" else ""

            presence = self.companion.rapport.presence
            expressive = not (use_moss or is_proactive or force_photo or requested_slots) and self.blackboard.cognitive_load == "low"
            if expressive and not tone and presence.current() != "calm":
                tone = presence.current()

            async def _on_emotion(emotion: str, brain_provider: str) -> None:
                nonlocal tone
                if expressive and brain_provider != "local_affect":
                    emotion = presence.tone(emotion)
                if emotion == "warn" or voice_emotion != "tired":
                    tone = emotion
                await self.broadcast(
                    {
                        "type": "avatar_emotion",
                        "emotion": emotion,
                        "brain_provider": brain_provider,
                        "network_tier": self.fast_brain.network_tier,
                    }
                )

            reply_parts: list[str] = []
            # 双阶段并发流水线：LLM 边流式吐句，TTS 单工人顺序预合成（既与前端播放完全并行实现句间 0 空窗，又避免多线程同时抢占首句 CPU）
            sentence_q: asyncio.Queue[tuple[int, str, str, str | None, bool] | None] = asyncio.Queue()

            async def _produce_sentences() -> None:
                started = time.monotonic()
                try:
                    async for sentence, brain_provider in self.fast_brain.stream_reply(
                        user_text=user_text,
                        blackboard=self.blackboard,
                        working_context=self.companion.rapport.filter_history(prior_context),
                        memory_bundle=memory_bundle,
                        **({"preview": preview} if preview else {}),
                        media_snapshots=media_items or None,
                        on_emotion=_on_emotion,
                        moss_mode=use_moss,
                        male_buddy_mode=is_male_buddy,
                        personality=self.companion_personality,
                        character_name=str(p_state["character_name"]),
                        assistant_name=str(p_state.get("assistant_name", "")),
                        driver_address=str(p_state.get("driver_address", "")),
                        driver_address_mode=str(p_state.get("driver_address_mode", "rare")),
                        assistant_self_ref=str(p_state.get("assistant_self_ref", "auto")),
                        prompt_state_getter=lambda: self.current_prompt_state(
                            force_moss=hazard_moss,
                            user_query=user_text,
                        ),
                    ):
                        if not reply_parts:
                            logging.getLogger("uvicorn.error").info(
                                "llm_first_sentence turn=%s provider=%s elapsed_ms=%d",
                                turn_uid, brain_provider, (time.monotonic() - started) * 1000,
                            )
                        reply_parts.append(sentence)
                        s_idx = self.working_memory.add_planned_sentence(turn_uid, sentence)
                        now_moss = (
                            (self.tts.voice_preset == "moss")
                            or (self.companion_personality == "moss_scifi")
                            or hazard_moss
                        )
                        live_override = "moss" if now_moss else None
                        live_takeover = bool(now_moss and self.tts.voice_preset != "moss")
                        # 首句先上屏，后续字幕跟随播放队列
                        if s_idx == 0:
                            effective_style = live_override if live_override else self.tts.voice_preset
                            await self.broadcast(
                                {
                                    "type": "assistant_sentence",
                                    "turn_id": turn_uid,
                                    "sentence_index": 0,
                                    "text": sentence,
                                    "brain_provider": brain_provider,
                                    "network_tier": self.fast_brain.network_tier,
                                    "persona_stance": self.blackboard.persona_stance,
                                    "voice_style": effective_style,
                                    "moss_takeover": live_takeover,
                                }
                            )
                        await sentence_q.put((s_idx, sentence, brain_provider, live_override, live_takeover))
                finally:
                    await sentence_q.put(None)

            producer_task = self.spawn(_produce_sentences())
            try:
                while True:
                    item = await sentence_q.get()
                    if item is None:
                        break
                    s_idx, sentence, brain_provider, live_override, live_takeover = item
                    await self._stream_sentence_to_hud(
                        turn_uid=turn_uid,
                        sentence_index=s_idx,
                        sentence=sentence,
                        brain_provider=brain_provider,
                        voice_override=live_override,
                        moss_takeover=live_takeover,
                        send_subtitle=(s_idx != 0),
                        tone=tone,
                        **({"preview": preview} if preview and s_idx == 0 else {}),
                    )
                    if not self.clients and not is_proactive:
                        self.working_memory.ack_sentence(turn_uid, s_idx, sentence)
                await producer_task
            except asyncio.CancelledError:
                producer_task.cancel()
                raise

            if active_capsule_id is not None and reply_parts:
                full_ai_text = "".join(reply_parts)
                updated_cap = self.capsules.update_capsule_reflection(
                    active_capsule_id,
                    ai_reflection=full_ai_text,
                    vlm_summary=full_ai_text if media_items else "",
                )
                if updated_cap:
                    await self.broadcast({"type": "capsule_created", "capsule": updated_cap, "merged": True})

            self._generation_finished(is_proactive)
            if not is_proactive and active_capsule_id is None and reply_parts:
                loc_nm = (
                    self.blackboard.nearest_milestone["name"]
                    if self.blackboard.nearest_milestone
                    else self.blackboard.current_section
                )
                recorded_ev = self.timeline.record_dialogue_moment(
                    trip_day=self.blackboard.trip_day,
                    user_text=user_text,
                    assistant_text="".join(reply_parts),
                    location_name=loc_nm,
                    lat=self.blackboard.lat,
                    lng=self.blackboard.lng,
                    altitude_m=self.blackboard.altitude_m,
                    speed_kmh=self.blackboard.speed_kmh,
                    user_turn_uid=user_turn_uid,
                    assistant_turn_uid=turn_uid,
                    photo_path=media_items[0]["saved_path"] if media_items else "",
                    thumb_data_url=media_items[0]["data_url"] if media_items else "",
                )
                if recorded_ev is not None:
                    await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})
            elif active_capsule_id is not None:
                await self.broadcast({"type": "memory_sync", "overview": self.build_memory_overview()})

            self.trailmate_status = "idle"
            await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})

        except asyncio.CancelledError:
            self.asr_vad.wakeword.mark_ai_turn_finished(is_proactive=is_proactive)
            self.trailmate_status = "idle"
            raise
        except Exception as exc:
            # 失败时仅保留已经播放的句子。
            if is_proactive:
                self._playback = None
                self.working_memory.interrupt_active_turn()
            else:
                self.working_memory.finalize_active_turn()
            self.asr_vad.wakeword.mark_ai_turn_finished(is_proactive=is_proactive)
            self.trailmate_status = "idle"
            await self.broadcast({"type": "status", "copilot_status": "idle", "debug_note": str(exc)})

    def backfill_phone_gps(
        self,
        lat: float,
        lng: float,
        recorded_ts_sec: float,
        altitude_m: float | None = None,
        speed_kmh: float | None = None,
        heading_deg: float | None = None,
        satellites: int | None = None,
        fallback_altitude_m: float | None = None,
    ) -> dict[str, Any]:
        """
        弱网断流后浏览器 IndexedDB 队列补传的历史 GPS 点：
        - 不扰动当前 HUD 实时位置与仿真态，直接按原始时间戳写入黑匣子 `telemetry_logs`；
        - 与同时间附近 (±2s, ~11m) 已落库点自动去重，防止网络抖动重试重复入库。
        """
        from datetime import datetime as _dt

        from .memory import connect_memory_db

        alt = altitude_m if altitude_m is not None else fallback_altitude_m
        alt_val = round(float(alt), 1) if alt is not None else None
        rec_at = _dt.fromtimestamp(recorded_ts_sec).strftime("%Y-%m-%d %H:%M:%S")
        tier = getattr(self.fast_brain, "network_tier", "L1") or "L1"
        with connect_memory_db(settings.db_path) as conn:
            dup = conn.execute(
                """
                SELECT id FROM telemetry_logs
                WHERE trip_id = ?
                  AND ABS(strftime('%s', recorded_at) - strftime('%s', ?)) <= 2
                  AND ABS(lat - ?) < 1e-4 AND ABS(lng - ?) < 1e-4
                LIMIT 1
                """,
                (self.active_trip_id, rec_at, float(lat), float(lng)),
            ).fetchone()
            if dup:
                return {
                    "ok": True,
                    "gps_source": "phone_push_replay",
                    "backfilled": True,
                    "deduped": True,
                    "recorded_at": rec_at,
                }
            conn.execute(
                """
                INSERT INTO telemetry_logs (
                    recorded_at, trip_id, lat, lng, altitude_m, speed_kmh,
                    heading_deg, satellites, network_tier, is_simulated, trip_day
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0,
                    max(1,1+CAST(julianday(date(?))-julianday(?) AS INTEGER)))
                """,
                (
                    rec_at,
                    self.active_trip_id,
                    round(float(lat), 6),
                    round(float(lng), 6),
                    alt_val,
                    round(float(speed_kmh), 1) if speed_kmh is not None else None,
                    round(float(heading_deg), 1) if heading_deg is not None else None,
                    int(satellites) if satellites is not None else None,
                    tier, rec_at, self._cached_trip_profile["started_date"],
                ),
            )
            conn.commit()
        return {
            "ok": True,
            "gps_source": "phone_push_replay",
            "backfilled": True,
            "deduped": False,
            "recorded_at": rec_at,
        }


orchestrator = TrailMateOrchestrator()
agent_service = Supervisor(orchestrator, settings)
power = CabinPower(orchestrator)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _install_asyncio_exception_filter()
    await orchestrator.startup()
    power.state = "running"
    try:
        yield
    finally:
        if power.task and not power.task.done():
            await power.task
        await orchestrator.shutdown()


def _install_asyncio_exception_filter() -> None:
    """过滤 Windows ProactorEventLoop 对端关闭 keep-alive 连接时抛出的良性 ConnectionResetError 噪音。
    （asyncio _call_connection_lost 中 sock.shutdown 遇到 WinError 10054，不影响任何请求本身）
    """
    import logging as _logging

    for noisy in ("httpx", "httpcore"):
        _logging.getLogger(noisy).setLevel(_logging.WARNING)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    prev_handler = loop.get_exception_handler()

    def _filtered(loop_obj: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        msg = str(context.get("message") or "")
        if isinstance(exc, ConnectionResetError) and "_call_connection_lost" in msg:
            return
        if prev_handler is not None:
            prev_handler(loop_obj, context)
        else:
            loop_obj.default_exception_handler(context)

    loop.set_exception_handler(_filtered)


app = FastAPI(title="TrailMate Agent 2.0 Edge Host", version="2.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# 公网访问密码闸门（ACCESS_PASSWORD 留空时不拦截，本地开发零影响）
app.add_middleware(StandbyGate, power=power)
app.add_middleware(AccessGateMiddleware)
app.include_router(auth_router)
app.include_router(agent_router(agent_service))


app.get("/api/system/status")(power.status)
app.post("/api/system/{action}")(power.control)


@app.get("/api/health")
async def get_health(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    return {"ok": True, "hud": orchestrator.build_hud_state()}


@app.get("/api/diagnostics")
async def get_diagnostics(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    return {"ok": True, "preflight": build_preflight_report(orchestrator, port=orchestrator._active_http_port)}


@app.get("/api/llm/usage")
async def get_llm_usage(days: int = Query(7, ge=0, le=365), limit: int = Query(20, ge=0, le=200)) -> dict[str, Any]:
    return {"ok": True, **await usage_report(days, limit)}


@app.get("/api/llm/config")
async def get_llm_routing_config() -> dict[str, Any]:
    return {
        "ok": True,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
    }


@app.post("/api/llm/config")
async def post_llm_routing_config(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    payload = await request.json()
    if isinstance(payload, dict):
        orchestrator.llm_router.update_from_payload(payload)
    await orchestrator.fast_brain.ensure_local_ollama()
    if not orchestrator.llm_router.has_any_cloud_task_configured():
        orchestrator.fast_brain.network_tier = "L1" if orchestrator.fast_brain.ollama_ready else "L3"
        orchestrator.fast_brain.last_rtt_ms = 12 if orchestrator.fast_brain.ollama_ready else 9999
    else:
        await orchestrator.fast_brain.probe_network_once()
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {
        "ok": True,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
        "preflight": hud_state["preflight"],
    }


@app.post("/api/llm/test")
async def post_llm_test_connectivity(req: LLMTestRequest) -> dict[str, Any]:
    resolved_local = orchestrator.fast_brain._resolved_local_model or await orchestrator.fast_brain.ensure_local_ollama()
    return await orchestrator.llm_router.test_slot_connectivity(
        slot=req.slot,
        draft_slot=req.draft_slot,
        resolved_local_model=resolved_local,
        draft_slots=req.draft_slots,
        draft_connections=req.draft_connections,
    )


@app.post("/api/llm/connections")
async def post_upsert_llm_connection(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    payload = await request.json()
    saved_conn = orchestrator.llm_router.upsert_connection(payload if isinstance(payload, dict) else {})
    await orchestrator.fast_brain.ensure_local_ollama()
    if orchestrator.llm_router.has_any_cloud_task_configured():
        await orchestrator.fast_brain.probe_network_once()
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {
        "ok": True,
        "connection": saved_conn,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
        "preflight": hud_state["preflight"],
    }


@app.delete("/api/llm/connections/{conn_id}")
async def delete_llm_connection(conn_id: str, request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    removed = orchestrator.llm_router.delete_connection(conn_id)
    await orchestrator.fast_brain.ensure_local_ollama()
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {
        "ok": removed,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
        "preflight": hud_state["preflight"],
    }


@app.post("/api/llm/connections/models")
async def post_fetch_llm_connection_models(req: LLMConnectionQueryRequest) -> dict[str, Any]:
    res = await orchestrator.llm_router.fetch_connection_models(conn_id=req.conn_id, draft_conn=req.draft_conn)
    return {
        **res,
        "connections": orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models)["connections"],
    }


@app.post("/api/llm/connections/test")
async def post_test_llm_connection(req: LLMConnectionQueryRequest) -> dict[str, Any]:
    return await orchestrator.llm_router.test_connection(
        conn_id=req.conn_id,
        draft_conn=req.draft_conn,
        model_override=req.model,
    )


@app.get("/api/engines/config")
async def get_engines_config() -> dict[str, Any]:
    return {"ok": True, **orchestrator.get_engines_public_dict()}


@app.post("/api/engines/config")
async def post_engines_config(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    payload = await request.json()
    updated = await asyncio.to_thread(
        orchestrator.update_engines_from_payload,
        payload if isinstance(payload, dict) else {},
    )
    if "error" in updated:
        return {"ok": False, **updated}
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {
        "ok": True,
        **updated,
        "preflight": hud_state["preflight"],
    }


@app.post("/api/engines/tts/test")
async def post_test_tts_engine(req: TTSTestRequest) -> dict[str, Any]:
    import time as _time

    draft = req.draft_tts if isinstance(req.draft_tts, dict) else {}
    req_off_model = str(draft.get("preferred_offline_model") or orchestrator.tts.preferred_offline_model)
    reuse_loaded_offline = req_off_model == orchestrator.tts.preferred_offline_model
    temp_tts = TTSRouter(
        volc_appid=str(draft.get("volc_appid") if draft.get("volc_appid") is not None else orchestrator.tts.volc_appid),
        volc_access_token=(
            ""
            if draft.get("clear_volc_token") is True
            else (
                str(draft["volc_access_token"]).strip()
                if (draft.get("volc_access_token") and "****" not in str(draft.get("volc_access_token")))
                else orchestrator.tts.volc_access_token
            )
        ),
        volc_cluster=str(draft.get("volc_cluster") or orchestrator.tts.volc_cluster),
        volc_voice_type=str(draft.get("volc_voice_type") or orchestrator.tts.volc_voice_type),
        custom_remote_tts_url=str(
            draft.get("custom_remote_tts_url")
            if draft.get("custom_remote_tts_url") is not None
            else orchestrator.tts.custom_remote_tts_url
        ),
        sherpa_tts_dir="" if reuse_loaded_offline else str(orchestrator.tts.sherpa_tts_dir or settings.sherpa_tts_model_dir),
        voice_preset=str(draft.get("voice_preset") or orchestrator.tts.voice_preset),
        lexicon_path=settings.tts_lexicon_path,
    )
    if reuse_loaded_offline:
        temp_tts.sherpa_tts_dir = orchestrator.tts.sherpa_tts_dir
        temp_tts._offline_tts = orchestrator.tts._offline_tts
        temp_tts._tts_lock = orchestrator.tts._tts_lock
        temp_tts._is_kokoro = orchestrator.tts._is_kokoro
        temp_tts.sherpa_tts_ready = orchestrator.tts.sherpa_tts_ready
        temp_tts.active_offline_model_dir = orchestrator.tts.active_offline_model_dir
    temp_tts.apply_engine_settings(draft)

    t0 = _time.perf_counter()
    chunks: list[bytes] = []
    used_mime = "audio/wav"
    used_prov = ""
    try:
        # Report first-packet latency but let the user audition the entire WAV.
        async for audio_b, mime, prov in temp_tts.synthesize_sentence_stream(req.text, network_tier="L1"):
            if not audio_b:
                continue
            if not chunks:
                latency_ms = int((_time.perf_counter() - t0) * 1000)
            chunks.append(audio_b)
            used_mime = mime.split(";")[0]
            used_prov = prov
            if ";part=1" not in mime:
                break
        if len(chunks) > 1 and used_mime == "audio/wav":
            import io
            import wave

            merged = io.BytesIO()
            with wave.open(merged, "wb") as dest:
                for idx, packet in enumerate(chunks):
                    with wave.open(io.BytesIO(packet), "rb") as src:
                        if idx == 0:
                            dest.setparams(src.getparams())
                        dest.writeframesraw(src.readframes(src.getnframes()))
            chunks = [merged.getvalue()]
        if not chunks:
            latency_ms = int((_time.perf_counter() - t0) * 1000)
            return {"ok": False, "latency_ms": latency_ms, "error": "未生成有效音频，请检查所选语音引擎或下载离线 Kokoro 模型"}
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "provider": used_prov,
            "mime": used_mime,
            "audio_b64": base64.b64encode(chunks[0]).decode("ascii"),
        }
    except Exception as exc:
        latency_ms = int((_time.perf_counter() - t0) * 1000)
        return {"ok": False, "latency_ms": latency_ms, "error": str(exc)[:120]}


@app.post("/api/engines/weather/test")
async def test_weather_order(request: Request) -> dict[str, Any]:
    from .roadbook.weather import weather_brief

    ext = await request.json()
    try:
        key = "" if ext.get("clear_amap_key") else (ext.get("amap_web_key") or settings.amap_web_key)
        repo = RoadbookRepository(settings.db_path, amap_key=key)
        router = repo.weather.updated(orchestrator.roadbook.weather.options()).updated(ext)
    except (ValueError, TypeError, AttributeError):
        return {"ok": False, "error": "请检查优先级与和风 API Host"}
    live = await router.current(30.05, 101.96, "康定", adcode="513301")
    if not live:
        return {"ok": False, "error": "没有可用天气服务，请检查启用状态、密钥和网络"}
    return {"ok": True, "summary": weather_brief(live)}


@app.post("/api/engines/amap/test")
async def post_test_amap_key(req: AmapTestRequest) -> dict[str, Any]:
    import time as _time
    import httpx as _httpx

    cand_key = req.amap_web_key.strip()
    if not cand_key or "****" in cand_key:
        cand_key = (settings.amap_web_key or "").strip()
    if not cand_key or cand_key.startswith("your-"):
        return {"ok": False, "error": "请先输入高德开放平台 Web 服务 Key"}

    t0 = _time.perf_counter()
    try:
        async with _httpx.AsyncClient(trust_env=False, timeout=6.0) as hc:
            r = await hc.get(
                "https://restapi.amap.com/v3/weather/weatherInfo",
                params={"key": cand_key, "city": req.city or "513301", "extensions": "base"},
            )
            data = r.json()
        latency_ms = int((_time.perf_counter() - t0) * 1000)
        if str(data.get("status")) == "1" and data.get("lives"):
            live = data["lives"][0]
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "summary": f"{live.get('city','康定')} {live.get('weather','')} {live.get('temperature','')}°C",
            }
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "error": f"高德返回：{data.get('info') or 'Key 无效或类型非 Web 服务'}",
        }
    except Exception as exc:
        latency_ms = int((_time.perf_counter() - t0) * 1000)
        return {"ok": False, "latency_ms": latency_ms, "error": str(exc)[:96]}


@app.post("/api/diagnostics/announce")
async def post_diagnostics_announce(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    report = await orchestrator.announce_startup_preflight_if_needed(force=True)
    return {"ok": True, "preflight": report}


def _to_opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        s = str(val).strip()
        if s.startswith("%"):  # GPSLogger 未锁星时的原始占位符如 %ALT
            return None
        f = float(s)
        return f if math.isfinite(f) else None
    except Exception:
        return None


@app.api_route("/api/gps/push", methods=["GET", "POST"])
async def push_phone_gps(request: Request):
    """
    通用手机离线北斗/GPS 局域网直推接口：
    同时兼容 Android GPSLogger (GET/POST query)、Traccar Client (OsmAnd 协议)、鸿蒙/iOS 快捷指令 JSON 直推。
    """
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)

    merged: dict[str, Any] = dict(request.query_params)
    if request.method == "POST":
        ctype = (request.headers.get("content-type") or "").lower()
        try:
            if "application/json" in ctype:
                body = await request.json()
                if isinstance(body, dict):
                    merged.update(body)
            elif "form" in ctype:
                form = await request.form()
                merged.update(dict(form))
            else:
                raw_bytes = await request.body()
                if raw_bytes:
                    import json as _json

                    body = _json.loads(raw_bytes.decode("utf-8"))
                    if isinstance(body, dict):
                        merged.update(body)
        except Exception:
            pass

    lat = _to_opt_float(merged.get("lat") if "lat" in merged else merged.get("latitude"))
    lng = _to_opt_float(
        merged.get("lng")
        if "lng" in merged
        else (merged.get("lon") if "lon" in merged else merged.get("longitude"))
    )

    if lat is None or lng is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "invalid_or_missing_lat_lng"},
        )

    alt = _to_opt_float(
        merged.get("alt")
        if "alt" in merged
        else (merged.get("altitude_m") if "altitude_m" in merged else merged.get("altitude"))
    )

    speed_kmh = _to_opt_float(merged.get("speed_kmh"))
    if speed_kmh is None:
        raw_spd = _to_opt_float(merged.get("spd") if "spd" in merged else merged.get("speed"))
        if raw_spd is not None:
            unit = str(merged.get("unit") or "").lower()
            if unit == "kmh":
                speed_kmh = raw_spd
            elif unit == "knots" or ("id" in merged and "device" not in merged and "spd" not in merged):
                # Traccar Client (OsmAnd 默认协议) speed 单位为节 (knots)
                speed_kmh = raw_spd * 1.852
            else:
                # Android GPSLogger (%SPD) 与 HTML5 Geolocation 默认单位均为 m/s
                speed_kmh = raw_spd * 3.6

    hdg = _to_opt_float(
        merged.get("hdg")
        if "hdg" in merged
        else (
            merged.get("heading_deg")
            if "heading_deg" in merged
            else (merged.get("bearing") if "bearing" in merged else merged.get("dir"))
        )
    )
    sat_f = _to_opt_float(merged.get("sat") if "sat" in merged else merged.get("satellites"))
    sat = int(round(sat_f)) if sat_f is not None else None
    device_id = str(merged.get("device") or merged.get("id") or "mobile")[:24]

    # Older HUDs send this sample to the live endpoint. Never ingest or archive it.
    if device_id == "mobile_gps_test":
        return {"ok": True, "test_only": True, "altitude_m": alt}

    if orchestrator.gps.mode == "simulation":
        return {"ok": False, "ignored": True, "reason": "simulation"}

    from .roadbook.terrain import read_elevation

    valid = str(merged.get("altitude_valid")).lower()
    if valid in {"false", "0"} or (alt == 0 and valid not in {"true", "1"}):
        alt = None
    terrain_alt = None
    fallback_alt: float | None = None
    if alt is None:
        terrain_alt = await asyncio.to_thread(read_elevation, settings.db_path.parent / "terrain", lat, lng)
    if alt is None and terrain_alt is None:
        fallback_alt = await asyncio.to_thread(orchestrator.roadbook.nearby_altitude, lat, lng)

    # 弱网断点续传：浏览器 IndexedDB 队列补传的带时间戳历史点位（超过 15s 视为离线回放）
    ts_raw = merged.get("ts") if "ts" in merged else merged.get("timestamp")
    if ts_raw is None:
        ts_raw = merged.get("time")
    ts_sec = _to_opt_float(ts_raw)
    if ts_sec is not None:
        # 兼容毫秒时间戳 (13 位) 与秒级时间戳 (10 位)
        if ts_sec > 1e11:
            ts_sec /= 1000.0
        now_sec = time.time()
        if ts_sec < 1577836800.0 or ts_sec > now_sec + 300.0:
            ts_sec = None
    if ts_sec is not None and (time.time() - ts_sec) > 15.0:
        return orchestrator.backfill_phone_gps(
            lat=lat,
            lng=lng,
            recorded_ts_sec=ts_sec,
            altitude_m=alt,
            speed_kmh=speed_kmh,
            heading_deg=hdg,
            satellites=sat,
            fallback_altitude_m=terrain_alt if terrain_alt is not None else fallback_alt,
        )

    res = orchestrator.gps.ingest_phone_gps(
        lat=lat,
        lng=lng,
        altitude_m=alt,
        speed_kmh=speed_kmh,
        heading_deg=hdg,
        satellites=sat,
        accuracy_m=_to_opt_float(merged.get("accuracy", merged.get("accuracy_m"))),
        device_id=device_id,
        terrain_altitude_m=terrain_alt,
        fallback_altitude_m=fallback_alt,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return res


@app.post("/api/speech/onset")
async def post_speech_onset() -> dict[str, Any]:
    return await orchestrator.handle_speech_onset()


@app.post("/api/chat")
async def post_chat(req: ChatRequest) -> dict[str, Any]:
    await orchestrator.submit_dialogue(
        req.text,
        force_photo=req.capture_photo,
        camera_slots=req.camera_slots,
        is_proactive=False,
    )
    return {"accepted": True}


@app.post("/api/interrupt")
async def post_interrupt() -> dict[str, Any]:
    trunc = await orchestrator.user_interrupt()
    return {"interrupted": True, "turn_alignment": trunc}


@app.get("/api/camera/devices")
async def get_camera_devices(refresh: bool = False) -> dict[str, Any]:
    """列出主机直连摄像头设备与各机位当前配置，供设置面板选择摄像头。"""
    res = await orchestrator.camera_rig.list_camera_devices(force_refresh=refresh)
    return {"ok": True, **res}


@app.get("/api/camera/preview")
async def get_camera_preview(slot: str = "front", width: int = 480, stream: bool = False) -> Response:
    """设置面板摄像头实时预览帧（不落盘、不广播、不触发手账胶囊）。"""
    if slot not in orchestrator.camera_rig.available_slots:
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    max_w = max(240, min(960, int(width or 480)))
    nearest_name = (
        orchestrator.blackboard.nearest_milestone["name"]
        if orchestrator.blackboard.nearest_milestone
        else orchestrator.blackboard.current_section or "沿途"
    )
    params = dict(
        slot=slot,
        lat=orchestrator.blackboard.lat,
        lng=orchestrator.blackboard.lng,
        altitude_m=orchestrator.blackboard.altitude_m,
        milestone_name=nearest_name,
        max_width=max_w,
    )
    if stream:
        return StreamingResponse(
            orchestrator.camera_rig.preview_stream(**params),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    data, is_live = await orchestrator.camera_rig.preview_jpeg(**params)
    if data is None:
        return Response(status_code=204, headers={"Cache-Control": "no-store", "X-Camera-Live": "0"})
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Camera-Live": "1" if is_live else "0"},
    )


@app.post("/api/camera/select")
async def post_camera_select(req: CameraSelectRequest) -> dict[str, Any]:
    """设置面板切换某机位摄像头（物理索引 / 仿真画面 / 视频文件），热生效并持久化。"""
    res = await orchestrator.camera_rig.set_slot_source(req.slot, req.source)
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {**res, "preflight": hud_state.get("preflight")}


@app.post("/api/camera/snap")
async def post_camera_snap(req: CameraSnapRequest | None = None) -> dict[str, Any]:
    orchestrator._sync_blackboard()
    if orchestrator.blackboard.no_photo_zone:
        return {"ok": False, "error": "no_photo_zone", "message": "禁拍区域已暂停拍摄"}
    nearest_name = (
        orchestrator.blackboard.nearest_milestone["name"]
        if orchestrator.blackboard.nearest_milestone
        else orchestrator.blackboard.current_section or "沿途"
    )
    slots = (req.slots if req and req.slots else ["front"])
    views = await orchestrator.camera_rig.capture_views(
        slots=slots,
        lat=orchestrator.blackboard.lat,
        lng=orchestrator.blackboard.lng,
        altitude_m=orchestrator.blackboard.altitude_m,
        milestone_name=nearest_name,
        trip_day=orchestrator.blackboard.trip_day,
        prefer_onset_latch=True,
    )
    snap = views[0]
    orchestrator.latest_snapshot = snap
    await orchestrator.broadcast(
        {
            "type": "window_snapshot",
            "data_url": snap["data_url"],
            "filename": snap["filename"],
            "altitude_m": snap["altitude_m"],
            "milestone_name": snap["milestone_name"],
            "size_kb": snap["size_kb"],
            "camera_slot": snap["camera_slot"],
            "used_onset_latch": snap["used_onset_latch"],
            "all_views": [
                {
                    "camera_slot": m["camera_slot"],
                    "data_url": m["data_url"],
                    "captured_at": m["captured_at"],
                    "used_onset_latch": m["used_onset_latch"],
                }
                for m in views
            ],
        }
    )
    return {
        "ok": True,
        "filename": snap["filename"],
        "size_kb": snap["size_kb"],
        "data_url": snap["data_url"],
        "camera_slot": snap["camera_slot"],
        "used_onset_latch": snap["used_onset_latch"],
        "views": views,
    }


@app.post("/api/sim/parking")
async def simulate_parking(seconds: int = 180):
    gps = orchestrator.gps
    if gps.mode == "real" or gps.state.gps_source != "mock_g318" or gps.is_phone_push_active():
        return {"ok": False, "note": "仅桌面仿真可用，真实定位未改变"}
    if seconds not in (0, 30, 180, 1200, 3600, 28800):
        return {"ok": False, "note": "不支持该停留时间"}
    gps.mock_parked = seconds > 0
    gps.step_simulation_once(tick_sec=0)
    orchestrator._sync_blackboard()
    parking = orchestrator.parking
    parking.tick(orchestrator.blackboard, "mock_g318")
    if seconds:
        parking.simulate_stop(orchestrator.blackboard, seconds)
    orchestrator.drives.tick(orchestrator.blackboard, parking, time.time())
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return {"ok": True, "parking": parking.hud()}


@app.post("/api/gps/mode")
async def set_gps_mode(req: GPSModeRequest) -> dict[str, Any]:
    try:
        path = settings.trips_dir / "gps_mode.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(req.model_dump_json(), encoding="utf-8")
        temp.replace(path)
    except OSError:
        return {"ok": False, "note": "无法保存定位模式，已保留原设置"}
    orchestrator.gps.set_mode(req.mode)
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return {"ok": True, "mode": req.mode}


@app.post("/api/sim/control")
async def post_sim_control(req: SimControlRequest) -> dict[str, Any]:
    if orchestrator.gps.mode == "real":
        return {"ok": False, "note": "请先在发车自检中开启仿真定位"}
    if req.scenario == "active_route":
        if not orchestrator._sync_gps_active_route(activate=False)["ready"]:
            return {"ok": False, "note": "暂无规划路线，可以选择公路等仿真场景。"}
    orchestrator.gps.mock_parked = False
    info = orchestrator.gps.set_simulation(
        req.scenario,
        req.speed_multiplier,
        sync_default_day=req.sync_default_day,
    )
    if req.sync_default_day:
        get_or_set_trip_day(settings.db_path, orchestrator.active_trip_id, new_day=info["trip_day"])
        orchestrator._refresh_trip_profile_cache()
    orchestrator.gps.set_forced_network_tier(req.forced_network_tier)
    orchestrator._sync_blackboard()
    return {"ok": True, **info, "forced_network_tier": orchestrator.gps.state.forced_network_tier}


@app.get("/api/sim/video_source")
async def get_sim_video_source() -> dict[str, Any]:
    return {
        "ok": True,
        "video_replay": orchestrator.camera_rig.get_video_replay_status(),
        "live_cameras": orchestrator.camera_rig.live_uvc_slots,
        "scout_report": orchestrator.vision_scout.last_scout_report,
    }


@app.post("/api/sim/video_source")
async def post_sim_video_source(req: SimVideoSourceRequest) -> dict[str, Any]:
    """动态挂载或卸载真实行车 `.mp4` 视频源用于桌面回放与主动搭话调参。"""
    if req.reset_scout_memory:
        orchestrator.vision_scout.reset_session_state()
    res = await orchestrator.camera_rig.mount_video_source(
        slot=req.slot,
        video_path=req.video_path,
        speed_multiplier=req.speed_multiplier,
        start_sec=req.start_sec,
        loop=req.loop,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return res


@app.post("/api/trip/advance_day")
async def post_advance_day(req: AdvanceDayRequest) -> dict[str, Any]:
    return await orchestrator.advance_trip_day(target_day=req.target_day, scenario=req.scenario)


@app.get("/api/agent/memory")
async def get_agent_memory() -> dict[str, Any]:
    return {"ok": True, **orchestrator.build_memory_overview()}


@app.post("/api/agent/consolidate")
async def post_agent_consolidate() -> dict[str, Any]:
    stats = await orchestrator.slow_brain.consolidate_recent_dialogue(use_llm_enhancement=True)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, **stats}


@app.post("/api/journal/export")
async def post_export_journal() -> dict[str, Any]:
    out_path = orchestrator.capsules.export_trip_journal_markdown()
    return {
        "ok": True,
        "path": str(out_path),
        "markdown": out_path.read_text(encoding="utf-8"),
    }


@app.get("/api/journal/download_zip")
async def get_download_journal_zip(trip_id: str | None = None) -> Response:
    tid = (trip_id or orchestrator.active_trip_id).strip()
    zip_bytes, filename = orchestrator.trip_manager.build_journal_zip_bundle(tid)
    encoded_fn = quote(filename)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"roadtrip_journal.zip\"; filename*=UTF-8''{encoded_fn}",
            "Cache-Control": "no-store",
        },
    )


# ==================== V4 通用多旅程管理、提示词攻略导入、时间轴与手账删改、视觉观察哨联调接口 ====================


@app.get("/api/trips")
async def get_trips_list() -> dict[str, Any]:
    prof = orchestrator._refresh_trip_profile_cache()
    return {
        "ok": True,
        "active_trip_id": orchestrator.active_trip_id,
        "active_profile": prof,
        "trips": orchestrator.trip_manager.list_trips(),
        "archive_stats": orchestrator.archiver.get_archive_stats(
            orchestrator.active_trip_id,
            orchestrator.blackboard.trip_day,
            prof["archive_dir"],
        ),
    }


@app.post("/api/trips/create")
async def post_create_trip(req: TripCreateRequest) -> dict[str, Any]:
    new_prof = await orchestrator.trip_manager.create_new_trip(
        trip_title=req.trip_title,
        origin_name=req.origin_name,
        destination_name=req.destination_name,
        vehicle_name=req.vehicle_name,
        template_id=req.template_id,
        started_date=req.started_date,
        custom_persona_prompt=req.custom_persona_prompt,
        custom_guide_doc=req.custom_guide_doc,
        route_mode=req.route_mode,
    )
    await orchestrator.interrupt_speaking()
    orchestrator.switch_active_trip_context(new_prof["trip_id"])
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {
        "ok": True,
        "active_trip_id": orchestrator.active_trip_id,
        "active_profile": new_prof,
        "trips": orchestrator.trip_manager.list_trips(),
    }


@app.post("/api/trips/temporary")
async def temporary_destination(request: Request):
    data = await request.json()
    if not isinstance(data, dict) or data.get("trip_id") != orchestrator.active_trip_id:
        return {"ok": False, "message": "旅程已切换，请刷新后再试。"}
    name = data.get("name")
    if not isinstance(name, str) or len(name) > 60:
        return {"ok": False, "message": "请输入临时目的地名称。"}
    stop = orchestrator.temporary
    revision = stop.revision
    message = await orchestrator.temporary_destination(name.strip())
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return {"ok": stop.revision != revision, "message": message}


@app.post("/api/trips/switch")
async def post_switch_trip(req: TripSwitchRequest) -> dict[str, Any]:
    await orchestrator.interrupt_speaking()
    prof = orchestrator.switch_active_trip_context(req.trip_id)
    await orchestrator.maybe_auto_rollover_calendar_day()
    prof = orchestrator._cached_trip_profile
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {
        "ok": True,
        "active_trip_id": orchestrator.active_trip_id,
        "active_profile": prof,
        "trips": orchestrator.trip_manager.list_trips(),
    }


@app.post("/api/trips/profile")
async def post_update_trip_profile(request: Request) -> dict[str, Any]:
    patch = await request.json()
    if not isinstance(patch, dict):
        return {"ok": False, "error": "invalid_payload"}
    tid = str(patch.get("trip_id") or orchestrator.active_trip_id).strip()
    prof = orchestrator.trip_manager.update_trip_profile(tid, patch)
    if tid == orchestrator.active_trip_id:
        orchestrator._refresh_trip_profile_cache()
        orchestrator.blackboard.trip_day = int(prof["current_day"])
        orchestrator.gps.set_trip_day(int(prof["current_day"]))
        await orchestrator.maybe_auto_rollover_calendar_day()
        prof = orchestrator._refresh_trip_profile_cache()
        orchestrator._sync_blackboard()
        await orchestrator.broadcast(orchestrator.build_hud_state())
        await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {
        "ok": True,
        "active_profile": prof,
        "trips": orchestrator.trip_manager.list_trips(),
        "archive_stats": orchestrator.archiver.get_archive_stats(
            orchestrator.active_trip_id,
            orchestrator.blackboard.trip_day,
            prof["archive_dir"],
        ),
    }


@app.post("/api/trips/template")
async def post_apply_trip_template(req: TripTemplateRequest) -> dict[str, Any]:
    prof = await orchestrator.trip_manager.apply_builtin_template(orchestrator.active_trip_id, req.template_id)
    orchestrator._refresh_trip_profile_cache()
    orchestrator._sync_blackboard()
    orchestrator.timeline.record_event(
        trip_day=orchestrator.blackboard.trip_day,
        event_type="route_change",
        title=f"🗺️ 切换路线模板：{prof['trip_title']}",
        summary=prof["route_summary"],
        location_name=prof["origin_name"],
        lat=orchestrator.blackboard.lat,
        lng=orchestrator.blackboard.lng,
        altitude_m=orchestrator.blackboard.altitude_m,
        speed_kmh=orchestrator.blackboard.speed_kmh,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, "active_profile": prof}


@app.post("/api/trips/prefetch_corridor")
async def post_prefetch_trip_corridor() -> dict[str, Any]:
    """出发前一键沿当前旅程规划走廊预囤离线补给包（油站/快充/医院/修车厂 + 沿途24h天气）。"""
    res = await orchestrator.trip_manager.prefetch_trip_corridor(orchestrator.active_trip_id)
    prof = orchestrator._refresh_trip_profile_cache()
    orchestrator._sync_blackboard()
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {**res, "active_profile": prof}


@app.post("/api/trips/reset")
@app.post("/api/trip/reset")
async def post_reset_current_trip(req: TripResetRequest | None = None) -> dict[str, Any]:
    dep_date = req.started_date if req else None
    clear_facts = bool(req.clear_companion_facts) if req else False
    await orchestrator.interrupt_speaking()
    prof = orchestrator.trip_manager.reset_trip_for_departure(
        trip_id=orchestrator.active_trip_id,
        started_date=dep_date,
        clear_companion_facts=clear_facts,
    )
    orchestrator.reset_companion()
    orchestrator.drives = DailyDrives(orchestrator.timeline)
    orchestrator.temporary = TemporaryStop(orchestrator.roadbook, orchestrator.active_trip_id)
    orchestrator.working_memory.restore_recent_from_db()
    orchestrator.blackboard.recent_capsule_id = None
    orchestrator.blackboard.trip_day = 1
    orchestrator.gps.set_trip_day(1)
    orchestrator.latest_snapshot = None
    orchestrator.latest_recall_badge = None
    orchestrator._refresh_trip_profile_cache()
    orchestrator._sync_blackboard()
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {
        "ok": True,
        "active_profile": prof,
        "overview": orchestrator.build_memory_overview(),
    }


@app.patch("/api/capsules/{capsule_id}")
async def patch_capsule_item(capsule_id: int, req: CapsulePatchRequest) -> dict[str, Any]:
    updated = orchestrator.capsules.update_capsule(
        capsule_id=capsule_id,
        user_raw_text=req.user_raw_text,
        nearest_milestone=req.nearest_milestone,
        tags=req.tags,
    )
    if not updated:
        return {"ok": False, "error": "capsule_not_found"}
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, "capsule": updated}


@app.delete("/api/capsules/{capsule_id}")
async def delete_capsule_item(capsule_id: int) -> dict[str, Any]:
    ok = orchestrator.capsules.delete_capsule(capsule_id)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": ok}


@app.get("/api/driving/day")
async def get_driving_day() -> dict[str, Any]:
    return await asyncio.to_thread(day_summary, settings.db_path, orchestrator.active_trip_id,
                                   orchestrator.blackboard.trip_day)


@app.get("/api/timeline")
async def get_timeline_events(trip_day: int | None = None, limit: int = 50) -> dict[str, Any]:
    return {
        "ok": True,
        "trip_id": orchestrator.active_trip_id,
        "events": orchestrator.timeline.list_events(trip_day=trip_day, limit=limit),
    }


@app.delete("/api/timeline/{event_id}")
async def delete_timeline_event_item(event_id: int) -> dict[str, Any]:
    ok = orchestrator.timeline.delete_event(event_id)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": ok}


@app.get("/api/triggers")
async def get_custom_triggers() -> dict[str, Any]:
    return {
        "ok": True,
        "items": orchestrator.gatekeeper.list_custom_triggers(orchestrator.active_trip_id, include_fired=True),
    }


@app.post("/api/triggers")
async def post_create_custom_trigger(req: CustomTriggerCreateRequest) -> dict[str, Any]:
    item = await orchestrator.add_reminder(
        trigger_kind=req.trigger_kind,
        remind_message=req.remind_message,
        delay_minutes=req.delay_minutes,
        clock_hhmm=req.clock_hhmm,
        target_place=req.target_place,
        radius_km=req.radius_km,
        altitude_threshold_m=req.altitude_threshold_m,
        altitude_direction=req.altitude_direction,
    )
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": bool(item), "item": item}


@app.delete("/api/triggers/{trigger_id}")
async def delete_custom_trigger_item(trigger_id: int) -> dict[str, Any]:
    ok = orchestrator.gatekeeper.delete_custom_trigger(orchestrator.active_trip_id, trigger_id)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": ok}


@app.post("/api/scout/demo")
async def post_scout_demo(req: ScoutDemoRequest) -> dict[str, Any]:
    res = await orchestrator.vision_scout.trigger_simulated_maneuver(req.kind)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return {"ok": True, **res}


@app.get("/api/dashboard/overview")
async def get_dashboard_overview(trip_day: int | None = None) -> dict[str, Any]:
    """全景数据与足迹看板聚合接口：返回轨迹足迹、高德真实路网几何、KPI 极值、事件分布、延时底片/大片与账本续航。"""
    orchestrator._sync_blackboard()
    prof = orchestrator._refresh_trip_profile_cache()
    parking = orchestrator.parking
    await orchestrator.trip_manager.compute_and_cache_driving_route(parking.trip)
    key = parking.memory_key()
    daily = await asyncio.to_thread(parking.read_memory, key)
    if parking is not orchestrator.parking or parking.memory_key()[:2] != key[:2]:
        return {"ok": False, "error": "context_changed"}
    analytics = orchestrator.trip_manager.build_dashboard_analytics(
        trip_id=orchestrator.active_trip_id,
        trip_day=trip_day,
        max_track_points=720,
    )
    driven_km = None if trip_day is not None else float((analytics.get("kpis") or {}).get("driven_km") or 0.0)
    return {
        "ok": True,
        "trip_id": orchestrator.active_trip_id,
        "current_day": orchestrator.blackboard.trip_day,
        "daily": {**daily.overview(), "simulated": key[0]},
        "parking": orchestrator.parking.overview(trip_day or orchestrator.blackboard.trip_day),
        "companion": orchestrator.companion.overview(trip_day or orchestrator.blackboard.trip_day),
        "current_pos": {
            "lat": orchestrator.blackboard.lat,
            "lng": orchestrator.blackboard.lng,
            "altitude_m": orchestrator.blackboard.altitude_m,
            "speed_kmh": orchestrator.blackboard.speed_kmh,
            "heading_deg": orchestrator.blackboard.heading_deg,
            "section_name": orchestrator.blackboard.current_section,
            "temporary_stop": orchestrator.blackboard.temporary_stop,
            "dist_to_dest_km": orchestrator.blackboard.dist_to_lhasa_km,
            "destination_name": prof["destination_name"],
            "cruise_mode": prof["route_mode"] == "cruise",
        },
        "archive_stats": orchestrator.archiver.get_archive_stats(
            orchestrator.active_trip_id,
            orchestrator.blackboard.trip_day,
            prof["archive_dir"],
        ),
        "ledger_summary": orchestrator.get_live_ledger_summary(current_driven_km=driven_km),
        "timelapse_videos": orchestrator.media_studio.list_videos(orchestrator.active_trip_id),
        "capsules": orchestrator.capsules.list_capsules(limit=60, trip_day=trip_day),
        "chronicles": orchestrator.recall.list_chronicles(),
        "companion_memories": orchestrator.recall.list_companion_memories(),
        "custom_triggers": orchestrator.gatekeeper.list_custom_triggers(orchestrator.active_trip_id, include_fired=True),
        **analytics,
    }


@app.get("/api/expenses")
async def get_trip_expenses() -> dict[str, Any]:
    return {"ok": True, **orchestrator.get_live_ledger_summary()}


@app.post("/api/expenses")
async def post_create_trip_expense(req: ExpenseCreateRequest) -> dict[str, Any]:
    loc_nm = (
        orchestrator.blackboard.nearest_milestone["name"]
        if orchestrator.blackboard.nearest_milestone
        else orchestrator.blackboard.current_section
    )
    res = orchestrator.ledger.record_entry(
        trip_id=orchestrator.active_trip_id,
        trip_day=int(req.trip_day or orchestrator.blackboard.trip_day),
        category=req.category,
        amount_cny=req.amount_cny,
        title=req.title,
        note=req.note,
        location_name=loc_nm,
        lat=orchestrator.blackboard.lat,
        lng=orchestrator.blackboard.lng,
        remaining_range_km=req.remaining_range_km,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, **res, "ledger_summary": orchestrator.get_live_ledger_summary()}


@app.post("/api/expenses/range")
async def post_update_vehicle_range(req: RangeUpdateRequest) -> dict[str, Any]:
    r_stat = orchestrator.ledger.update_remaining_range(
        trip_id=orchestrator.active_trip_id,
        remaining_range_km=req.remaining_range_km,
        full_range_km=req.full_range_km,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, "range_status": r_stat, "ledger_summary": orchestrator.get_live_ledger_summary()}


@app.delete("/api/expenses/{expense_id}")
async def delete_trip_expense(expense_id: int) -> dict[str, Any]:
    deleted = orchestrator.ledger.delete_entry(orchestrator.active_trip_id, expense_id)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": deleted, "ledger_summary": orchestrator.get_live_ledger_summary()}


@app.post("/api/timelapse/synthesize")
async def post_synthesize_timelapse_video(req: TimelapseSynthesizeRequest) -> dict[str, Any]:
    prof = orchestrator._refresh_trip_profile_cache()
    nearest_place = (
        orchestrator.blackboard.nearest_milestone["name"]
        if orchestrator.blackboard.nearest_milestone
        else orchestrator.blackboard.current_section
    )
    res = await orchestrator.media_studio.synthesize_timelapse_mp4(
        trip_id=orchestrator.active_trip_id,
        trip_title=prof["trip_title"],
        trip_day=req.trip_day,
        fps=req.fps,
        archive_dir_override=str(prof["archive_dir"]),
        archiver=orchestrator.archiver,
        camera_rig=orchestrator.camera_rig,
        fallback_telemetry=orchestrator.gps.state.to_dict(),
        fallback_place=nearest_place,
    )
    if res.get("ok"):
        await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {**res, "timelapse_videos": orchestrator.media_studio.list_videos(orchestrator.active_trip_id)}


@app.get("/api/media/video/{video_id}")
async def get_timelapse_video_stream(video_id: int, download: int = 0):
    rec = orchestrator.media_studio.get_video_record(video_id)
    if not rec:
        return JSONResponse(status_code=404, content={"ok": False, "error": "video_not_found"})
    fp = Path(str(rec["file_path"]))
    headers: dict[str, str] = {}
    if download:
        encoded = quote(fp.name)
        headers["Content-Disposition"] = f"attachment; filename=\"timelapse_reel.mp4\"; filename*=UTF-8''{encoded}"
    return FileResponse(str(fp), media_type="video/mp4", headers=headers)


@app.delete("/api/media/video/{video_id}")
async def delete_timelapse_video(video_id: int) -> dict[str, Any]:
    deleted = orchestrator.media_studio.delete_video(orchestrator.active_trip_id, video_id)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": deleted, "timelapse_videos": orchestrator.media_studio.list_videos(orchestrator.active_trip_id)}


@app.post("/api/media/import_external")
async def post_import_external_photos(
    files: list[UploadFile] = File(...),
    trip_day: int | None = Form(None),
    client_mtimes: str = Form("[]"),
    caption: str = Form(""),
) -> dict[str, Any]:
    prof = orchestrator._refresh_trip_profile_cache()
    try:
        mtimes_list = json.loads(client_mtimes) if client_mtimes else []
    except Exception:
        mtimes_list = []

    uploads_payload: list[dict[str, Any]] = []
    for i, uf in enumerate(files[:30]):
        data = await uf.read()
        if not data:
            continue
        mt = mtimes_list[i] if (isinstance(mtimes_list, list) and i < len(mtimes_list)) else None
        uploads_payload.append(
            {
                "filename": uf.filename or f"camera_{i + 1}.jpg",
                "content": data,
                "client_mtime_ms": mt,
            }
        )

    if not uploads_payload:
        return {"ok": False, "error": "未收到有效的图片文件"}

    res = await orchestrator.media_studio.import_external_photos(
        trip_id=orchestrator.active_trip_id,
        default_day=int(trip_day or orchestrator.blackboard.trip_day),
        started_date=str(prof["started_date"]),
        uploads=uploads_payload,
        capsule_service=orchestrator.capsules,
        timeline_service=orchestrator.timeline,
        roadbook=orchestrator.roadbook,
        fallback_pos={
            "lat": orchestrator.blackboard.lat,
            "lng": orchestrator.blackboard.lng,
            "altitude_m": orchestrator.blackboard.altitude_m,
            "speed_kmh": orchestrator.blackboard.speed_kmh,
        },
        caption=caption,
        archive_dir_override=str(prof["archive_dir"]),
    )
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return res


@app.get("/api/timeline/{event_id}/detail")
async def get_timeline_event_detail(event_id: int) -> dict[str, Any]:
    """获取单条时间轴事件关联的逐字原始对话轮次与高清底片地址。"""
    from .memory import connect_memory_db

    with connect_memory_db(settings.db_path) as conn:
        ev = conn.execute(
            "SELECT * FROM timeline_events WHERE id = ? AND trip_id = ?",
            (int(event_id), orchestrator.active_trip_id),
        ).fetchone()
        if not ev:
            return {"ok": False, "error": "event_not_found"}
        ev_d = dict(ev)
        uids = [u.strip() for u in str(ev_d.get("turn_uids") or "").split(",") if u.strip()]
        verbatim: list[dict[str, Any]] = []
        if uids:
            ph = ",".join("?" for _ in uids)
            rows = conn.execute(
                f"SELECT created_at, role, spoken_text, was_interrupted FROM dialogue_turns WHERE turn_uid IN ({ph}) ORDER BY id ASC",
                uids,
            ).fetchall()
            verbatim = [dict(r) for r in rows]
        elif ev_d.get("event_time"):
            rows = conn.execute(
                """
                SELECT created_at, role, spoken_text, was_interrupted
                FROM dialogue_turns
                WHERE trip_id = ?
                  AND created_at BETWEEN datetime(?, '-4 minutes') AND datetime(?, '+4 minutes')
                ORDER BY id ASC
                LIMIT 10
                """,
                (orchestrator.active_trip_id, ev_d["event_time"], ev_d["event_time"]),
            ).fetchall()
            verbatim = [dict(r) for r in rows]

    has_file = bool(ev_d.get("photo_path") and Path(str(ev_d["photo_path"])).is_file())
    return {
        "ok": True,
        "event": ev_d,
        "verbatim_turns": verbatim,
        "photo_url": f"/api/media/timeline/{event_id}" if has_file else (ev_d.get("thumb_data_url") or ""),
    }


@app.get("/api/media/timelapse/{frame_id}")
async def get_timelapse_frame_image(frame_id: int):
    from .memory import connect_memory_db

    with connect_memory_db(settings.db_path) as conn:
        row = conn.execute("SELECT file_path FROM timelapse_frames WHERE id = ?", (int(frame_id),)).fetchone()
    if not row or not row["file_path"]:
        return JSONResponse(status_code=404, content={"ok": False, "error": "frame_not_found"})
    fp = Path(str(row["file_path"]))
    if not fp.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "error": "file_missing"})
    return FileResponse(str(fp), media_type="image/jpeg")


@app.get("/api/media/timeline/{event_id}")
async def get_timeline_event_image(event_id: int):
    from .memory import connect_memory_db

    with connect_memory_db(settings.db_path) as conn:
        row = conn.execute(
            "SELECT photo_path, thumb_data_url FROM timeline_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
    if not row:
        return JSONResponse(status_code=404, content={"ok": False, "error": "event_not_found"})
    fp_str = str(row["photo_path"] or "").strip()
    if fp_str and Path(fp_str).is_file():
        return FileResponse(fp_str, media_type="image/jpeg")
    thumb = str(row["thumb_data_url"] or "")
    if thumb.startswith("data:image/jpeg;base64,"):
        raw = base64.b64decode(thumb.split(",", 1)[1])
        return Response(content=raw, media_type="image/jpeg")
    return JSONResponse(status_code=404, content={"ok": False, "error": "photo_missing"})


@app.post("/api/timelapse/{frame_id}/star")
async def post_star_timelapse_to_capsule(frame_id: int) -> dict[str, Any]:
    """将后台静默抓拍的某张精彩延时底片一键收藏升级为正式手账胶囊！"""
    from .memory import connect_memory_db
    from .memory.timeline_service import _make_thumb_data_url

    with connect_memory_db(settings.db_path) as conn:
        row = conn.execute(
            "SELECT * FROM timelapse_frames WHERE id = ? AND trip_id = ?",
            (int(frame_id), orchestrator.active_trip_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "frame_not_found"}
    tf = dict(row)
    fp = str(tf.get("file_path") or "")
    thumb = _make_thumb_data_url(fp, max_size=(960, 540), quality=78)
    cap = orchestrator.capsules.create_capsule(
        trip_day=int(tf.get("trip_day") or orchestrator.blackboard.trip_day),
        source_mode="explicit_journal",
        section_name=orchestrator.blackboard.current_section,
        nearest_milestone=str(tf.get("nearest_place") or "延时精选"),
        lat=float(tf.get("lat") or 0.0),
        lng=float(tf.get("lng") or 0.0),
        altitude_m=float(tf.get("altitude_m") or 0.0),
        speed_kmh=float(tf.get("speed_kmh") or 0.0),
        user_raw_text=f"从行车延时底片精选收藏（抓拍于 {tf.get('captured_at', '')}）",
        media_items=[
            {
                "camera_slot": str(tf.get("camera_slot") or "front"),
                "captured_at": str(tf.get("captured_at") or ""),
                "saved_path": fp,
                "data_url": thumb,
            }
        ],
        custom_tags=["延时精选"],
    )
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, "capsule": cap}


@app.get("/api/proactive/cognition")
async def get_cognition_state() -> dict[str, Any]:
    engine = orchestrator.gatekeeper.cognition
    return {"enabled": bool(engine), "initiative": orchestrator.gatekeeper.diagnostics(),
            "preemptions": orchestrator.slow_brain.preemptions,
            "neko_shadow": orchestrator.slow_brain.shadow.status if orchestrator.slow_brain.shadow else "off",
            "neko_last_batch_count": orchestrator.slow_brain.shadow.last_saved if orchestrator.slow_brain.shadow else 0,
            **(engine.snapshot(time.monotonic()) if engine else {})}


class OvernightAction(BaseModel):
    trip: str
    day: int
    action: Literal["preview", "confirm", "clear"]
    token: str = ""
    index: int | None = None


@app.post("/api/proactive/overnight")
async def overnight_action(req: OvernightAction) -> dict[str, Any]:
    engine = orchestrator.gatekeeper.cognition
    bb = orchestrator.blackboard
    if not engine or (req.trip, req.day) != (bb.trip_id, bb.trip_day):
        return {"note": "关怀已关闭或旅程有变化，请刷新。"}
    plan = engine.planner
    note = ""
    if req.action == "preview":
        try:
            await asyncio.wait_for(plan.prepare(bb), timeout=10)
        except TimeoutError:
            note = "查询超时，稍后再试。"
        if engine is not orchestrator.gatekeeper.cognition or (req.trip, req.day) != (bb.trip_id, bb.trip_day):
            return {"note": "旅程已变化，请刷新。"}
    elif req.action == "confirm" and req.index is None:
        return {"note": "请先选择落脚城镇。"}
    else:
        note = plan.commit(bb, req.token, None if req.action == "clear" else req.index)
    return {"note": note, **plan.snapshot(bb)}


class InterestConsent(BaseModel):
    enabled: bool


@app.post("/api/proactive/interests")
async def set_interest_consent(req: InterestConsent) -> dict[str, Any]:
    engine = orchestrator.gatekeeper.cognition
    if not engine or not engine.interests.enable(req.enabled):
        return {"ok": False}
    engine.cancel()
    return {"ok": True, "enabled": bool(engine.interests.weights)}


@app.get("/api/proactive/motion-preview")
async def motion_preview() -> dict[str, Any]:
    from .brain.drive_preview import preview

    return {"steps": await asyncio.to_thread(preview, settings)}


@app.get("/api/proactive/cognition/replay")
async def get_cognition_replay() -> dict[str, Any]:
    gps = orchestrator.gps
    if gps.mode == "real" or gps.is_phone_push_active() or gps.state.gps_source != "mock_g318":
        return {"steps": []}
    return {"steps": replay_cognition()}


@app.post("/api/proactive/demo")
async def post_proactive_demo(req: ProactiveDemoRequest) -> dict[str, Any]:
    await orchestrator.gatekeeper.trigger_demo_event(req.kind)
    return {"ok": True, "kind": req.kind}


@app.post("/api/quiet")
async def post_quiet(req: QuietModeRequest) -> dict[str, Any]:
    orchestrator.gatekeeper.set_quiet_mode(req.minutes)
    return {"ok": True, "quiet_remaining_min": orchestrator.gatekeeper.quiet_remaining_min}


@app.get("/api/tts/expressions")
async def expression_options():
    return [{"id": key, "label": state.label, "avatar": AVATAR_CATALOG[state.avatar]["name"].split("(")[0],
             "voice": state.voice, "personality": PERSONALITY_CATALOG[state.personality]["label"],
             "style": STYLES[key], "emotion": state.emotion} for key, state in STATES.items()]


@app.post("/api/tts/expressions/{key}")
async def set_expression(key: str, mao: bool | None = None):
    line = await orchestrator.switch_expression(key, mao)
    return {"ok": bool(line), "expression": orchestrator.expression, "line": line}


@app.post("/api/tts/voice")
async def post_tts_voice(req: VoicePresetRequest) -> dict[str, Any]:
    state_changed = False
    if req.avatar_id and req.avatar_id in AVATAR_CATALOG:
        orchestrator.active_avatar_id = req.avatar_id
        state_changed = True
    if req.personality and req.personality in PERSONALITY_CATALOG:
        orchestrator.companion_personality = req.personality
        state_changed = True
    if req.auto_moss_hazard is not None:
        orchestrator.auto_moss_hazard = bool(req.auto_moss_hazard)
        state_changed = True
    info = orchestrator.tts.set_voice_preset(req.preset or orchestrator.tts.voice_preset)
    if req.preset:
        state_changed = True
    if req.avatar_id or req.personality or req.preset:
        orchestrator._persist_companion_state()
    elif state_changed:
        orchestrator.companion_store.update({"auto_moss_hazard": orchestrator.auto_moss_hazard})
    ident = orchestrator._sync_companion_runtime()
    ww_status = orchestrator.asr_vad.wakeword.get_status()
    await orchestrator.broadcast({"type": "wakeword_sync", "wakeword": ww_status})
    await orchestrator.broadcast(
        {"type": "companion_identity_sync", "companion_identity": ident, "wakeword": ww_status}
    )
    if req.preview:
        if req.auto_moss_hazard is True and req.preset is None:
            moss_name = str(ident.get("assistant_name") or "MOSS")
            orchestrator.spawn(
                orchestrator.speak_preview_line(
                    f"{moss_name}提示您：MOSS险段护航协议已激活，高危冰雪垭口与急弯路段将由{moss_name}自动接管。",
                    emotion="calm",
                    voice_override="moss",
                )
            )
        else:
            preview_lines = {
                "xiaoyi": "嘿嘿，换成灵动元气少女音啦，一路上我陪着你！",
                "xiaoxiao": "哈喽，现在是温柔自然的晓晓陪你出发，累了随时跟我聊聊呀。",
                "xiaoni": "哈喽老乡！咱们一路慢慢逛，有啥风景随时喊我记下来嗷！",
                "yunxi": "兄弟好嘞！副驾交给我，这一趟咱们痛快走起！",
                "yunjian": "旅途漫长，山高路远，前方路况与沿途风物便由我为你留意。",
                "moss": "MOSS已上线。道路千万条，安全第一条；沿途将依据可用数据提供路况提醒。",
            }
            line = preview_lines.get(info["preset"], preview_lines["xiaoyi"])
            emo = "calm" if info["preset"] == "moss" else "happy"
            if ident.get("custom_assistant_name"):
                line = f"我是{ident['assistant_name']}。" + line
            orchestrator.spawn(orchestrator.speak_preview_line(line, emotion=emo))
    return {
        "ok": True,
        "auto_moss_hazard": orchestrator.auto_moss_hazard,
        "companion_identity": ident,
        "wakeword": ww_status,
        **info,
    }


class CompanionProfileRequest(BaseModel):
    assistant_name: str | None = None
    driver_address: str | None = None
    driver_address_mode: str | None = None
    assistant_self_ref: str | None = None


@app.get("/api/companion/profile")
async def get_companion_profile() -> dict[str, Any]:
    return {
        "ok": True,
        "profile": orchestrator.companion_store.get(),
        "companion_identity": orchestrator.get_companion_identity(),
        "wakeword": orchestrator.asr_vad.wakeword.get_status(),
    }


@app.post("/api/companion/profile")
async def post_companion_profile(req: CompanionProfileRequest) -> dict[str, Any]:
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    ok, errors, prof = orchestrator.companion_store.update(patch)
    if not ok:
        return {
            "ok": False,
            "errors": errors,
            "message": "；".join(errors),
            "profile": prof,
            "companion_identity": orchestrator.get_companion_identity(),
        }
    ident = orchestrator._sync_companion_runtime()
    ww_status = orchestrator.asr_vad.wakeword.get_status()
    await orchestrator.broadcast(
        {"type": "companion_identity_sync", "companion_identity": ident, "wakeword": ww_status}
    )
    return {
        "ok": True,
        "profile": prof,
        "companion_identity": ident,
        "wakeword": ww_status,
    }


@app.get("/api/tts/lexicon")
async def get_tts_pronunciation_lexicon() -> dict[str, Any]:
    return {"ok": True, **orchestrator.tts.lexicon.to_public_dict()}


@app.post("/api/tts/lexicon")
async def post_tts_pronunciation_lexicon(req: TTSLexiconRequest) -> dict[str, Any]:
    info = orchestrator.tts.lexicon.upsert_entries(req.entries)
    if req.preview:
        sample = req.preview_text.strip()
        if not sample and req.entries:
            first_word = next(iter(req.entries.keys()))
            sample = f"发音词库已更新，现在试读：{first_word}。"
        if sample:
            emo = "calm" if orchestrator.tts.voice_preset == "moss" else "happy"
            orchestrator.spawn(orchestrator.speak_preview_line(sample, emotion=emo))
    return {"ok": True, **info}


@app.delete("/api/tts/lexicon")
async def delete_tts_pronunciation_entry(word: str) -> dict[str, Any]:
    info = orchestrator.tts.lexicon.remove_custom_entry(word)
    return {"ok": True, **info}


@app.get("/api/memories")
async def get_memories() -> dict[str, Any]:
    return {
        "items": orchestrator.capsules.list_capsules(limit=12),
        "legacy_items": orchestrator.roadbook.list_recent_memories(12),
    }


_preview_slot = asyncio.Semaphore(1)


@app.get("/api/audio/browser-model/{name}")
async def browser_model(name: str) -> Response:
    # Runtime fallback for Docker deployments with a mounted model volume.
    if name in {"model.int8.onnx", "tokens.txt"}:
        path = Path(settings.sherpa_asr_model_dir) / name
        if path.is_file():
            return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
    return Response(status_code=404)


@app.post("/api/audio/preview")
async def preview_speech(file: UploadFile = File(...), browser_text: str = Form("", max_length=2048)) -> dict[str, Any]:
    pcm = await file.read(192001)
    if _preview_slot.locked():
        return {}
    async with _preview_slot:
        return await asyncio.to_thread(orchestrator.asr_vad.preview, pcm, browser_text)


@app.post("/api/audio/prepare")
async def post_prepare(
    client: str = Form(..., min_length=1, max_length=80),
    seq: int = Form(..., gt=0),
    text: str = Form("", max_length=80),
    cancel: bool = Form(False),
):
    voice_id = f"{client}:{seq}"
    # Remember cancellations even if they overtake the prepare request.
    fresh = orchestrator.preview_requests.accept(client, seq)
    if cancel:
        orchestrator.discard_draft(voice_id)
        return {"ok": True}
    if not fresh or seq <= orchestrator.voice_requests.latest.get(client, -1):
        return {"ok": False}
    try:
        await orchestrator.prepare_chat(voice_id, text.strip())
        draft = orchestrator._draft
        if draft and draft.voice_id == voice_id and draft.reply:
            return {"ok": True}
    except Exception:
        logging.getLogger("uvicorn.error").debug("Voice preparation skipped", exc_info=True)
    orchestrator.discard_draft(voice_id)
    return {"ok": False}


@app.post("/api/audio/transcribe")
async def post_transcribe_wav(
    request: Request,
    client: str = Form(""),
    seq: int = Form(0),
    mode: str = Form("solo"),
    file: UploadFile | None = File(None),
    source: str = Form("handsfree"),
    browser_text: str = Form("", max_length=2048),
    prepared: bool = Form(False),
    browser_emotion: str = Form("neutral", max_length=24),
) -> dict[str, Any]:
    voice_id = f"{client}:{seq}" if client else ""
    orchestrator._recognizing += 1
    try:
        requests = orchestrator.voice_requests
        stale = {"ok": False, "rejected_reason": "superseded"}
        trip = orchestrator.active_trip_id
        if not requests.accept(client, seq):
            return stale
        asr = orchestrator.asr_vad
        browser_result = None
        if isinstance(browser_text, str) and browser_text.strip():
            emotion = browser_emotion if browser_emotion in ("happy", "tired") else "neutral"
            browser_result = (asr.vocab.apply(browser_text.strip()), emotion)
        if file is not None:
            res = await asr.transcribe_wav_bytes_detailed(
                await file.read(), bypass_wakeword=source == "manual", browser_result=browser_result
            )
        elif browser_result:
            if asr.voiceprint_enabled or asr.wakeword.enabled:
                return {"ok": False, "rejected_reason": "audio_required"}
            text, emotion = browser_result
            if asr.is_tts_self_echo(text, 0.0):
                return {"ok": False, "rejected_reason": "tts_self_echo"}
            res = {"ok": True, "text": text, "emotion": emotion}
        else:
            return {"ok": False, "rejected_reason": "empty_transcript"}
        bypass_wake = source == "manual"
        if (await request.is_disconnected() or trip != orchestrator.active_trip_id
                or (client and requests.latest.get(client) != seq)):
            return stale
        if res.get("ok"):
            if res.get("wake_only") or res.get("sleep_dismiss"):
                await orchestrator._handle_wake_event(res)
                return res
            if res.get("woke_this_turn"):
                await orchestrator._handle_wake_event(res)
        text = str(res.get("text") or "").strip()
        emo = str(res.get("emotion") or "neutral")
        if res.get("ok") and text:
            names = orchestrator.asr_vad.wakeword.get_status()["active_keywords"]
            names = [*names, str(orchestrator.get_companion_identity().get("assistant_name") or "")]
            choosing = mode == "group" and time.monotonic() < orchestrator.expression_until
            selected = choosing and expression_command(text, "", choosing=True) in STATES
            if not addressed(text, names, mode, explicit=bypass_wake or selected or bool(res.get("woke_this_turn")),
                             follow_up=time.monotonic() < orchestrator.follow_up_until):
                return {"ok": False, "rejected_reason": "not_addressed"}
            orchestrator.follow_up_until = 0
            if file is None:
                # A text-only journal entry must never attach the previous recording.
                asr._last_pcm16_wav = None
            raw = text
            text = res["text"] = repair(text)
            draft = orchestrator._draft
            preview = None
            if (prepared is True and source == "handsfree" and mode == "solo" and draft
                    and draft.voice_id == voice_id and draft.trip == trip and draft.text == raw == text
                    and not draft.closed and orchestrator._can_prepare()):
                preview, orchestrator._draft = draft, None
            await orchestrator.submit_dialogue(text, is_proactive=False, voice_emotion=emo, from_voice=True,
                                               voice_id=voice_id, **({"preview": preview} if preview else {}))
        return res
    finally:
        if voice_id:
            orchestrator.discard_draft(voice_id)
        orchestrator._recognizing -= 1


@app.get("/api/audio/asr_vocab")
async def get_asr_vocab() -> dict[str, Any]:
    return {"ok": True, **orchestrator.asr_vad.vocab.to_public_dict()}


@app.post("/api/audio/asr_vocab")
async def post_asr_vocab(req: ASRVocabUpdateRequest) -> dict[str, Any]:
    info = orchestrator.asr_vad.vocab.add_words_or_rules(
        raw_text=req.raw_text,
        hotwords=req.hotwords,
        replacements=req.replacements,
        auto_route_hotwords=req.auto_route_hotwords,
    )
    return {"ok": True, **info}


@app.delete("/api/audio/asr_vocab")
async def delete_asr_vocab_entry(word: str = "", wrong_key: str = "") -> dict[str, Any]:
    info = orchestrator.asr_vad.vocab.remove_entry(word=word, wrong_key=wrong_key)
    return {"ok": True, **info}


@app.post("/api/audio/asr_vocab/test")
async def post_test_asr_vocab(req: ASRVocabTestRequest) -> dict[str, Any]:
    orig = (req.text or "").strip()
    corrected = orchestrator.asr_vad.vocab.apply(orig)
    return {
        "ok": True,
        "original": orig,
        "corrected": corrected,
        "changed": orig != corrected,
    }


@app.get("/api/audio/wakeword")
async def get_wakeword_status() -> dict[str, Any]:
    orchestrator._sync_wakeword_avatar_context()
    return {"ok": True, "wakeword": orchestrator.asr_vad.wakeword.get_status()}


@app.post("/api/audio/wakeword")
async def post_wakeword_config(req: WakewordConfigRequest) -> dict[str, Any]:
    orchestrator._sync_wakeword_avatar_context()
    ww = orchestrator.asr_vad.wakeword.update_config(
        enabled=req.enabled,
        follow_avatar=req.follow_avatar,
        custom_keywords=req.custom_keywords,
        awake_window_sec=req.awake_window_sec,
        sensitivity=req.sensitivity,
    )
    if req.action == "wake" and ww["enabled"]:
        orchestrator.asr_vad.wakeword.wake_up(ww["primary_keyword"], wake_only=True)
        ww = orchestrator.asr_vad.wakeword.get_status()
    elif req.action == "standby":
        orchestrator.asr_vad.wakeword.enter_standby()
        ww = orchestrator.asr_vad.wakeword.get_status()
    await orchestrator.broadcast({"type": "wakeword_sync", "wakeword": ww})
    return {"ok": True, "wakeword": ww}


@app.get("/api/audio/voiceprint")
async def get_voiceprint_status() -> dict[str, Any]:
    return {"ok": True, "voiceprint": orchestrator.asr_vad.get_voiceprint_status()}


@app.post("/api/audio/voiceprint/enroll")
async def post_enroll_voiceprint(
    file: UploadFile = File(...),
    role: str = Form("driver"),
    label: str = Form(""),
) -> dict[str, Any]:
    wav_bytes = await file.read()
    res = await orchestrator.asr_vad.enroll_voiceprint_wav_bytes(wav_bytes, role=role, label=label)
    if res.get("ok"):
        await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": res["voiceprint"]})
    return res


@app.post("/api/audio/voiceprint/toggle")
async def post_toggle_voiceprint(req: VoiceprintToggleRequest) -> dict[str, Any]:
    vp = orchestrator.asr_vad.set_voiceprint_enabled(req.enabled)
    await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": vp})
    return {"ok": True, "voiceprint": vp}


@app.delete("/api/audio/voiceprint")
async def delete_voiceprint(role: str | None = None) -> dict[str, Any]:
    vp = orchestrator.asr_vad.clear_voiceprint(role=role)
    await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": vp})
    return {"ok": True, "voiceprint": vp}


async def relay_imu(source, data):
    # Best effort only. Never wait for a slow display on the speech receive loop.
    await asyncio.gather(*(
        asyncio.wait_for(client.send_json({"type": "imu_motion", "data": data}), 0.06)
        for client in list(orchestrator.clients) if client is not source
    ), return_exceptions=True)


@app.websocket("/ws/hud")
async def ws_hud_endpoint(ws: WebSocket) -> None:
    if access_password_enabled() and not is_ws_authorized(ws):
        # 4401 自定义关闭码：通知前端停止重连并弹出访问密码登录闸门
        await ws.accept()
        await ws.close(code=4401, reason="access password required")
        return
    await ws.accept()
    if power.state != "running":
        await ws.close(code=4403)
        return
    if ws.url.port:
        orchestrator._active_http_port = int(ws.url.port)
    orchestrator.clients.add(ws)
    pending_hold = ""
    owner = uuid.uuid4().hex
    imu_status = None
    last_imu = 0.0
    try:
        await ws.send_json(orchestrator.build_hud_state())
        await ws.send_json({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
        if not orchestrator._startup_check_announced:
            orchestrator.spawn(orchestrator.announce_startup_preflight_if_needed(force=False))
        if orchestrator.latest_snapshot:
            s = orchestrator.latest_snapshot
            await ws.send_json(
                {
                    "type": "window_snapshot",
                    "data_url": s["data_url"],
                    "filename": s["filename"],
                    "altitude_m": s["altitude_m"],
                    "milestone_name": s["milestone_name"],
                    "size_kb": s["size_kb"],
                    "camera_slot": s.get("camera_slot", "front"),
                    "used_onset_latch": s.get("used_onset_latch", False),
                }
            )
        while True:
            msg = await ws.receive_json()
            if power.state != "running":
                break
            mtype = msg.get("type")
            if mtype == "imu":
                sensor = orchestrator.phone_imu
                now = time.monotonic()
                if msg.get("data") is None or orchestrator.gps.state.simulated:
                    sensor.release(owner)
                    imu_status = None
                    continue
                if now - last_imu < 0.07:
                    continue
                last_imu = now
                data = sensor.ingest(owner, msg["data"], now, orchestrator.imu_scope())
                accepted = data is not None
                if imu_status != accepted:
                    imu_status = accepted
                    await ws.send_json({"type": "imu_status", "accepted": accepted})
                if accepted and len(orchestrator.clients) > 1:
                    orchestrator.spawn(relay_imu(ws, data))
            elif mtype == "speech_onset":
                await orchestrator.handle_speech_onset()
            elif mtype == "speech_active":
                if msg.get("active") is True:
                    orchestrator._recording_clients.add(owner)
                else:
                    orchestrator._recording_clients.discard(owner)
            elif mtype == "quiet_listener":
                if msg.get("enabled") is True:
                    orchestrator.gatekeeper.quiet_listeners.add(owner)
                else:
                    orchestrator.gatekeeper.quiet_listeners.discard(owner)
            elif mtype == "interrupt":
                # Reversible while 3D-Speaker verifies. Never truncate memory on a tentative hold.
                phase = msg.get("phase")
                if phase in ("hold", "release"):
                    pending_hold = str(msg.get("turn_id", "")) if phase == "hold" else ""
                    await orchestrator.broadcast({"type": "playback_hold", "turn_id": msg.get("turn_id"),
                                                  "owner": owner, "held": phase == "hold"}, exclude=ws)
                else:
                    pending_hold = ""
                    await orchestrator.user_interrupt()
            elif mtype == "sentence_ack":
                orchestrator.on_sentence_ack(
                    turn_uid=str(msg.get("turn_id", "")),
                    sentence_index=int(msg.get("sentence_index", 0)),
                    spoken_text=str(msg.get("spoken_text", "")),
                )
            elif mtype == "user_text":
                text = str(msg.get("text", "")).strip()
                if text:
                    await orchestrator.submit_dialogue(
                        text,
                        force_photo=bool(msg.get("capture_photo")),
                        camera_slots=msg.get("camera_slots"),
                        is_proactive=False,
                    )
            elif mtype == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        orchestrator.clients.discard(ws)
        orchestrator.phone_imu.release(owner)
        orchestrator._recording_clients.discard(owner)
        orchestrator.gatekeeper.quiet_listeners.discard(owner)
        if pending_hold:
            await orchestrator.broadcast({"type": "playback_hold", "turn_id": pending_hold,
                                          "owner": owner, "held": False})


FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")
    if (FRONTEND_DIST / "lib").exists():
        app.mount("/lib", StaticFiles(directory=str(FRONTEND_DIST / "lib")), name="lib")
    if (FRONTEND_DIST / "models").exists():
        app.mount("/models", StaticFiles(directory=str(FRONTEND_DIST / "models")), name="models")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file() and candidate.name != "index.html":
            return FileResponse(str(candidate))
        return FileResponse(
            str(FRONTEND_DIST / "index.html"),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
