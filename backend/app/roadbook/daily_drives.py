"""Single drives inside a journey. Only confirmed parking ends a leg at a stop."""

import time

from ..memory.trip_state import connect_memory_db
from .repository import haversine_km


def stamp(now):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))


def list_legs(db, trip, day=None, limit=200):
    with connect_memory_db(db) as conn:
        rows = conn.execute(
            """
            SELECT d.*, coalesce(a.location_name,d.start_place) AS origin,
                   coalesce(b.location_name,d.end_place) AS destination,
                   max(0,unixepoch(d.ended_at)-unixepoch(d.started_at)) AS seconds
            FROM drive_legs d LEFT JOIN timeline_events a ON a.id=d.start_event
            LEFT JOIN timeline_events b ON b.id=d.end_event
            WHERE d.trip_id=? AND (? IS NULL OR d.trip_day=?)
            ORDER BY d.id DESC LIMIT ?
        """,
            (trip, day, day, limit),
        )
        return [dict(row) for row in rows]


class DailyDrives:
    def __init__(self, timeline):
        self.timeline = timeline
        self.db = timeline.db_path
        self.trip = timeline.trip_id
        self.leg = None
        with connect_memory_db(self.db) as conn:
            conn.execute(
                "UPDATE drive_legs SET finished=1 WHERE trip_id=? AND finished=0",
                (self.trip,),
            )

    def flush(self, finished=False, end_event=None):
        if not self.leg:
            return
        with connect_memory_db(self.db) as conn:
            conn.execute(
                """UPDATE drive_legs SET ended_at=?,end_place=?,distance_km=?,finished=?,end_event=?
                            WHERE id=? AND trip_id=?""",
                (
                    stamp(self.last),
                    self.place,
                    round(self.km, 3),
                    int(finished),
                    end_event,
                    self.leg,
                    self.trip,
                ),
            )
        self.saved = self.last
        if finished:
            self.leg = None

    def tick(self, bb, parking, now):
        source = bb.gps_source
        scope = (bb.trip_day, stamp(now)[:10], source)
        if self.leg and (
            self.scope != scope or now - self.last > 300 or now < self.last
        ):
            self.flush(True)
        if not parking.fresh:
            return
        visit = parking.state.visit
        if visit and visit.logged and visit.reason != "traffic":
            if self.leg:
                self.last, self.place = max(self.started, visit.start), visit.place
                self.flush(True, visit.event_id)
            return
        point = (bb.lat, bb.lng)
        if not self.leg:
            if bb.speed_kmh < 5 or visit:
                return
            place = bb.current_section
            spot = parking.state.last_spot
            if spot and haversine_km(*point, spot["lat"], spot["lng"]) < 0.2:
                place = spot["place"]
            start = self.timeline.record_event(
                bb.trip_day,
                "drive_start",
                "开始行驶",
                location_name=place,
                lat=bb.lat,
                lng=bb.lng,
                altitude_m=bb.altitude_m,
                speed_kmh=bb.speed_kmh,
                event_time_override=stamp(now),
            )
            with connect_memory_db(self.db) as conn:
                self.leg = conn.execute(
                    """
                    INSERT INTO drive_legs(trip_id,trip_day,source,started_at,ended_at,start_place,end_place,start_event)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        self.trip,
                        bb.trip_day,
                        source,
                        stamp(now),
                        stamp(now),
                        place,
                        place,
                        start["id"],
                    ),
                ).lastrowid
            self.scope, self.km, self.saved, self.started = scope, 0.0, now, now
            self.last, self.point = now, point
        gap = now - self.last
        distance = haversine_km(*self.point, *point)
        if 0 < gap <= 15 and bb.speed_kmh >= 2 and distance <= 0.025 + 0.065 * gap:
            self.km += distance
        self.point, self.last, self.place = point, now, bb.current_section
        if now - self.saved >= 10:
            self.flush()
