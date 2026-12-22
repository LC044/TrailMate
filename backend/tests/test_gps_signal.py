from app.sensors.gps_service import GPSService


def test_gsv_strength_and_expiry(monkeypatch):
    gps = GPSService(run_mode="real")
    gps.serial_connected = True
    monkeypatch.setattr("app.sensors.gps_service.time.monotonic", lambda: 100)
    gps._read_gsv("$GPGSV,8,1,25,21,44,141,47,15,14,049,44,6,31,255,46,3,25,280,44*75")
    gps._read_gsv("$GPGSV,8,2,25,18,61,057,48,22,68,320,52,27,34,268,47,24,32,076,45*76")
    gps._read_gsv("$GPGSV,1,1,01,21,44,141,99*00")
    assert gps.hud_telemetry()["gps_snr_db"] == 48.5
    assert not gps.fix_fresh
    monkeypatch.setattr("app.sensors.gps_service.time.monotonic", lambda: 113)
    assert gps.hud_telemetry()["gps_snr_db"] is None


def test_phone_accuracy_does_not_imply_signal():
    gps = GPSService()
    gps.step_simulation_once()
    assert gps.hud_telemetry()["gps_snr_db"] is None
    gps.ingest_phone_gps(30, 100, accuracy_m=7)
    assert gps.hud_telemetry()["gps_accuracy_m"] == 7
    assert gps.hud_telemetry()["gps_snr_db"] is None
    gps.ingest_phone_gps(30, 100)
    assert gps.hud_telemetry()["gps_accuracy_m"] is None


def test_altitude_survives_brief_missing_readings_only_on_hud(monkeypatch):
    gps = GPSService(mode="real")
    now = 100
    monkeypatch.setattr("app.sensors.gps_service.time.monotonic", lambda: now)
    gps.ingest_phone_gps(31, 120, altitude_m=0)
    now += 10
    gps.ingest_phone_gps(31.0001, 120)
    assert gps.hud_telemetry()["last_measured_altitude_m"] == 0
    assert gps.state.altitude_source == "unknown"
    now += 111
    assert gps.hud_telemetry()["last_measured_altitude_m"] is None
    gps.ingest_phone_gps(31, 120, altitude_m=18)
    gps.ingest_phone_gps(31.001, 120)
    assert gps.hud_telemetry()["last_measured_altitude_m"] is None
    gps.ingest_phone_gps(31, 120, altitude_m=8)
    gps.set_mode("simulation")
    tel = gps.hud_telemetry()
    assert tel["last_measured_altitude_m"] is None
    assert tel["simulated"] and tel["altitude_source"] == "simulation"
    assert tel["altitude_m"] == 2560 and tel["gps_fix_fresh"]
    gps.set_mode("real")
    assert gps.hud_telemetry()["last_measured_altitude_m"] is None
