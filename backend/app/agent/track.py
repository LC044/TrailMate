"""Trusted GPX statistics, also packaged as a standalone sandbox entry point."""

import json
import math
import sys
from datetime import datetime
from xml.etree import ElementTree

VERSION = "1.0"


def points(stream):
    for _, point in ElementTree.iterparse(stream, events=("end",)):
        if point.tag.rsplit("}", 1)[-1] != "trkpt":
            continue
        yield (
            point.findtext("{*}time"),
            point.get("lat"),
            point.get("lon"),
            point.findtext("{*}ele"),
        )
        point.clear()


def summarize(rows):
    days = {}
    prev = None
    invalid = 0
    for stamp, lat, lng, elev in rows:
        try:
            t = datetime.fromisoformat(stamp)
            lat, lng = float(lat), float(lng)
            elev = float(elev) if elev is not None else None
            if (
                not (-90 <= lat <= 90 and -180 <= lng <= 180)
                or elev is not None
                and not math.isfinite(elev)
            ):
                raise ValueError()
        except (TypeError, ValueError):
            prev = None
            invalid += 1
            continue
        day = t.date().isoformat()
        entry = days.setdefault(
            day, {"points": 0, "km": 0, "gain_m": 0, "gaps": 0, "missing_elevation": 0}
        )
        entry["points"] += 1
        if elev is None:
            entry["missing_elevation"] += 1
        if prev:
            t0, y, x, z = prev
            sec = (t - t0).total_seconds()
            a = (
                math.sin(math.radians(lat - y) / 2) ** 2
                + math.cos(math.radians(lat))
                * math.cos(math.radians(y))
                * math.sin(math.radians(lng - x) / 2) ** 2
            )
            distance = 12742 * math.asin(math.sqrt(min(1, a)))
            if sec < 0 or sec > 300 or distance > max(0.01, sec * 0.06):
                entry["gaps"] += 1
            elif sec > 0:
                entry["km"] += distance
                if elev is not None and z is not None and elev > z:
                    entry["gain_m"] += elev - z
        prev = (t, lat, lng, elev)
    for entry in days.values():
        entry["km"] = round(entry["km"], 3)
        entry["gain_m"] = round(entry["gain_m"], 1)
    return {"version": VERSION, "days": days, "invalid": invalid}


if __name__ == "__main__":
    print(json.dumps(summarize(points(sys.stdin.buffer)), allow_nan=False))
