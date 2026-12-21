"""按配置顺序查询当前天气。每个实例的缓存、限流状态仅属于该配置。"""
from __future__ import annotations

import asyncio
import math
import re
import time
from bisect import bisect_right
from typing import Any

import httpx

PROVIDERS = ("qweather", "open_meteo", "amap")
LABELS = {"qweather": "和风天气", "open_meteo": "Open-Meteo 模型", "amap": "高德天气"}
WMO = {code: text for text, codes in (
    ("晴", [0]), ("大部晴", [1]), ("局部多云", [2]), ("阴", [3]),
    ("雾", [45]), ("雾凇", [48]), ("毛毛雨", [51, 53, 55]),
    ("冻雨", [56, 57, 66, 67]), ("小雨", [61]), ("中雨", [63]), ("大雨", [65]),
    ("小雪", [71]), ("中雪", [73]), ("大雪", [75]), ("米雪", [77]),
    ("阵雨", [80, 81, 82]), ("阵雪", [85, 86]), ("雷暴", [95]),
    ("雷暴伴冰雹", [96, 99]),
) for code in codes}


def normalize_host(value: str) -> str:
    host = value.strip().lower().removeprefix("https://").rstrip("/")
    if host and not re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+qweatherapi\.com", host):
        raise ValueError("请填写和风控制台分配的 API Host（以 .qweatherapi.com 结尾）")
    return host


def wind_direction(degrees: float) -> str:
    return ("北", "东北", "东", "东南", "南", "西南", "西", "西北")[int((degrees + 22.5) % 360 // 45)]


def weather_brief(live: dict) -> str:
    wind = ""
    if live.get("winddirection") and live.get("windpower") is not None:
        wind = f" {live['winddirection']}风{live['windpower']}级"
    return f"{LABELS[live['provider']]} {live.get('reporttime', '')} {live['city']} {live['weather']} {live['temperature']}°C{wind}"


class WeatherRouter:
    def __init__(self, repo: Any, options: dict | None = None):
        self.repo = repo
        opts = options or {}
        order = opts.get("weather_priority", list(PROVIDERS))
        if not isinstance(order, list) or sorted(order) != sorted(PROVIDERS):
            raise ValueError("天气优先级需包含三个不同的服务")
        self.order = tuple(order)
        disabled = opts.get("weather_disabled", [])
        if not isinstance(disabled, list) or any(p not in PROVIDERS for p in disabled):
            raise ValueError("未知天气服务")
        self.disabled = tuple(p for p in PROVIDERS if p in disabled)
        self.host = normalize_host(opts.get("qweather_host") or "")
        self.key = (opts.get("qweather_key") or "").strip()
        self.cooldown: dict[str, float] = {}
        self.cache: dict[tuple, tuple[float, dict]] = {}
        self.locks = [asyncio.Lock() for _ in range(16)]
        self.status = "尚未查询"

    def options(self, public=False):
        return {
            "weather_priority": list(self.order), "weather_disabled": list(self.disabled),
            "qweather_host": self.host,
            **({"has_qweather_key": bool(self.key), "weather_status": self.status}
               if public else {"qweather_key": self.key}),
        }

    def updated(self, ext: dict):
        opts = self.options()
        for name in ("weather_priority", "weather_disabled", "qweather_host"):
            if name in ext:
                opts[name] = ext[name]
        key = str(ext.get("qweather_key") or "").strip()
        if ext.get("clear_qweather_key"):
            opts["qweather_key"] = ""
        elif key and "****" not in key:
            opts["qweather_key"] = key
        return WeatherRouter(self.repo, opts)

    def enabled(self, provider):
        if provider in self.disabled:
            return False
        if provider == "qweather":
            return bool(self.host and self.key)
        return self.repo.has_amap if provider == "amap" else True

    async def current(self, lat: float, lng: float, city="", *, online=True, adcode=""):
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return None
        grid = (round(lat, 2), round(lng, 2))
        async with self.locks[hash(grid) % len(self.locks)]:
            for provider in self.order:
                if not self.enabled(provider):
                    continue
                key = (provider, grid)
                expiry, live = self.cache.get(key, (0, {}))
                now = time.monotonic()
                if expiry > now:
                    self.status = LABELS[provider] + " · 缓存"
                    return dict(live) if provider == "amap" else dict(live, city=city or live["city"])
                if not online or self.cooldown.get(provider, 0) > now:
                    continue
                try:
                    async with asyncio.timeout(4 if provider == "amap" else 2.5):
                        async with httpx.AsyncClient(timeout=2.3) as client:
                            live = await self._fetch(client, provider, lat, lng, adcode)
                    temp = float(live["temperature"])
                    if not math.isfinite(temp) or not live.get("weather", "").strip():
                        raise ValueError("天气数据不完整")
                except (httpx.HTTPError, TimeoutError, KeyError, IndexError, TypeError,
                        ValueError, AttributeError, OverflowError) as exc:
                    limited = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 402, 403, 429)
                    self.cooldown[provider] = time.monotonic() + (1800 if limited else 120)
                    continue
                # 高德为行政区实况，保留其报告地，避免误标为垭口现场测量。
                live.update(provider=provider, city=live.get("city") or city or "当前位置")
                self.status = LABELS[provider]
                if len(self.cache) >= 512:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = (time.monotonic() + 1800, live)
                return dict(live)
            self.status = "天气暂不可用" if online else "离线 · 无有效缓存"
            return None

    async def _fetch(self, client, provider, lat, lng, adcode):
        if provider == "amap":
            if not adcode:
                adcode, _ = await self.repo._resolve_adcode_and_address(client, lat, lng)
            if not adcode:
                raise ValueError("缺少行政区")
            data = await self.repo._amap_get(client, "https://restapi.amap.com/v3/weather/weatherInfo",
                                             {"key": self.repo.amap_key, "city": adcode, "extensions": "base"})
            if str(data.get("status")) != "1" or not data.get("lives"):
                raise ValueError("高德天气不可用")
            return data["lives"][0]
        if provider == "qweather":
            r = await client.get(f"https://{self.host}/weather/v1/current/{lat:.2f}/{lng:.2f}",
                                 headers={"X-QW-Api-Key": self.key}, params={"lang": "zh", "localTime": "true"})
            r.raise_for_status()
            data = r.json()
            wind = data.get("wind") or {}
            degree = (wind.get("direction") or {}).get("degree")
            return dict(weather=data["condition"]["text"], temperature=round(float(data["temperature"]["value"]), 1),
                        reporttime=data.get("validTime", ""), windpower=wind.get("scale"),
                        winddirection=wind_direction(float(degree)) if degree is not None else "")
        r = await client.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": round(lat, 2), "longitude": round(lng, 2), "timezone": "auto",
            "current": "temperature_2m,weather_code,wind_speed_10m,wind_direction_10m", "wind_speed_unit": "ms",
        })
        r.raise_for_status()
        cur = r.json()["current"]
        scale = bisect_right([0.3, 1.6, 3.4, 5.5, 8, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7],
                             float(cur["wind_speed_10m"]))
        return dict(weather=WMO[int(cur["weather_code"])], temperature=cur["temperature_2m"],
                    winddirection=wind_direction(float(cur["wind_direction_10m"])), windpower=scale,
                    reporttime=cur["time"])
