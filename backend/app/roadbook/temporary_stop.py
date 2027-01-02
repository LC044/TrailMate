"""A short-lived destination overlays a trip without touching its route revision."""

import asyncio
import re
import time

import httpx

from ..memory.trip_state import connect_memory_db
from .repository import haversine_km
from .surroundings import KINDS, around
from .trip_manager import OFFLINE_CHINA_GEO_DICT


class TemporaryStop:
    def __init__(self, repo, trip):
        self.repo = repo
        self.trip = trip
        self.arrival = None
        self.revision = 0
        with connect_memory_db(repo.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM temporary_stops WHERE trip_id=?", (trip,)
            ).fetchone()
        self.target = dict(row) if row else None

    def local_target(self, word, point):
        category = {"加油站": "gas_92", "充电站": "ev_charger", "医院": "hospital"}.get(
            word
        )
        with connect_memory_db(self.repo.db_path) as conn:
            rows = conn.execute(
                """
                SELECT name,lat,lng FROM custom_milestones WHERE trip_id=? AND name=?
                UNION ALL SELECT name,lat,lng FROM milestones WHERE name=?
                UNION ALL SELECT name,lat,lng FROM trip_corridor_pois WHERE trip_id=? AND (name=? OR service_type=?)
                UNION ALL SELECT name,lat,lng FROM services WHERE name=? OR service_type=?
            """,
                (self.trip, word, word, self.trip, word, category, word, category),
            )
            options = [dict(r) for r in rows if r["lat"] and r["lng"]]
        if word in OFFLINE_CHINA_GEO_DICT:
            lat, lng, _ = OFFLINE_CHINA_GEO_DICT[word]
            options.append({"name": word, "lat": lat, "lng": lng})
        return sorted(options, key=lambda p: haversine_km(*point, p["lat"], p["lng"]))

    async def resolve(self, name, point, online):
        word = re.sub(r"^(?:附近|最近|就近)的?", "", name).strip()
        word = {
            "加油": "加油站",
            "充电": "充电站",
            "吃饭": "餐厅",
            "停车": "停车场",
        }.get(word, word)
        if not word:
            return None
        choices = await asyncio.to_thread(self.local_target, word, point)
        if word in KINDS:
            choices = [
                c
                for c in choices
                if haversine_km(*point, c["lat"], c["lng"]) <= KINDS[word][1]
            ]
        if online and self.repo.has_amap and (word in KINDS or not choices):
            try:
                radius = KINDS[word][1] if word in KINDS else 50
                for row in await asyncio.wait_for(
                    around(self.repo, point, word, radius), 4
                ):
                    if word in KINDS or word in row["name"]:
                        choices.append(row)
            except (
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                TypeError,
                AttributeError,
            ):
                pass
        return min(
            choices,
            key=lambda p: haversine_km(*point, p["lat"], p["lng"]),
            default=None,
        )

    def set(self, target):
        with connect_memory_db(self.repo.db_path) as conn:
            conn.execute("DELETE FROM temporary_stops WHERE trip_id=?", (self.trip,))
            if target:
                conn.execute(
                    "INSERT INTO temporary_stops(trip_id,name,lat,lng) VALUES(?,?,?,?)",
                    (self.trip, target["name"], target["lat"], target["lng"]),
                )
        self.revision += 1
        self.target = target
        self.arrival = None

    def view(self, point):
        if self.target:
            t = self.target
            return {
                "name": t["name"],
                "direct_dist_km": round(haversine_km(*point, t["lat"], t["lng"]), 2),
            }

    def arrived(self, bb, now=None, accuracy=None):
        now = time.monotonic() if now is None else now
        if (
            not self.target
            or (accuracy or 0) > 60
            or bb.gps_unavailable
            or not bb.gps_fix_fresh
            or bb.speed_kmh >= 2
            or self.view((bb.lat, bb.lng))["direct_dist_km"] > 0.1
        ):
            self.arrival = None
            return False
        if not self.arrival or now - self.arrival[1] > 5:
            self.arrival = (now, now)
        self.arrival = (self.arrival[0], now)
        return now - self.arrival[0] >= 15
