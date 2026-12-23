"""Short-lived lodging evidence and a reversible day boundary over the original roadbook."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass

import httpx

from ..roadbook import haversine_km

NAME = re.compile(r"[\u4e00-\u9fffA-Za-z0-9·（）() -]{1,48}")
QUERY = re.compile(
    r"(?:帮我|帮忙)?(?:查查|查一下|查看|看看|规划一下)?(?:今晚住哪[里儿]?|今晚的?住宿|前方住宿|今晚在哪落脚|落脚方案|今晚住哪家酒店)[吧呢啊吗。？?！]*"
)
CONFIRM = re.compile(r"确认今晚在(.{1,48})落脚[。！]*")
ERRORS = (TimeoutError, httpx.HTTPError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OSError)


def identity(node):
    return [node.get(k) for k in ("id", "name", "lat", "lng")]


def route(bb):
    if bb.off_route or bb.gps_unavailable or bb.is_cruise_mode:
        return []
    return [n for n in bb.ahead_milestones[:4] if not n.get("visited_at")]


def key(bb):
    return (bb.trip_id, bb.trip_day, bb.destination_name, [identity(n) for n in route(bb)])


def towns(bb):
    return [
        n
        for n in route(bb)
        if n.get("category") in ("town", "city")
        and NAME.fullmatch(str(n.get("name") or ""))
        and n.get("lat") is not None
        and n.get("lng") is not None
    ][:2]


def arrival(clock, minutes):
    hour, minute = map(int, clock.split(":")[:2])
    total = hour * 60 + minute + minutes
    return ("次日" if total >= 1440 else "") + f"{total // 60 % 24:02d}:{total % 60:02d}"


@dataclass
class Option:
    node: dict
    minutes: int | None
    source: str
    hotels: list[str]
    delay: int | None


class OvernightPlanner:
    def __init__(self, companion, roadbook):
        self.store = companion
        self.roadbook = roadbook
        self.signature = None
        self.origin = None
        self.valid_until = 0
        self.options = []
        self.token = ""
        self.lock = asyncio.Lock()
        self.closed = False
        self.baseline = {}
        self.voice_offer = None
        try:
            self.saved = json.loads(companion.get(0, "overnight", "stop") or "{}")
            if not isinstance(self.saved, dict):
                self.saved = {}
        except (ValueError, sqlite3.Error):
            self.saved = {}

    def current(self, bb):
        if self.closed or bb.trip_id != self.store.trip or self.saved.get("day") != bb.trip_day:
            return ""
        if self.saved.get("destination") != bb.destination_name:
            return ""
        return next((n["name"] for n in towns(bb) if identity(n) == self.saved.get("node")), "")

    def sections(self, bb):
        """Partition the live route window without changing the road geometry or safety horizon."""
        ahead = route(bb)
        if not self.current(bb):
            return ahead, []
        end = next(i for i, n in enumerate(ahead) if identity(n) == self.saved["node"]) + 1
        return ahead[:end], ahead[end:]

    def valid(self, bb):
        return (
            not self.closed
            and self.signature == key(bb)
            and time.monotonic() < self.valid_until
            and haversine_km(*self.origin, bb.lat, bb.lng) < 3
        )

    async def prepare(self, bb):
        async with self.lock:
            if self.closed or bb.trip_id != self.store.trip or not towns(bb):
                return []
            if self.valid(bb) and (self.online or bb.network_tier != "L1" or not self.roadbook.has_amap):
                return self.view(bb)
            signature = key(bb)
            origin = (bb.lat, bb.lng)
            started = time.monotonic()
            online = bb.network_tier == "L1" and self.roadbook.has_amap
            chain = route(bb)
            candidates = towns(bb)
            options = []
            for node in candidates:
                if self.closed or signature != key(bb):
                    return []
                minutes = None
                if online and bb.network_tier == "L1":
                    try:
                        minutes = await self.roadbook.driving_minutes(origin, chain[: chain.index(node) + 1])
                    except ERRORS:
                        pass
                if self.closed or signature != key(bb):
                    return []
                try:
                    source, hotels = await self.roadbook.lodging_near(
                        node, online=online and bb.network_tier == "L1"
                    )
                except ERRORS:
                    source, hotels = "暂无资料", []
                hotels = [h for h in hotels if isinstance(h, str) and NAME.fullmatch(h)][:3]
                options.append(Option(node, minutes, source, hotels, None))
            if self.closed or key(bb) != signature or haversine_km(*origin, bb.lat, bb.lng) >= 3:
                return []
            # Compare predicted absolute arrival with the first estimate for this town today.
            current_baseline = {}
            for option in options:
                if option.minutes is not None:
                    stamp = (bb.trip_day, bb.destination_name, *identity(option.node))
                    eta = started + option.minutes * 60
                    initial = self.baseline.get(stamp, eta)
                    option.delay = round((eta - initial) / 60)
                    current_baseline[stamp] = initial
            self.baseline = current_baseline
            self.signature, self.origin, self.online = signature, origin, online
            self.valid_until = started + 300
            self.token = secrets.token_hex(12)
            self.options = options
            self.clock = bb.local_time_str
            self.started = started
            return self.view(bb)

    def view(self, bb):
        if not self.valid(bb):
            return []
        solar = (bb.daylight_window or {}).get("solar") or {}
        light = solar.get("remaining_to_dark_min") if solar.get("now_hhmm") == bb.local_time_str else None
        rows = []
        for index, option in enumerate(self.options):
            minutes = option.minutes
            margin = None
            if minutes is not None and isinstance(light, (float, int)):
                margin = round(light - minutes + (time.monotonic() - self.started) / 60)
            rows.append(
                {
                    "name": option.node["name"],
                    "index": index,
                    "eta": arrival(self.clock, minutes) if minutes else "",
                    "margin": margin,
                    "delay": option.delay,
                    "hotels": option.hotels,
                    "source": option.source,
                }
            )
        # Keep route order unless the later stop is also inside the daylight window.
        eligible = [r for r in rows if r["margin"] is not None and r["margin"] >= 30]
        if eligible:
            pick = eligible[-1]
            if pick["delay"] is not None and pick["delay"] >= 30:
                pick = eligible[0]
            rows.sort(key=lambda r: r != pick)
        return rows

    def snapshot(self, bb):
        rows = self.view(bb)
        today, later = self.sections(bb)
        return {
            "token": self.token if rows else "",
            "options": rows,
            "stop": self.current(bb),
            "today": [n["name"] for n in today],
            "later": [n["name"] for n in later],
            "day": bb.trip_day,
            "trip": bb.trip_id,
            "as_of": self.clock if rows else "",
        }

    def commit(self, bb, token, index):
        if self.closed or bb.trip_id != self.store.trip or bb.cognitive_load == "high":
            return "当前无法调整落脚计划。"
        if index is None:
            data = {}
            reply = "已撤销今晚的落脚安排，原路线保留。"
        else:
            if not self.valid(bb) or not token or token != self.token or not 0 <= index < len(self.options):
                return "地点或路线已变化，请重新查看落脚方案。"
            if bb.cognitive_load != "low":
                return "请等路况平稳后再确认落脚地点。"
            node = self.options[index].node
            data = {"day": bb.trip_day, "node": identity(node), "destination": bb.destination_name}
            reply = f"今天先到{node['name']}，后续路线留到明天，未预订酒店。"
        try:
            self.store.save(0, "overnight", "stop", json.dumps(data, ensure_ascii=False), nonblocking=True)
        except sqlite3.Error:
            return "暂时无法保存，落脚计划未变。"
        self.saved = data
        self.voice_offer = None
        self.valid_until = 0
        return reply

    def conflict(self, bb):
        """A daytime scheduling opportunity, never a substitute for P1 night-pass warnings."""
        solar = (bb.daylight_window or {}).get("solar") or {}
        if (
            bb.speed_kmh <= 10
            or bb.is_night_driving
            or self.current(bb)
            or (bb.daylight_window or {}).get("should_voice_warn")
            or not 0 < (solar.get("remaining_to_dark_min") or 0) <= 180
        ):
            return None
        rows = self.view(bb)
        if not rows or not any(r["margin"] is not None and r["margin"] < 30 for r in rows):
            return None
        if any(r["margin"] is not None and r["margin"] >= 30 for r in rows):
            return "后面的城镇到达时间接近天黑了，要不要看看前面更早能到的落脚点？"
        return "按地图估算，留给咱们的白天时间不太宽裕，要不要先看看落脚方案？"

    def describe(self, bb):
        rows = self.view(bb)
        if not rows:
            return "暂时没有可核实的前方城镇和住宿资料。"
        row = rows[0]
        self.voice_offer = (self.token, row["index"], row["name"], time.monotonic() + 60)
        eta = f"地图预计{row['eta']}到" if row["eta"] else "车程待核实"
        if row["margin"] is not None and row["margin"] <= 0:
            eta += "，预计要走夜路"
        if (row["delay"] or 0) >= 15:
            eta += f"，比首次估计晚约{row['delay']}分钟"
        hotel = f"{row['source']}有{row['hotels'][0]}，余房未确认" if row["hotels"] else "住宿还没查到"
        return f"前方有{row['name']}，{eta}。{hotel}。要调整今天的安排，可以说确认今晚在{row['name']}落脚。"

    async def listen(self, text, bb):
        text = text.strip()
        if text.rstrip("。！") == "撤销今晚落脚安排":
            return self.commit(bb, "", None)
        match = CONFIRM.fullmatch(text)
        if match:
            offer = self.voice_offer
            if not offer or time.monotonic() >= offer[3] or match[1] != offer[2]:
                return "请先问我今晚住哪，核对地点后再确认。"
            return self.commit(bb, offer[0], offer[1])
        if not QUERY.fullmatch(text):
            return None
        if bb.cognitive_load != "low":
            return "先专心开车，等路况平稳再看住宿。"
        if self.current(bb):
            return f"今晚的落脚点是{self.current(bb)}，没有预订酒店。"
        try:
            await asyncio.wait_for(self.prepare(bb), timeout=6)
        except TimeoutError:
            return "地图查询超时，暂时无法确认住宿。"
        return self.describe(bb)
