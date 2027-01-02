"""Position-bound information. No network access on the telemetry or audio path."""

import asyncio
import time

import httpx

from ..memory.trip_state import connect_memory_db
from .event_places import EventPlaces
from .repository import haversine_km
from .trip_manager import gcj02_to_wgs84, wgs84_to_gcj02
from .weather import weather_brief

# radius in km; these are radial observations, never evidence of a drivable route.
KINDS = {
    "加油站": ("nearest_gas", 10),
    "充电站": ("nearest_charger", 10),
    "医院": ("nearest_hospital", 20),
    "餐厅": ("nearest_meal", 3),
    "停车场": ("nearest_parking", 1),
    "景区": ("nearest_scenic", 10),
    "观景台": ("nearest_viewpoint", 15),
    "服务区": ("nearest_service", 50),
}


async def around(repo, point, keyword, radius):
    y, x = wgs84_to_gcj02(*point)
    async with httpx.AsyncClient(timeout=3) as client:
        data = await repo._amap_get(
            client,
            "https://restapi.amap.com/v3/place/around",
            {
                "key": repo.amap_key,
                "location": f"{x:.6f},{y:.6f}",
                "keywords": keyword,
                "radius": int(radius * 1000),
                "sortrule": "distance",
                "offset": 5,
            },
        )
    result = []
    for item in data.get("pois") or []:
        try:
            x, y = map(float, item["location"].split(","))
            name = item["name"].strip()
            if not name or not (-90 <= y <= 90 and -180 <= x <= 180):
                continue
            lat, lng = gcj02_to_wgs84(y, x)
            km = haversine_km(*point, lat, lng)
            if km <= radius:
                result.append(
                    {
                        "name": name[:80],
                        "lat": lat,
                        "lng": lng,
                        "direct_dist_km": round(km, 2),
                    }
                )
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return sorted(result, key=lambda p: p["direct_dist_km"])


class Surroundings:
    def __init__(self, repo):
        self.repo = repo
        self.places = EventPlaces(repo)
        self.scope = None
        self.values = {}
        self.attempt = {}

    def local(self, trip, point):
        with connect_memory_db(self.repo.db_path) as conn:
            return self.places.local(
                conn,
                {
                    "trip_id": trip,
                    "lat": point[0],
                    "lng": point[1],
                    "location_name": "沿途",
                    "location_source": "",
                },
            )

    async def refresh(self, scope, point, speed, online):
        if scope != self.scope:
            self.scope, self.values, self.attempt = scope, {}, {}
            self.places.live_fix = None
        now = time.monotonic()

        # Mark attempts separately so a failed refresh never extends stale data.
        def due(key, radius, ttl):
            last = self.attempt.get(key)
            return (
                not last
                or now - last[1] >= ttl
                or haversine_km(*point, *last[0]) >= radius
            )

        async def update(key, fetch):
            self.attempt[key] = (point, now)
            try:
                value = await asyncio.wait_for(fetch, timeout=8)
                if self.scope == scope and value:
                    self.values[key] = (point, now, value)
                    if key == "address":
                        self.places.live_fix = (scope[0], now, point, value)
            except (
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
            ):
                pass

        step = 0.02 if speed < 2 else (3 if speed >= 80 else 0.5)
        if due("local", step, 180):
            await update("local", asyncio.to_thread(self.local, scope[0], point))
        if not online:
            return
        jobs = []
        if due("weather", 15, 1200):
            jobs.append(update("weather", self.repo.weather.current(*point)))
        if self.repo.has_amap:
            cached = self.values.get("local")
            if due("address", step, 300) and not (
                cached
                and cached[2].source == "cache"
                and haversine_km(*point, *cached[0]) <= 0.02
            ):
                jobs.append(update("address", self.places.lookup(*point)))
            # Stagger category searches. Do not submit all requests at each GPS sample.
            for word, (key, radius) in KINDS.items():
                if due(key, max(1, min(5, radius / 2)), 900):
                    jobs.append(update(key, around(self.repo, point, word, radius)))
                    break
        await asyncio.gather(*jobs)

    def apply(self, scope, point, ctx, speed):
        if scope != self.scope:
            return
        now = time.monotonic()
        for key in ("address", "local"):
            if key not in self.values:
                continue
            origin, when, place = self.values[key]
            km = haversine_km(*origin, *point)
            if now - when > 600 or km > (
                0.1 if speed < 2 else (3 if speed >= 80 else 0.5)
            ):
                continue
            # A POI passed hundreds of metres ago is not the current parking spot.
            label = place.address if km > 0.1 and place.address else place.name
            if km > 0.1 and place.source == "amap":
                # Do not present a previous block's exact house number as a live fix.
                label = f"刚经过{place.name}"
            if label in ("沿途", "自由巡航") or (
                km > 0.1 and not place.address and "附近" not in label
            ):
                continue
            ctx["current_place"] = label
            ctx["current_address"] = place.address if km <= 0.1 else ""
            if ctx.get("cruise_mode"):
                ctx["current_section"] = label
            break
        if "weather" in self.values:
            origin, when, live = self.values["weather"]
            if now - when < 1800 and haversine_km(*point, *origin) < 15:
                ctx["local_weather"] = weather_brief(live)
        for key, radius in KINDS.values():
            if key not in self.values:
                continue
            _, when, rows = self.values[key]
            if now - when > 1800:
                continue
            for row in rows:
                km = haversine_km(*point, row["lat"], row["lng"])
                existing = ctx.get(key)
                if km <= radius and (not existing or km < existing["direct_dist_km"]):
                    ctx[key] = dict(row, direct_dist_km=round(km, 2), nearby=True)
