"""Local, derived daily patterns. No addresses or coordinates in the dashboard summary."""

from collections import Counter
from datetime import date, timedelta

from ..memory.trip_state import connect_memory_db
from .repository import haversine_km


def period(hour):
    for end, label in (
        (6, "凌晨"),
        (11, "上午"),
        (14, "中午"),
        (18, "下午"),
        (22, "晚上"),
        (24, "深夜"),
    ):
        if hour < end:
            return label


def pattern(samples):
    if samples:
        label, count = Counter(samples).most_common(1)[0]
        if count >= 3 and count / len(samples) >= 0.6:
            return label
    return ""


def place_name(name):
    if not name or name.startswith(
        ("沿途", "定位", "等待", "自由巡航", "刚经过", "自驾沿线", "位置未知")
    ):
        return ""
    return name


class PlaceHistory:
    def __init__(self, row):
        self.point = (row["lat"], row["lng"])
        self.name = ""
        self.days = {}
        self.times = []
        self.activities = {}
        self.ids = set()

    def add(self, row):
        ts = row["arrived_at"]
        day = ts[:10]
        self.ids.add(row["event_id"])
        self.name = place_name(row["location_name"]) or self.name
        if row["activity"]:
            self.activities[day] = row["activity"]
        if self.times and row["epoch"] - self.times[-1] < 1800:
            return
        self.days.setdefault(day, period(int(ts[11:13])))
        self.times.append(row["epoch"])

    def summary(self):
        return {
            "name": self.name or "未命名停车点",
            "visits": len(self.times),
            "days": len(self.days),
            "last_day": next(reversed(self.days)),
            "period": pattern(list(self.days.values())),
            "activity": pattern([self.activities.get(d, "") for d in self.days]),
        }


class DailyMemory:
    def __init__(self):
        self.places = []
        self.week = []
        self.departure = ""
        self.enabled = False

    def near(self, point):
        distances = ((haversine_km(*point, *p.point), p) for p in self.places)
        return min(
            (item for item in distances if item[0] <= 0.1),
            key=lambda t: t[0],
            default=(0, None),
        )[1]

    def overview(self):
        frequent = [p.summary() for p in self.places if len(p.days) >= 3 and p.name]
        frequent.sort(
            key=lambda p: (p["days"], p["visits"], p["last_day"]), reverse=True
        )
        return {
            "week": self.week,
            "departure": self.departure,
            "enabled": self.enabled,
            "frequent": frequent[:5],
            "revisited": sum(len(p.times) > 1 for p in self.places),
        }

    @classmethod
    def read(cls, db, trip, simulated, today, enabled=True):
        result = cls()
        result.enabled = enabled
        end = date.fromisoformat(today)
        start = (end - timedelta(days=89)).isoformat()
        params = (trip, start, (end + timedelta(days=1)).isoformat(), int(simulated))
        with connect_memory_db(db) as conn:
            rows = conn.execute(
                """
                SELECT date(started_at) AS day,min(started_at) AS first,count(*) AS drives,
                    sum(distance_km) AS km,sum(max(0,unixepoch(ended_at)-unixepoch(started_at))) AS seconds
                FROM drive_legs WHERE trip_id=? AND started_at>=? AND started_at<?
                AND (source='mock_g318')=? GROUP BY date(started_at)
            """,
                params,
            )
            by_day = {r["day"]: dict(r) for r in rows}
            for i in range(6, -1, -1):
                day = (end - timedelta(days=i)).isoformat()
                result.week.append(
                    by_day.get(day, {"day": day, "drives": 0, "km": 0, "seconds": 0})
                )
            if not enabled:
                return result
            result.departure = pattern(
                [period(int(r["first"][11:13])) for r in by_day.values()]
            )
            visits = conn.execute(
                """
                SELECT v.*,unixepoch(v.arrived_at) AS epoch,e.lat,e.lng,e.location_name
                FROM daily_visits v JOIN timeline_events e ON e.id=v.event_id
                WHERE e.trip_id=? AND v.arrived_at>=? AND v.arrived_at<?
                AND (v.source='mock_g318')=? AND v.source IN ('mock_g318','phone_push','usb_serial')
                AND e.event_type='parking_start' AND (e.lat<>0 OR e.lng<>0)
                AND e.lat BETWEEN -90 AND 90 AND e.lng BETWEEN -180 AND 180
                ORDER BY v.arrived_at,v.event_id
            """,
                params,
            ).fetchall()
        for row in visits:
            p = result.near((row["lat"], row["lng"]))
            if not p:
                p = PlaceHistory(row)
                result.places.append(p)
            p.add(row)
        return result

    def welcome(self, visit):
        p = self.near(visit.point[:2])
        if not self.enabled:
            return ""
        if not p or visit.event_id not in p.ids or len(p.days) < 2:
            today = self.week[-1]
            if today["drives"] >= 2 and today["km"] >= 1:
                return f"今天已经跑了{today['drives']}段路，合起来约{today['km']:.1f}公里。每段都记下了。"
            return ""
        info = p.summary()
        if info["period"] and info["period"] == p.days[info["last_day"]]:
            return f"又是{info['period']}来这儿，最近有{info['days']}天在附近停过车。"
        days = list(p.days)
        gap = (date.fromisoformat(days[-1]) - date.fromisoformat(days[-2])).days
        when = "昨天" if gap == 1 else f"{gap}天前"
        return f"{when}咱们也在这附近停过车，又来了一趟。"
