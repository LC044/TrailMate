import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from starlette.requests import Request

from app import main
from app.config import settings
from app.sensors.gps_service import GPSService


async def test_real_waits_without_serial_then_accepts_phone(monkeypatch):
    import serial

    attempted = asyncio.Event()
    loop = asyncio.get_running_loop()

    def missing(*args, **kwargs):
        loop.call_soon_threadsafe(attempted.set)
        raise OSError("unplugged")

    monkeypatch.setattr(serial, "Serial", missing)
    gps = GPSService(mode="real")
    await gps.start()
    try:
        await asyncio.wait_for(attempted.wait(), 2)
        await asyncio.sleep(0.05)
        assert gps.state.gps_source == "waiting"
        assert not gps.fix_fresh and not gps.state.simulated and not gps.altitude_history
        assert gps.step_simulation_once().speed_kmh == 0
        with pytest.raises(ValueError):
            gps.set_simulation("zheduoshan")
        gps.ingest_phone_gps(31.06, 120.96, altitude_m=9)
        assert gps.fix_fresh
        gps.set_mode("auto")
        gps._last_phone_push_mono = time.monotonic() - 90
        assert not gps.fix_fresh
        assert gps.step_simulation_once().lat == 31.06
    finally:
        await gps.stop()


def test_simulation_is_exclusive_and_auto_accepts_serial():
    gps = GPSService(mode="simulation")
    line = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"
    before = gps.state.to_dict()
    assert gps.ingest_phone_gps(31, 120)["ignored"]
    gps._accept_serial_fix(line)
    assert gps.state.to_dict() == before and gps.fix_fresh
    gps.set_mode("auto")
    assert gps.state.simulated
    gps.serial_connected = True
    gps._accept_serial_fix(line.replace("4807.038", ""))
    assert gps.state.simulated
    gps._accept_serial_fix(line)
    assert gps.fix_fresh and gps.state.gps_source == "usb_serial"
    assert not gps.state.simulated and gps.state.lat == pytest.approx(48.1173)
    gps.set_mode("real")
    assert gps.state.gps_source == "usb_serial"
    gps.set_mode("simulation")
    gps.set_forced_network_tier("L3")
    gps.set_mode("real")
    assert gps.get_network_hint() is None and not gps.fix_fresh


async def test_mode_endpoint_and_persistence(monkeypatch, tmp_path):
    monkeypatch.setattr(type(settings), "trips_dir", property(lambda self: tmp_path))
    monkeypatch.setattr(settings, "gps_mode", "real")
    assert main.load_gps_mode() == "real"
    gps = GPSService(mode="real")
    controller = main.orchestrator
    monkeypatch.setattr(controller, "gps", gps)
    monkeypatch.setattr(controller, "broadcast", AsyncMock())
    monkeypatch.setattr(controller, "blackboard", main.WorldStateBlackboard())
    with pytest.raises(ValidationError):
        main.GPSModeRequest(mode="invalid")
    for mode in ("simulation", "auto", "real"):
        data = await main.set_gps_mode(main.GPSModeRequest(mode=mode))
        assert data["ok"] and main.load_gps_mode() == mode
        hud = controller.broadcast.await_args.args[0]
        assert hud["telemetry"]["gps_mode"] == mode
        if mode == "simulation":
            req = Request({"type": "http", "method": "GET", "path": "/", "headers": [],
                           "query_string": b"lat=31&lng=120&ts=1000000000"})
            assert (await main.push_phone_gps(req))["ignored"]
    assert hud["route_context"]["current_section"] == "等待真实定位"
    assert not hud["route_context"]["ahead"]
    assert "没有有效实时定位" in controller.blackboard.to_prompt_block()
    assert not (await main.post_sim_control(main.SimControlRequest()))["ok"]
    assert not (await main.simulate_parking(180))["ok"]
    (tmp_path / "gps_mode.json").write_text("{", encoding="utf8")
    assert main.load_gps_mode() == "real"


def test_waiting_does_not_trigger_altitude_or_suppress_time(monkeypatch):
    gate = main.orchestrator.gatekeeper
    board = main.WorldStateBlackboard(gps_source="waiting", altitude_m=0, local_time_str="12:15")
    monkeypatch.setattr(gate, "blackboard", board)
    reminders = [
        {"trigger_kind": "altitude_cross", "altitude_direction": "below", "altitude_threshold_m": 500},
        {"trigger_kind": "clock_time", "clock_hhmm": "12:15"},
    ]
    monkeypatch.setattr(gate, "list_custom_triggers", lambda *a, **kw: reminders)
    assert gate._find_due_custom_trigger() == reminders[1]
