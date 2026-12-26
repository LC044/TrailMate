"""The model suggests an order. Only the host can resolve nodes and price a leg."""

import asyncio
import itertools
import math
import re
from functools import lru_cache

import httpx

from ..roadbook.trip_manager import wgs84_to_gcj02
from .ledger import Missing, digest


def itinerary(db, trip):
    meta = db.execute(
        """SELECT route_mode, current_day, started_date, origin_name,
                      destination_name FROM trip_meta WHERE trip_id=?""",
        (trip,),
    ).fetchone()
    if not meta:
        raise Missing()
    if meta["route_mode"] == "cruise":
        nodes = []
    elif meta["route_mode"] == "custom":
        nodes = db.execute(
            "SELECT * FROM custom_milestones WHERE trip_id=? ORDER BY route_order",
            (trip,),
        )
    else:
        nodes = db.execute("SELECT * FROM milestones ORDER BY route_order")
    return dict(meta), {f"node-{i}": dict(n) for i, n in enumerate(nodes)}


def confirmed_days(db, trip):
    rows = db.execute(
        """SELECT d.*,m.name,m.visited_at,m.route_order FROM trip_route_days d
        JOIN agent_trip_state s USING(trip_id,route_revision)
        JOIN custom_milestones m ON d.trip_id=m.trip_id AND m.route_order BETWEEN d.start_order AND d.end_order
        WHERE d.trip_id=? ORDER BY d.trip_day,m.route_order""",
        (trip,),
    )
    days = {}
    for r in rows:
        day = days.setdefault(
            r["trip_day"],
            {
                "day": r["trip_day"],
                "depart": r["depart_min"],
                "finish": r["finish_min"],
                "drive": r["drive_min"],
                "stop": r["stop_min"],
                "reserve": r["reserve_min"],
                "priced_at": r["priced_at"],
                "names": [],
                "visited": 0,
            },
        )
        day["names"].append(r["name"])
        if r["route_order"] > r["start_order"] and r["visited_at"]:
            day["visited"] += 1
    return list(days.values())


def signature(meta, nodes):
    return digest(
        [
            meta,
            [
                (k, n["id"], n["name"], n["lat"], n["lng"], n["visited_at"])
                for k, n in nodes.items()
            ],
        ]
    )


def anchor(nodes):
    return max((i for i, n in enumerate(nodes.values()) if n["visited_at"]), default=0)


def check_order(nodes, order):
    original = list(nodes)
    prefix = anchor(nodes) + 1
    if not original:
        return "自由巡航没有固定路线"
    if len(order) != len(nodes) or set(order) != set(nodes):
        return "节点有重复、缺失或尚未核实的位置"
    if original[:prefix] != order[:prefix]:
        return "建议涉及已经走过的路段"
    if any(
        not (-90 <= n["lat"] <= 90 and -180 <= n["lng"] <= 180)
        or (abs(n["lat"]) + abs(n["lng"]) < 0.0001)
        for n in nodes.values()
    ):
        return "存在未定位的节点"
    return ""


def unresolved_conditions(goal, constraints):
    """Never accept model claims as proof of a time window or a reservation."""
    text = goal + " " + str(constraints.get("instruction", ""))
    missing = []
    if re.search(
        "天黑前|日落前|不走夜路|避开夜路|不开夜车", text
    ) and not constraints.get("latest_min"):
        missing.append("请在行程规划中填写当地最晚抵达时间，当前无法核验各日天光")
    if re.search(
        "(?:订好|订了|预订了|已订|订过).{0,8}(?:住宿|酒店|民宿|宾馆)|(?:住宿|酒店|民宿|宾馆).{0,6}(?:订好|已订|不能换|别动|不变)",
        text,
    ) and not constraints.get("fixed_stays"):
        missing.append("请在行程规划中选择已订住宿对应的路线节点")
    if re.search("必须有房|保证有房|确认有房|一定有房", text):
        missing.append("无法核验实时余房，需向住宿方确认")
    return missing


def minutes(value, default, maximum=1439):
    if value is None:
        return default
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("INVALID_MINUTES")
    return value


