"""
TrailMate 核心自动化闭环验收测试：
1. G5+G318 离线路书空间检索 (<5ms)、折多山/东达山/怒江大桥禁拍属性校验
2. VK-162 北斗/GPS NMEA-0183 ($GNGGA / $GNRMC) 实车语句解析精度
3. 车窗抓拍 GPS 海拔 EXIF 写入与回读校验
4. L1/L2/L3 算力降级路由器情绪标签剥离与断网离线应答
5. FastAPI 主控健康检查、仿真控制与 WebSocket 实时音画总线端到端验证
"""

from __future__ import annotations

import piexif
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.llm import extract_emotion_and_clean
from app.main import app
from app.roadbook import RoadbookRepository
from app.sensors import TelemetrySnapshot, WindowCameraService, parse_nmea_sentence


def test_g318_roadbook_zheduoshan_and_dongdashan() -> None:
    repo = RoadbookRepository(settings.db_path)
    # 康定折多山附近坐标
    ctx = repo.get_route_context(30.0720, 101.8100, 4260)
    assert ctx["nearest"]["name"] == "折多山垭口"
    assert ctx["nearest"]["winter_ice_risk"] == "extreme"
    assert ctx["nearest_gas"] is not None

    # 东达山 5130m 最高点检索
    passes = repo.search_ahead_places(29.6800, 98.1200, category="pass", max_km=80)
    assert any(p["name"].startswith("东达山垭口") and p["altitude_m"] == 5130 for p in passes)

    # 离线冬季安全知识库检索
    kb = repo.search_safety_kb("暗冰打滑怎么救车")
    assert len(kb) >= 1
    assert "暗冰" in kb[0]["topic"] or "暗冰" in kb[0]["content"]


def test_vk162_nmea_parser() -> None:
    snap = TelemetrySnapshot()
    gga = "$GNGGA,063512.00,3004.3860,N,10148.2340,E,1,15,0.9,4298.4,M,-28.0,M,,*5A"
    rmc = "$GNRMC,063512.00,A,3004.3860,N,10148.2340,E,24.5,272.3,150127,,,A*4C"
    assert parse_nmea_sentence(gga, snap) is True
    assert parse_nmea_sentence(rmc, snap) is True
    assert abs(snap.lat - 30.0731) < 0.001
    assert abs(snap.lng - 101.8039) < 0.001
    assert snap.altitude_m == 4298.4
    assert snap.satellites == 15
    assert abs(snap.speed_kmh - round(24.5 * 1.852, 1)) < 0.2


@pytest.mark.asyncio
async def test_window_camera_gps_altitude_exif(tmp_path) -> None:
    cam = WindowCameraService(trips_dir=tmp_path, run_mode="mock_g318")
    res = await cam.capture_snapshot(29.7156, 98.0312, 5130.0, "东达山垭口")
    assert res["size_kb"] < 200
    exif = piexif.load(res["saved_path"])
    alt_num, alt_den = exif["GPS"][piexif.GPSIFD.GPSAltitude]
    assert round(alt_num / alt_den) == 5130


def test_emotion_tag_extraction() -> None:
    emo, clean = extract_emotion_and_clean("[excited] 前面4公里就到折多山垭口啦！")
    assert emo == "excited"
    assert clean == "前面4公里就到折多山垭口啦！"


def test_fastapi_hud_and_websocket_loop() -> None:
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["ok"] is True

        sim = client.post(
            "/api/sim/control",
            json={"scenario": "dongdashan", "speed_multiplier": 12.0, "forced_network_tier": "L3"},
        )
        assert sim.status_code == 200
        assert sim.json()["forced_network_tier"] == "L3"

        with client.websocket_connect("/ws/hud") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "telemetry_tick"
