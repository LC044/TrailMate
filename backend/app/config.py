"""
全局配置管理（自动加载项目根目录 .env，未配置时提供开箱即用的仿真默认值）。
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from .database import DEFAULT_DB

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 1. 通用多任务大模型初始参数 (兼容任意 OpenAI /v1 平台，支持在 Web HUD 设置面板可视化热修改并持久化至 llm_routing.json)
    llm_chat_mode: str = "cloud"  # cloud | local_only
    llm_chat_api_key: str = ""
    llm_chat_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_chat_model: str = "qwen-vl-plus"
    llm_chat_supports_vision: bool = True

    llm_vision_mode: str = "inherit_chat"  # inherit_chat | custom | local_only
    llm_vision_api_key: str = ""
    llm_vision_base_url: str = ""
    llm_vision_model: str = ""

    llm_bg_mode: str = "local_only"  # local_only | inherit_chat | custom
    llm_bg_api_key: str = ""
    llm_bg_base_url: str = ""
    llm_bg_model: str = ""
    companion_relationship_enabled: bool = False
    companion_musing_enabled: bool = False
    companion_affect_enabled: bool = False
    neko_shadow_enabled: bool = False
    neko_continuity_enabled: bool = False
    neko_allow_cloud: bool = False
    neko_python: str = ""
    neko_source: str = ""
    slow_agent_mode: str = "off"
    slow_agent_tasks: str = "quick_lookup,guide_analysis,route_plan,memory_review,commitment_review,topic_plan,daily_review,artifact_job"
    slow_agent_allow_cloud: bool = False
    slow_agent_allow_exec: bool = False
    slow_agent_lease_sec: int = 30
    slow_agent_retention_days: int = 7
    slow_agent_workspace_quota_mb: int = 1024

    # 旧版环境变量静默兼容别名 (若旧 .env 仍残留 DEEPSEEK_* / VLM_* 时自动迁移读取，不在新模板中使用)
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""
    deepseek_model: str = ""
    vlm_api_key: str = ""
    vlm_base_url: str = ""
    vlm_model: str = ""

    # 3. 火山引擎豆包流式大模型 TTS / 免Key超拟真 Edge Neural 少女音 (L1 主力语音)
    volc_tts_appid: str = ""
    volc_tts_access_token: str = ""
    volc_tts_cluster: str = "volcano_tts"
    volc_tts_voice_type: str = "zh_female_vv_uranus_bigtts"
    edge_tts_voice_preset: str = "xiaoyi"
    custom_remote_tts_url: str = ""

    # 4. 高德开放平台 Web API
    amap_web_key: str = ""
    event_places_online: bool = True
    daily_memory_enabled: bool = True

    # 5. 车载零刻 SER6 Pro / 本机 Ollama 离线统一多模态大脑 + sherpa-onnx + Silero-VAD
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = "qwen3.5:9b"
    ollama_text_model: str = ""  # 旧变量名兼容别名
    ollama_vision_model: str = ""  # 旧变量名兼容别名
    sherpa_asr_model_dir: str = str(ROOT_DIR / "data" / "models" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue")
    sherpa_kws_model_dir: str = str(
        ROOT_DIR / "data" / "models" / "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
    )
    sherpa_tts_model_dir: str = str(ROOT_DIR / "data" / "models" / "kokoro-multi-lang-v1_0")
    silero_vad_model_path: str = str(ROOT_DIR / "data" / "models" / "silero_vad.onnx")
    ten_vad_model_path: str = str(ROOT_DIR / "data" / "models" / "ten-vad.onnx")
    gtcrn_denoiser_model_path: str = str(ROOT_DIR / "data" / "models" / "gtcrn_simple.onnx")
    speaker_embedding_model_path: str = str(
        ROOT_DIR / "data" / "models" / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    )

    # 6. 多视角外设、旅程标识与运行模式: real | mock_g318
    run_mode: str = "mock_g318"
    trip_id: str = "g318_winter_trip"
    camera_slots: str = "front:0,left:mock,right:mock"
    save_voice_postcards: bool = True
    gps_mode: str = "real"
    gps_serial_port: str = "COM3"
    gps_baudrate: int = 9600
    camera_device_index: int = 0
    mic_device_name: str = ""

    # 7. 熔断、负荷仲裁与主动护航参数
    llm_first_token_timeout_sec: float = 8.5
    silence_trigger_minutes: float = 15.0
    fatigue_driving_minutes: float = 90.0
    cognition_enabled: bool = True
    cognition_model_enabled: bool = True
    parking_brief_sec: int = 15
    parking_visit_sec: int = 180
    parking_extended_sec: int = 900
    parking_long_sec: int = 3600
    parking_rest_sec: int = 1200
    parking_resume_sec: int = 8
    geofence_radius_km: float = 3.0

    # 8. 公网访问密码闸门 (可选)：留空 = 不校验（本地开发 / 车载局域网）；配置 ACCESS_PASSWORD 后
    #    所有 /api/* 与 /ws/hud 均需先输入该密码登录，会话有效期由 ACCESS_SESSION_HOURS 控制（默认 168 小时 = 7 天）
    access_password: str = ""
    access_session_hours: float = 168.0

    @staticmethod
    def _resolve_root_path(raw: str) -> str:
        if not raw:
            return ""
        p = Path(raw)
        if p.is_absolute():
            return str(p)
        return str((ROOT_DIR / p).resolve())

    def model_post_init(self, __context: object) -> None:
        if not self.ollama_model and self.ollama_text_model:
            self.ollama_model = self.ollama_text_model
        if not self.ollama_text_model:
            self.ollama_text_model = self.ollama_model
        if not self.ollama_vision_model:
            self.ollama_vision_model = self.ollama_model
        self.sherpa_asr_model_dir = self._resolve_root_path(self.sherpa_asr_model_dir)
        self.sherpa_kws_model_dir = self._resolve_root_path(self.sherpa_kws_model_dir)
        self.sherpa_tts_model_dir = self._resolve_root_path(self.sherpa_tts_model_dir)
        self.silero_vad_model_path = self._resolve_root_path(self.silero_vad_model_path)
        self.ten_vad_model_path = self._resolve_root_path(self.ten_vad_model_path)
        self.gtcrn_denoiser_model_path = self._resolve_root_path(self.gtcrn_denoiser_model_path)
        self.speaker_embedding_model_path = self._resolve_root_path(self.speaker_embedding_model_path)

    @property
    def voiceprint_path(self) -> Path:
        return self.trips_dir / "driver_voiceprint.json"

    @property
    def wakeword_config_path(self) -> Path:
        return self.trips_dir / "wakeword_config.json"

    @property
    def tts_lexicon_path(self) -> Path:
        return self.trips_dir / "tts_pronunciation_lexicon.json"

    @property
    def asr_vocab_path(self) -> Path:
        return self.trips_dir / "asr_vocabulary.json"

    @property
    def db_path(self) -> Path:
        return DEFAULT_DB

    @property
    def trips_dir(self) -> Path:
        p = ROOT_DIR / "data" / "trips"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def voices_dir(self) -> Path:
        p = self.trips_dir / "voices"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def journals_dir(self) -> Path:
        p = self.trips_dir / "journals"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def parsed_camera_slots(self) -> dict[str, str]:
        """解析多视角机位配置，例如 'front:0,left:mock,right:mock'。"""
        mapping: dict[str, str] = {}
        for item in self.camera_slots.split(","):
            part = item.strip()
            if ":" in part:
                slot, src = part.split(":", 1)
                slot_k = slot.strip().lower()
                if slot_k:
                    mapping[slot_k] = src.strip()
        if not mapping:
            mapping = {"front": str(self.camera_device_index), "left": "mock", "right": "mock"}
        return mapping


settings = Settings()