def schedule(order, legs, constraints, start_day):
    """Minimize the longest driving day with the declared stops and daily time window."""
    days = constraints.get("days", 1)
    if type(days) is not int or not 1 <= days <= 30 or days >= len(order):
        return [], ["行程天数与可拆分路段不匹配"]
    required = constraints.get("required_nodes", [])
    fixed = constraints.get("fixed_stays", [])
    if not all(
        isinstance(ls, list) and all(isinstance(k, str) for k in ls)
        for ls in [required, fixed]
    ):
        return [], ["请核对必到点和住宿编号"]
    absent = [k for k in required + fixed if k not in order]
    if absent:
        return [], ["未找到必到点或固定住宿 " + "、".join(absent)]
    if len(fixed) >= days:
        return [], ["固定住宿超过可安排的夜数，请增加天数"]
    start = minutes(constraints.get("depart_min"), 480)
    end = minutes(constraints.get("latest_min"), 1439)
    buffer = minutes(constraints.get("reserve_min"), 30)
    cap = minutes(constraints.get("max_drive_min"), 1439)
    if constraints.get("avoid_night") in (True, "required") and not constraints.get(
        "latest_min"
    ):
        return [], ["缺少可靠天光信息，请指定最晚抵达时间"]
    stops = constraints.get("stop_minutes", {})
    if not isinstance(stops, dict) or set(stops) - set(order):
        return [], ["停留点不在本次行程内"]
    if any(x is None for x in legs):
        return [], ["缺少道路耗时，无法确认到达时间"]
    dwell = [minutes(stops.get(k), 0) for k in order]

    @lru_cache(None)
    def solve(day, i):
        if day == days:
            return (0, []) if i == len(order) - 1 else None
        best = None
        drive = rest = 0
        for j in range(i + 1, len(order)):
            drive += legs[j - 1]["minutes"]
            rest += dwell[j]
            finish = start + drive + rest + buffer
            if finish > end or drive > cap:
                break
            if day < len(fixed) and fixed[day] != order[j]:
                continue
            tail = solve(day + 1, j)
            if tail is None:
                continue
            score = max(drive, tail[0])
            if not best or score < best[0]:
                best = (
                    score,
                    [
                        {
                            "day": start_day + day,
                            "order": order[i : j + 1],
                            "depart": start,
                            "drive": drive,
                            "stop": rest,
                            "reserve": buffer,
                            "finish": finish,
                        },
                        *tail[1],
                    ],
                )
        return best

    solution = solve(0, 0)
    if not solution:
        return [], ["固定住宿、行车上限或时间窗冲突，请增加天数或减少停留"]
    return solution[1], []


class RoadTimes:
    def __init__(self, key, allowed, clock):
        self.key, self.allowed, self.clock = key, allowed, clock
        self.limit = asyncio.Semaphore(3)

    async def leg(self, client, a, b):
        if not self.key or self.key.startswith("your-"):
            return None

        def location(n):
            lat, lng = wgs84_to_gcj02(n["lat"], n["lng"])
            return f"{lng:.6f},{lat:.6f}"

        async with self.limit:
            if not self.allowed():
                return None
            try:
                response = await client.get(
                    "https://restapi.amap.com/v3/direction/driving",
                    params={
                        "key": self.key,
                        "origin": location(a),
                        "destination": location(b),
                        "extensions": "base",
                    },
                )
                response.raise_for_status()
                data = response.json()
                if data.get("status") != "1":
                    return None
                path = data["route"]["paths"][0]
                meters, seconds = int(path["distance"]), int(path["duration"])
                if meters > 0 and seconds > 0:
                    return {
                        "meters": meters,
                        "minutes": math.ceil(seconds / 60),
                        "source": "amap",
                        "at": self.clock(),
                    }
            except (httpx.HTTPError, ValueError, IndexError, TypeError, KeyError):
                return None

    async def fetch(self, nodes, pairs):
        async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
            results = await asyncio.gather(
                *(self.leg(client, nodes[a], nodes[b]) for a, b in pairs)
            )
        return dict(zip(pairs, results))


async def evaluate(store, job, draft, constraints, roads):
    def capture():
        with store.db(False) as db:
            return itinerary(db, job["trip_id"])

    meta, nodes = await asyncio.to_thread(capture)
    order = draft["order"] or list(nodes)
    problem = check_order(nodes, order)
    if problem:
        draft["missing"].append(problem)
        return False
    first = anchor(nodes)
    if first >= len(nodes) - 1:
        draft["missing"].append("没有可重新规划的剩余路段")
        return False
    options = [list(nodes)]
    if order != options[0]:
        options.append(order)
    pairs = list(
        dict.fromkeys(
            (a, b)
            for option in options
            for a, b in zip(option[first:], option[first + 1 :])
        )
    )
    if len(pairs) > 80:
        draft["missing"].append("长途路线请分段核对")
        return False
    facts = await roads.fetch(nodes, pairs)
    draft["plans"] = []
    for option in options:
        suffix = option[first:]
        legs = [facts.get((a, b)) for a, b in itertools.pairwise(suffix)]
        days, errors = schedule(suffix, legs, constraints, meta["current_day"])
        draft["plans"].append(
            {
                "order": option,
                "names": [nodes[k]["name"] for k in option],
                "anchor": first,
                "legs": legs,
                "days": days,
                "conflicts": errors,
            }
        )
    draft["missing"].extend(draft["plans"][-1]["conflicts"])
    draft["basis"] = signature(meta, nodes)
    draft["constraints"] = constraints
    if len(options) == 1 or draft["missing"] or "itinerary" not in draft["refs"]:
        return False
    draft["valid_until"] = min(x["at"] for x in draft["plans"][-1]["legs"]) + 1800000
    return True
