"""
出发前车载零刻 SER6 Pro / 桌面主力机 Agent 2.0 一键全栈 8 大模块自检与手机离线定位直推地址生成工具。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.diagnostics import build_preflight_report  # noqa: E402
from app.main import orchestrator  # noqa: E402


async def run_check() -> None:
    print("==================================================================")
    print("   TrailMate Agent 2.0 发车前全栈 8 大模块就绪度自检")
    print("==================================================================")

    orchestrator.asr_vad.init_models()
    await orchestrator.fast_brain.ensure_local_ollama()

    report = build_preflight_report(orchestrator, port=8000)
    icon_map = {"ready": "[OK]  ", "degraded": "[WARN]", "missing": "[MISS]"}

    for idx, item in enumerate(report["items"], start=1):
        tag = icon_map.get(item["status"], "[INFO]")
        print(f" {idx}. {tag} {item['name']} -> {item['badge']}")
        print(f"           详情: {item['detail']}")
        if item["fix_hint"]:
            print(f"           补齐: {item['fix_hint']}")

    print("------------------------------------------------------------------")
    print(f" 就绪汇总: {report['ready_count']}/{report['total_count']} 满血就绪")
    print(f" AI 开机提醒语: 「{report['spoken_brief']}」")
    print("------------------------------------------------------------------")
    print(" 手机离线北斗/GPS 局域网直推地址 (装开源 GPSLogger / Traccar 锁屏常驻):")
    print(f"   GPSLogger: {report['phone_gps_guide']['gpslogger_url']}")
    print(f"   Traccar  : {report['phone_gps_guide']['traccar_url']}")
    print("==================================================================")


if __name__ == "__main__":
    asyncio.run(run_check())
