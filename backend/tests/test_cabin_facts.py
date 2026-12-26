import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.blackboard import WorldStateBlackboard
from app.brain.dispatch import direct_reply
from app.config import settings
from app.roadbook.terrain import read_elevation
from app.sensors.gps_service import GPSService
from starlette.requests import Request


async def test_phone_elevation_priority(tmp_path, monkeypatch):
    from app import main

    monkeypatch.setattr(
        type(settings), "db_path", property(lambda _: tmp_path / "test.db")
    )
    folder = tmp_path / "terrain"
    folder.mkdir()
    tile = folder / "N31E120.hgt"
    with tile.open("wb") as f:
        f.truncate(1201**2 * 2)
        f.seek((300 * 1201 + 600) * 2)
        f.write((-3).to_bytes(2, "big", signed=True))
    gps = GPSService(mode="real")
    stub = SimpleNamespace(gps=gps, broadcast=AsyncMock(), build_hud_state=dict)
    monkeypatch.setattr(main, "orchestrator", stub)
    for params, expected, source in [
        ("", -3, "terrain"),
        ("&alt=0", -3, "terrain"),
        ("&alt=42&altitude_valid=false", -3, "terrain"),
        ("&alt=0&altitude_valid=true", 0, "sensor"),
        ("&alt=-7", -7, "sensor"),
    ]:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [],
                "query_string": ("lat=31.75&lng=120.5" + params).encode(),
            }
        )
        result = await main.push_phone_gps(request)
        assert result["altitude_m"] == expected
        assert result["altitude_source"] == source
        assert result["device_altitude_provided"] == (source == "sensor")
    tile.write_bytes(b"bad")
    assert read_elevation(folder, 31.75, 120.5) is None


async def test_cabin_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(
        type(settings), "db_path", property(lambda _: tmp_path / "test.db")
    )
    folder = tmp_path / "terrain"
    folder.mkdir()
    ring = [[120, 31], [121, 31], [121, 32], [120, 32], [120, 31]]
    (folder / "regions.json").write_text(
        json.dumps([[120, 31, 121, 32, "测试市", [ring]]])
    )
    bb = WorldStateBlackboard(
        gps_source="phone_push",
        lat=31.5,
        lng=120.5,
        altitude_m=9,
        altitude_source="terrain",
    )
    host = SimpleNamespace(
        blackboard=bb, get_companion_identity=lambda: {"assistant_name": "小周"}
    )
    assert "没有新的定位" in await direct_reply(host, "咱们现在到哪儿了？")
    bb.gps_fix_fresh = True
    for question in ["小周，我们到哪了？", "咱们现在不在浙江吗？", "你确定在台州吗？"]:
        assert "测试市" in await direct_reply(host, question)
    assert "地形估算" in await direct_reply(host, "现在海拔多少")
    assert await direct_reply(host, "不需要") == "好。"
    assert await direct_reply(host, "小周小周") == "嗯，我在。"
    bb.lng = 122
    assert "没核实" in await direct_reply(host, "我在哪")
