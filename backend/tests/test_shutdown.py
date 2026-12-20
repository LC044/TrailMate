from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import settings
from app.main import app, power


@pytest.fixture
def cabin(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "")
    mock = AsyncMock()
    mock.clients = set()
    monkeypatch.setattr(power, "cabin", mock)
    monkeypatch.setattr(power, "state", "running")
    monkeypatch.setattr(power, "task", None)
    monkeypatch.setattr(power, "error", "")
    return mock


def client(remote=False):
    host = "https://trailmate.local" if remote else "http://localhost"
    address = "192.168.1.2" if remote else "127.0.0.1"
    transport = httpx.ASGITransport(app=app, client=(address, 5000))
    return httpx.AsyncClient(transport=transport, base_url=host, headers={"origin": host})


async def control(c, action):
    return await c.post("/api/system/" + action, headers={"x-trailmate-confirm": action})


async def test_local_shutdown_requires_confirmation_and_same_origin(cabin):
    async with client() as c:
        for headers in (
            {},
            {"x-trailmate-confirm": "shutdown", "origin": "https://example.org"},
            {"x-trailmate-confirm": "shutdown", "x-forwarded-for": "192.168.1.2"},
        ):
            assert (await c.post("/api/system/shutdown", headers=headers)).status_code == 403
        cabin.shutdown.assert_not_called()


async def test_stop_then_start_twice(cabin):
    async with client() as c:
        for _ in range(2):
            assert (await control(c, "shutdown")).status_code == 202
            await power.task
            assert (await c.get("/api/system/status")).json()["state"] == "stopped"
            assert (await c.get("/api/health")).status_code == 503
            assert (await control(c, "shutdown")).status_code == 200
            assert (await control(c, "startup")).status_code == 202
            await power.task
            assert (await c.get("/api/system/status")).json()["state"] == "running"
            assert (await control(c, "startup")).status_code == 200
        cabin.broadcast.assert_awaited_with({"type": "system_shutdown"})
        assert cabin.shutdown.await_count == cabin.startup.await_count == 2


async def test_remote_controls_require_login(cabin, monkeypatch):
    async with client(remote=True) as c:
        for action in ("startup", "shutdown"):
            assert (await control(c, action)).status_code == 403
        monkeypatch.setattr(settings, "access_password", "test-password")
        for action in ("startup", "shutdown"):
            assert (await control(c, action)).status_code == 401
        cabin.shutdown.assert_not_called()
        assert (await c.post("/api/auth/login", json={"password": "test-password"})).status_code == 200
        for action in ("shutdown", "startup"):
            assert (await control(c, action)).status_code == 202
            await power.task
        cabin.shutdown.assert_awaited_once()
        cabin.startup.assert_awaited_once()


async def test_start_failure_can_retry(cabin):
    power.state = "stopped"
    cabin.startup.side_effect = [RuntimeError("start failed"), None]
    async with client() as c:
        assert (await control(c, "startup")).status_code == 202
        await power.task
        assert power.state == "stopped" and power.error
        cabin.shutdown.assert_awaited_once()
        assert (await control(c, "startup")).status_code == 202
        await power.task
        assert power.state == "running" and not power.error
