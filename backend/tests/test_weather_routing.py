import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from app.roadbook import RoadbookRepository
from app.roadbook.weather import WeatherRouter, weather_brief


@pytest.fixture
def repo(tmp_path):
    return RoadbookRepository(tmp_path / "weather.db")


@pytest.fixture
def configured(repo):
    repo.amap_key = "map"
    repo.weather = repo.weather.updated({"qweather_host": "https://demo.xy.qweatherapi.com/",
                                         "qweather_key": "secret"})
    return repo.weather


@pytest.fixture
def packets(monkeypatch):
    responses = []
    calls = []

    async def get(client, url, **kwargs):
        calls.append((url, kwargs))
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(response[0], json=response[1], request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return responses, calls


OPEN = (200, {"current": {"temperature_2m": 0, "weather_code": 71, "wind_speed_10m": 5.5,
                           "wind_direction_10m": 90, "time": "2026-12-22T09:00"}})
QW = (200, {"condition": {"text": "阴"}, "temperature": {"value": -5.2},
            "wind": {"direction": {"degree": 0}, "scale": 2}, "validTime": "2026-12-22T09:00+08:00"})


@pytest.mark.asyncio
async def test_without_keys_city_and_offline(repo, packets):
    responses, calls = packets
    responses.append(OPEN)
    res = await repo.query_amap_weather_or_poi("weather", "康定市", 0, 0)
    assert res["source"] == "open_meteo"
    assert "小雪 0°C 东风4级" in weather_brief(res["weather_live"])
    assert 29 < calls[0][1]["params"]["latitude"] < 31
    assert await repo.weather.current(0, 0, online=False) is None
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [httpx.ReadTimeout("timeout"), (429, {}), (200, {}), (503, {})])
async def test_failover_recovery_and_coalescing(configured, packets, failure):
    responses, calls = packets
    responses.extend([failure, OPEN, QW])
    results = await asyncio.gather(*(configured.current(30, 100) for _ in range(5)))
    assert all(r["provider"] == "open_meteo" for r in results)
    assert len(calls) == 2
    assert calls[0][1]["headers"]["X-QW-Api-Key"] == "secret"
    assert "headers" not in calls[1][1]
    configured.cooldown["qweather"] = 0
    assert (await configured.current(30, 100))["provider"] == "qweather"
    assert (await configured.current(30, 100, online=False))["temperature"] == -5.2
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_order_and_amap_fallback(configured, packets):
    responses, calls = packets
    router = configured.updated({"weather_priority": ["open_meteo", "amap", "qweather"]})
    responses.extend([(200, {"current": {}}), (200, {"status": "1", "lives": [
        {"weather": "晴", "temperature": "5", "city": "康定"}]})])
    assert (await router.current(30, 101, adcode="513301"))["provider"] == "amap"
    assert "open-meteo" in calls[0][0]
    assert calls[1][1]["params"]["city"] == "513301"


@pytest.mark.asyncio
async def test_disable_and_total_failure(configured, packets):
    responses, calls = packets
    responses.extend([(401, {}), (500, {})])
    router = configured.updated({"weather_disabled": ["amap"]})
    assert await router.current(30, 100) is None
    assert await router.current(31, 100) is None
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_address_failure_independent_of_weather(repo, packets):
    repo.amap_key = "map"
    repo._resolve_adcode_and_address = AsyncMock(side_effect=httpx.ReadTimeout("timeout"))
    packets[0].append(OPEN)
    res = await repo.query_amap_weather_or_poi("regeo", "", 30, 101)
    assert res["source"] == "open_meteo"


def test_settings_roundtrip(configured, repo):
    stored = configured.updated({"weather_disabled": ["amap"], "qweather_key": ""}).options()
    router = WeatherRouter(repo, stored)
    assert router.key == "secret" and router.disabled == ("amap",)
    assert "secret" not in str(router.options(public=True))
    assert router.updated({"clear_qweather_key": True}).key == ""
    with pytest.raises(ValueError):
        router.updated({"qweather_host": "demo.qweatherapi.com.example.org"})
    with pytest.raises(ValueError):
        router.updated({"weather_priority": ["amap"]})

@pytest.mark.asyncio
async def test_weather_draft_and_persistence(monkeypatch, packets):
    from app.main import orchestrator, test_weather_order

    ext = {"weather_priority": ["qweather", "amap", "open_meteo"],
           "weather_disabled": ["amap"], "qweather_key": "secret",
           "qweather_host": "demo.xy.qweatherapi.com"}
    monkeypatch.setattr(orchestrator.roadbook, "weather", WeatherRouter(orchestrator.roadbook))
    monkeypatch.setattr(type(orchestrator), "engine_settings_path",
                        property(lambda self: self.roadbook.db_path.with_name("weather-test.json")))
    packets[0].extend([(429, {}), OPEN])
    request = AsyncMock()
    request.json.return_value = ext
    result = await test_weather_order(request)
    assert result["ok"] and "Open-Meteo" in result["summary"]
    assert not orchestrator.roadbook.weather.key
    saved = orchestrator.update_engines_from_payload({"external_apis": ext})
    assert saved["external_apis"]["has_qweather_key"]
    assert "qweather_key" not in saved["external_apis"]
    orchestrator.roadbook.weather = WeatherRouter(orchestrator.roadbook)
    orchestrator._load_persisted_engine_settings()
    assert orchestrator.roadbook.weather.options() == ext
