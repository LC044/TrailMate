"""
发车前全栈模块就绪度自动自检引擎 (Startup Pre-Flight Diagnostics) 与 AI 语音缺项提醒生成器：
- 启动及运行期实时核查 8 大软硬件模块 (北斗/手机GPS、多视角UVC相机、本地VAD/ASR、离线Kokoro语音、本地Ollama大脑、日常对话主模型、车窗视觉多模态路由、沿途天气)；
- 自动探测主机局域网 IPv4 地址并生成手机 GPSLogger / Traccar 免公网一键直推地址；
- 根据当前搭档人格 (女旅伴 / 男搭档 / 流浪地球 MOSS 550W) 生成简明口语提醒，避免走川藏线半路才发现某项接口未配好。
"""

from __future__ import annotations

import os
import socket
import sys
from typing import Any


def _is_physical_lan_ip(ip: str) -> bool:
    if ip.startswith(("127.", "169.254.", "198.18.", "198.19.")):
        return False
    if ip.startswith(("192.168.", "10.")):
        return True
    if ip.startswith("172."):
        parts = ip.split(".")
        if len(parts) == 4 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return True
    return False


def detect_lan_ipv4() -> str:
    """零公网发包探测本机真实局域网 IPv4 地址 (优先读取容器宿主机 HOST_LAN_IP，自动过滤 198.18.* 虚拟网卡与回环地址)。"""
    env_lan_ip = os.getenv("HOST_LAN_IP", "").strip()
    if env_lan_ip:
        return env_lan_ip
    candidates: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(info[4][0])
            if _is_physical_lan_ip(ip) and ip not in candidates:
                candidates.append(ip)
    except Exception:
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 80))
            ip = s.getsockname()[0]
            if _is_physical_lan_ip(ip) and ip not in candidates:
                candidates.insert(0, ip)
    except Exception:
        pass

    # 手机热点通常分配 192.168.43.* / 192.168.* 或 172.20.10.* (iPhone)
    for ip in candidates:
        if ip.startswith("192.168."):
            return ip
    if candidates:
        return candidates[0]
    return "trailmate.local"


