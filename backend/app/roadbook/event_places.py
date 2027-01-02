"""Resolve the event's original WGS84 fix. SQLite doubles as the durable work queue."""

import asyncio
import time
from dataclasses import dataclass

import httpx

from ..memory.trip_state import connect_memory_db
from .china_geo_catalog import NATIONWIDE_CHINA_GEO_DICT
from .repository import haversine_km
from .terrain import region_name
from .trip_manager import wgs84_to_gcj02


@dataclass(frozen=True)
class Place:
    name: str
    address: str
    source: str


def clean(value):
    return " ".join(value.split())[:120] if isinstance(value, str) else ""


def parse_place(data):
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        return None
    info = data.get("regeocode")
    if not isinstance(info, dict):
        return None
    address = clean(info.get("formatted_address"))
    nearby = []
    pois = info.get("pois")
    for poi in pois if isinstance(pois, list) else []:
        if not isinstance(poi, dict):
            continue
        try:
            meters = float(poi.get("distance"))
        except (TypeError, ValueError):
            continue
        name = clean(poi.get("name"))
        if name and 0 <= meters <= 100:
            nearby.append((meters, name))
    if nearby:
        _, name = min(nearby)
        return Place(f"{name}附近", address, "amap")
    return Place(address, address, "amap") if address else None


class EventPlaces:
    def __init__(self, roadbook):
        self.roadbook = roadbook
        self.db = roadbook.db_path
        self.next_request = 0.0
        self.live_fix = None

    async def lookup(self, lat, lng):
        y, x = wgs84_to_gcj02(lat, lng)
        async with httpx.AsyncClient(timeout=3) as client:
            data = await self.roadbook._amap_get(
                client, "https://restapi.amap.com/v3/geocode/regeo",
                {"key": self.roadbook.amap_key, "location": f"{x:.6f},{y:.6f}",
                 "radius": 100, "extensions": "all"},
            )
        return parse_place(data)

    def local(self, conn, row):
        trip, lat, lng = row["trip_id"], row["lat"], row["lng"]
        if (not isinstance(lat, (int, float)) or not isinstance(lng, (int, float))
                or not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0)):
            return Place(row["location_name"] or "位置未知", "", "invalid")
        live = self.live_fix
        if (live and live[0] == trip and time.monotonic() - live[1] < 300
                and haversine_km(lat, lng, *live[2]) <= .02):
            return Place(live[3].name, live[3].address, "cache")
        # Only reuse original lookups, never a chain of neighbouring cache hits.
        hits = conn.execute("""
            SELECT lat,lng,location_name,location_address FROM timeline_events
            WHERE trip_id=? AND location_source='amap'
              AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ? ORDER BY id DESC
        """, (trip, lat-.0002, lat+.0002, lng-.0004, lng+.0004))
        for hit in hits:
            if haversine_km(lat, lng, hit["lat"], hit["lng"]) <= .02:
                return Place(hit["location_name"], hit["location_address"], "cache")
        if row["location_source"]:
            return None
        nodes = conn.execute("""
            SELECT name,lat,lng FROM custom_milestones WHERE trip_id=?
            UNION ALL SELECT name,lat,lng FROM trip_corridor_pois WHERE trip_id=?
            UNION ALL SELECT name,lat,lng FROM services
            UNION ALL SELECT name,lat,lng FROM milestones
        """, (trip, trip))
        distance, name = min(
            ((haversine_km(lat, lng, n["lat"], n["lng"]), n["name"]) for n in nodes
             if n["name"] and abs(n["lat"]-lat) < .003 and abs(n["lng"]-lng) < .006),
            default=(float("inf"), ""),
        )
        region = region_name(self.db.parent / "terrain", lat, lng) or ""
        if distance <= .25:
            label = name if distance <= .025 else f"{name}附近"
        else:
            label = row["location_name"] or "沿途"
            d, town = min((haversine_km(lat, lng, y, x), k)
                          for k, (y, x, _) in NATIONWIDE_CHINA_GEO_DICT.items())
            if d <= 1:
                label = f"{town}附近"
            elif region and region not in label:
                label = f"{region} · {label}"
            elif d <= 30 and label in ("沿途", "自驾沿线", "自由巡航", "自驾路段"):
                label = f"距{town}约{round(d)}公里"
        return Place(label, region, "offline")

    def write(self, conn, row, place):
        title = row["title"]
        if row["event_type"] in ("parking_start", "parking_resume"):
            prefix = "停车" if row["event_type"] == "parking_start" else "再出发"
            title = f"{prefix} · {place.name}"
        result = conn.execute("""
            UPDATE timeline_events SET location_name=?,location_address=?,location_source=?,title=?
            WHERE trip_id=? AND id=? AND location_source=?
        """, (place.name, place.address, place.source, title, row["trip_id"], row["id"], row["location_source"]))
        if result.rowcount:
            return dict(row, title=title, location_name=place.name, location_address=place.address,
                        location_source=place.source)

    def prepare(self, trip, online):
        changes = []
        with connect_memory_db(self.db) as conn:
            fields = ("id,trip_id,trip_day,lat,lng,title,event_type,location_name,location_source,"
                      "event_time,summary,altitude_m,speed_kmh,capsule_id,starred")
            rows = conn.execute(f"""SELECT {fields} FROM timeline_events
                WHERE trip_id=? AND location_source='' ORDER BY id DESC LIMIT 24""", (trip,)).fetchall()
            # Keep terrain reads and distance calculations outside the SQLite write lock.
            local = [(row, self.local(conn, row)) for row in rows]
            for row, place in local:
                if change := self.write(conn, row, place):
                    changes.append(change)
            if online:
                rows = conn.execute(f"""SELECT {fields} FROM timeline_events
                    WHERE trip_id=? AND location_source='offline' AND location_retry_at<=?
                    ORDER BY (event_type='parking_start') DESC,id DESC LIMIT 24""",
                    (trip, int(time.time()))).fetchall()
                for row in rows:
                    place = self.local(conn, row)
                    if not place:
                        return changes, dict(row)
                    if change := self.write(conn, row, place):
                        changes.append(change)
        return changes, None

    def finish(self, row, place):
        with connect_memory_db(self.db) as conn:
            if place:
                return self.write(conn, row, place)
            conn.execute("""UPDATE timeline_events SET location_retry_at=?
                WHERE trip_id=? AND id=? AND location_source='offline'""",
                (int(time.time()) + 300, row["trip_id"], row["id"]))

    async def resolve(self, trip, online):
        ready = online and self.roadbook.has_amap and time.monotonic() >= self.next_request
        changes, row = await asyncio.to_thread(self.prepare, trip, ready)
        if row:
            try:
                place = await asyncio.wait_for(self.lookup(row["lat"], row["lng"]), timeout=5)
            except (httpx.HTTPError, TimeoutError, ValueError):
                place = None
            self.next_request = time.monotonic() + (2 if place else 60)
            if change := await asyncio.to_thread(self.finish, row, place):
                changes.append(change)
        return list({item["id"]: item for item in changes}.values())
