import pytest

from app.brain.drive_events import DriveEvent
from app.sensors.phone_imu import PhoneImu

ZERO = dict(forward=0, lateral=0, bump=0, yaw=0)


@pytest.mark.parametrize(
    "kind,key,value",
    [
        ("left", "yaw", -15),
        ("right", "yaw", 12),
        ("brake", "forward", -2),
        ("accel", "forward", 1.3),
    ],
)
def test_gps_confirmation_requires_sustained_recent_evidence(kind, key, value):
    sensor = PhoneImu()
    event = DriveEvent(kind, "title", "gps")
    for i in range(3):
        sensor.ingest("phone", {**ZERO, key: -value}, i * 0.1, "day")
    assert sensor.confirm(event, 0.25, "day") is event
    for i in range(3, 6):
        sensor.ingest("phone", {**ZERO, key: value}, i * 0.1, "day")
        if i < 5:
            assert sensor.confirm(event, i * 0.1, "day") is event
    assert "同向确认" in sensor.confirm(event, 0.6, "day").detail
    assert sensor.confirm(event, 0.6, "other") is event
    assert sensor.confirm(event, 1, "day") is event
    sensor.release("phone")
    assert sensor.confirm(event, 0.6, "day") is event


def test_invalid_inputs_and_lease():
    sensor = PhoneImu()
    for val in (None, "1", True, float("nan"), float("inf"), 17):
        assert sensor.ingest("bad", {**ZERO, "forward": val}, 0, 1) is None
    assert sensor.ingest("a", ZERO, 0, 1) == ZERO
    assert sensor.ingest("a", ZERO, 0.01, 1) is None
    sensor.release("b")
    assert sensor.ingest("b", ZERO, 0.2, 1) is None
    assert sensor.ingest("b", ZERO, 0.7, 1) == ZERO
    assert len(sensor.samples) == 1
    sensor.release("b")
    assert sensor.ingest("c", ZERO, 0.71, 1) == ZERO