def build_preflight_report(orchestrator: Any, port: int = 8000) -> dict[str, Any]:
    """
    检查 8 大核心模块，每项状态分为：
    - 'ready': 真硬件或正式 Key 已满血就绪
    - 'degraded': 当前运行在桌面仿真或本地兜底态 (可用但非实车满血，需在出发前补齐)
    - 'missing': 关键离线组件缺失，断网后相关功能将不可用
    """
    cfg = orchestrator.fast_brain.cfg
    gps = orchestrator.gps
    cam = orchestrator.camera_rig
    asr = orchestrator.asr_vad
    tts = orchestrator.tts
    brain = orchestrator.fast_brain

    items: list[dict[str, Any]] = []

    # 1. 北斗/GPS 真实定位与海拔源
    altitude = f"实时海拔 {int(gps.state.altitude_m)}m"
    if gps.state.altitude_source == "unknown":
        altitude = "海拔未知"
    elif gps.state.altitude_source == "roadbook":
        altitude = f"路书估算海拔 {int(gps.state.altitude_m)}m"
    if gps.state.gps_source == "phone_push" and gps.fix_fresh:
        items.append(
            {
                "id": "gps_source",
                "name": "真实定位与海拔",
                "status": "ready",
                "badge": f"手机直推在线 ({gps.state.phone_device})",
                "detail": f"已收 {gps.phone_packets_received} 包 · {altitude}",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    elif gps.state.gps_source == "usb_serial" and gps.fix_fresh:
        items.append(
            {
                "id": "gps_source",
                "name": "真实定位与海拔",
                "status": "ready",
                "badge": f"USB 北斗串口 ({cfg.gps_serial_port})",
                "detail": f"物理串口已锁定 {gps.state.satellites} 颗星 · 海拔 {int(gps.state.altitude_m)}m",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    elif gps.state.gps_source == "waiting" or gps.mode == "simulation":
        waiting = gps.state.gps_source == "waiting"
        items.append({
            "id": "gps_source", "name": "真实定位与海拔", "status": "degraded",
            "badge": "等待真实定位" if waiting else "仿真模式",
            "detail": "尚未收到有效定位，不生成仿真轨迹。" if waiting else "正在回放仿真路线，已忽略手机与串口定位。",
            "fix_hint": "点击顶部定位图标授权，或连接 USB 北斗设备。" if waiting else "实车出发前请切换为真实模式。",
            "short_gap": "等待真实定位" if waiting else "正在使用仿真定位",
        })
    else:
        stale_note = (
            f"手机定位已断流 {gps.state.phone_push_age_sec}s"
            if (gps.phone_packets_received > 0 and gps.state.phone_push_age_sec >= 0)
            else ("当前为桌面仿真轨迹回放" if gps.state.simulated else "串口定位未更新")
        )
        items.append(
            {
                "id": "gps_source",
                "name": "真实定位与海拔",
                "status": "degraded",
                "badge": "仿真轨迹中 (未接真GPS)" if gps.state.simulated else "定位已过期，仅保留上次位置",
                "detail": f"{stale_note}，实车出发需接入手机局域网直推或 VK-162 模块",
                "fix_hint": "在手机 GPSLogger 填入下方直推 URL 开启后台推送，或接入 USB GPS",
                "short_gap": "真实手机GPS定位还没接入" if gps.state.simulated else "定位信号已中断",
            }
        )

    # 2. 多视角车窗相机阵列
    live_cams = cam.live_uvc_slots
    all_cams = cam.available_slots
    if len(live_cams) >= len(all_cams) and len(live_cams) > 0:
        items.append(
            {
                "id": "camera_rig",
                "name": "多视角车窗相机",
                "status": "ready",
                "badge": f"全真机位 ({','.join(live_cams)})",
                "detail": "USB 免驱摄像头 1fps 环形锁帧就绪",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    elif len(live_cams) > 0:
        mock_slots = [s for s in all_cams if s not in live_cams]
        items.append(
            {
                "id": "camera_rig",
                "name": "多视角车窗相机",
                "status": "degraded",
                "badge": f"{len(live_cams)}真 + {len(mock_slots)}仿真",
                "detail": f"真实镜头: {','.join(live_cams)}；仿真镜头: {','.join(mock_slots)}",
                "fix_hint": "实车若需拍左右侧窗真风景，插上对应 USB 微摄并修改 .env 的 CAMERA_SLOTS",
                "short_gap": f"{','.join(mock_slots)}侧窗相机还是仿真画面",
            }
        )
    else:
        items.append(
            {
                "id": "camera_rig",
                "name": "多视角车窗相机",
                "status": "degraded",
                "badge": "全仿真矢量图",
                "detail": "未检测到物理 UVC 摄像头，随手记拍照将使用模拟雪山图",
                "fix_hint": "插入 USB 免驱广角摄像头并在 .env 配置 CAMERA_SLOTS=front:0,left:1,right:2",
                "short_gap": "物理车窗摄像头未接入",
            }
        )

    # 3. 本地神经网络语音识别、离线唤醒与毫秒级打断 (SenseVoice + Silero-VAD + Zipformer KWS)
    if asr.sherpa_ready and asr.silero_vad_ready:
        prec = str(getattr(asr, "asr_precision", "int8")).upper()
        kws_note = " + Zipformer语音唤醒就绪" if getattr(asr, "kws_ready", False) else ""
        items.append(
            {
                "id": "local_asr_vad",
                "name": "离线语音识别 & 唤醒",
                "status": "ready",
                "badge": f"SenseVoice-{prec} + KWS" if getattr(asr, "kws_ready", False) else f"SenseVoice-{prec}",
                "detail": f"100% 本地全精度识别({prec}){kws_note}与 >250ms 开口毫秒级打断就绪",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    else:
        items.append(
            {
                "id": "local_asr_vad",
                "name": "离线语音识别 & 打断",
                "status": "missing",
                "badge": "本地ASR模型缺失",
                "detail": "断网时将无法本地识别语音，请运行拉取脚本",
                "fix_hint": "执行 .\\scripts\\setup_local_models.ps1 下载 SenseVoice 与 Silero-VAD",
                "short_gap": "本地离线语音识别模型未就绪",
            }
        )

    # 4. 本地无人区离线多模态大脑 (Ollama Qwen3.5)
    if brain.ollama_ready:
        model_tag = brain._resolved_local_model or cfg.ollama_text_model
        items.append(
            {
                "id": "local_ollama",
                "name": "无人区离线大脑",
                "status": "ready",
                "badge": f"Ollama ({model_tag})",
                "detail": "长隧道/川藏无人区完全断网时可离线聊天与车窗看图",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    else:
        items.append(
            {
                "id": "local_ollama",
                "name": "无人区离线大脑",
                "status": "missing",
                "badge": "Ollama 未启动",
                "detail": "断网进无人区后只能使用固定路书模板回答，无法自由对话看图",
                "fix_hint": "安装并启动 Ollama，拉取 qwen3.5:4b (零刻主机) 或 qwen3.5:9b",
                "short_gap": "本地Ollama离线大脑未启动",
            }
        )

    # 5. 无人区离线拟真语音合成 (CosyVoice2-0.5B GPU / Kokoro v1.0)
    if getattr(tts, "cosyvoice_ready", False):
        items.append(
            {
                "id": "offline_tts",
                "name": "无人区离线语音",
                "status": "ready",
                "badge": f"{getattr(tts, 'cosyvoice_engine', 'CosyVoice')} (GPU)",
                "detail": "本机显卡 FP16 超拟真呼吸感多音色大模型在线（Kokoro v1.0 双重热备）",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    elif tts.sherpa_tts_ready and getattr(tts, "_is_kokoro", False):
        items.append(
            {
                "id": "offline_tts",
                "name": "无人区离线语音",
                "status": "ready",
                "badge": "Kokoro v1.0 多音色",
                "detail": "完全断网时具备拟真男女声与 MOSS 男低音离线发声能力",
                "fix_hint": "",
                "short_gap": "",
            }
        )
    elif tts.sherpa_tts_ready:
        items.append(
            {
                "id": "offline_tts",
                "name": "无人区离线语音",
                "status": "degraded",
                "badge": "旧版 MeloTTS",
                "detail": "离线可发声但音色偏机械，建议升级 Kokoro 模型包",
                "fix_hint": "检查 data/models/kokoro-multi-lang-v1_0 目录完整性",
                "short_gap": "",
            }
        )
    else:
        is_win = sys.platform == "win32"
        items.append(
            {
                "id": "offline_tts",
                "name": "无人区离线语音",
                "status": "degraded",
                "badge": "系统 SAPI5 保底" if is_win else "在线神经语音 (离线包未装)",
                "detail": (
                    "未加载 ONNX 离线语音，断网将退回 Windows 系统机械音"
                    if is_win
                    else "有网正常使用超拟真神经语音，完全断网需加载 Kokoro 离线语音包"
                ),
                "fix_hint": "下载 kokoro-multi-lang-v1_0 至 data/models/ (容器内可执行 bash /app/scripts/setup_local_models.sh)",
                "short_gap": "Kokoro离线语音包未加载",
            }
        )

    # 6 & 7. 通用多任务大模型路由状态 (日常对话主模型 + 车窗多模态视觉路由，支持单模型复用或分模型省钱)
    llm_diag = brain.llm_router.get_diagnostics_summary(
        ollama_ready=brain.ollama_ready,
        resolved_local_model=brain._resolved_local_model or cfg.ollama_text_model,
    )
    items.append(
        {
            "id": "llm_chat_task",
            "name": "日常对话大模型",
            **llm_diag["chat"],
        }
    )
    items.append(
        {
            "id": "llm_vision_task",
            "name": "车窗视觉多模态",
            **llm_diag["vision"],
        }
    )

    # 8. 沿途天气
    weather = orchestrator.roadbook.weather
    available = any(weather.enabled(p) for p in weather.order)
    items.append({
        "id": "amap_live", "name": "沿途天气预取",
        "status": "ready" if available and "不可用" not in weather.status else "degraded",
        "badge": weather.status if available else "无可用配置",
        "detail": "联网时按设置顺序查询前方天气，断网时保留有时间标记的缓存",
        "fix_hint": "" if available else "在语音与地图引擎中启用天气服务",
        "short_gap": "" if available else "未启用天气服务",
    })

    ready_count = sum(1 for x in items if x["status"] == "ready")
    total_count = len(items)
    gaps = [x["short_gap"] for x in items if x["short_gap"]]

    lan_ip = detect_lan_ipv4()
    hostname = socket.gethostname().lower()
    host_display = f"{lan_ip}:{port}"
    gpslogger_url = (
        f"http://{host_display}/api/gps/push?lat=%LAT&lng=%LON&alt=%ALT&spd=%SPD&hdg=%DIR&sat=%SAT&device=phone"
    )
    mdns_url = (
        f"http://{hostname}.local:{port}/api/gps/push?lat=%LAT&lng=%LON&alt=%ALT&spd=%SPD&hdg=%DIR&sat=%SAT&device=phone"
    )

    voice_preset = tts.voice_preset
    persona_style = "moss" if voice_preset == "moss" else ("male" if voice_preset in ("yunxi", "yunjian") else "female")
    spoken_brief = build_ai_startup_briefing(ready_count, total_count, gaps, persona_style)

    return {
        "ready_count": ready_count,
        "total_count": total_count,
        "all_ready": ready_count == total_count,
        "gaps": gaps,
        "items": items,
        "spoken_brief": spoken_brief,
        "phone_gps_guide": {
            "lan_ip": lan_ip,
            "port": port,
            "gpslogger_url": gpslogger_url,
            "mdns_url": mdns_url,
            "traccar_url": f"http://{host_display}/api/gps/push",
        },
    }


def build_ai_startup_briefing(
    ready_count: int,
    total_count: int,
    gaps: list[str],
    persona_style: str = "female",
) -> str:
    """生成简短、自然、不啰嗦的开机发车自检口语提醒。"""
    if not gaps:
        if persona_style == "moss":
            return f"MOSS发车自检完成：{total_count}项核心模块全部满血在线，卫星遥测与双脑链路正常，准许向拉萨出发。"
        if persona_style == "male":
            return f"兄弟，发车自检全绿通过！{total_count}大模块和真实定位全部满血在线，咱随时可以点火进藏！"
        return f"发车自检满分通过啦！{total_count}大模块和真实定位全部满血就绪，咱们随时向拉萨出发！"

    top_gaps = "、".join(gaps[:3])
    more_suffix = f"等{len(gaps)}项" if len(gaps) > 3 else ""

    if persona_style == "moss":
        return (
            f"MOSS发车自检通报：{ready_count}项离线核心已就绪；"
            f"但检测到{top_gaps}{more_suffix}尚未就绪，建议发车前在顶栏自检面板核查补齐。"
        )
    if persona_style == "male":
        return (
            f"兄弟，刚帮你过了一遍发车自检，离线大脑和语音那{ready_count}项都稳了；"
            f"不过{top_gaps}{more_suffix}还没配好，出发前点顶栏自检胶囊瞧一眼啊！"
        )
    return (
        f"发车自检完成啦！本地离线大脑和语音等{ready_count}项都稳稳就绪；"
        f"不过提醒一下，{top_gaps}{more_suffix}还没弄好，正式出发前记得点顶栏自检胶囊补齐哦！"
    )
