"""Offline WGS84 HGT and GCJ-02 administrative polygons, under data/terrain."""

import json
import math
from functools import lru_cache
from pathlib import Path


def read_elevation(folder: Path, lat: float, lng: float) -> int | None:
    y, x = math.floor(lat), math.floor(lng)
    tile = (
        f"{'N' if y >= 0 else 'S'}{abs(y):02d}{'E' if x >= 0 else 'W'}{abs(x):03d}.hgt"
    )
    try:
        with (folder / tile).open("rb") as f:
            size = {3601**2 * 2: 3601, 1201**2 * 2: 1201}.get(f.seek(0, 2))
            if not size:
                return None
            row = round((y + 1 - lat) * (size - 1))
            col = round((lng - x) * (size - 1))
            f.seek(2 * (row * size + col))
            raw = f.read(2)
            value = int.from_bytes(raw, "big", signed=True)
            return value if len(raw) == 2 and -500 <= value <= 9000 else None
    except OSError:
        return None


@lru_cache(maxsize=2)
def _regions(path: Path, mtime: int):
    return json.loads(path.read_text(encoding="utf-8"))


def _inside(ring, x, y):
    ax, ay = ring[-1][:2]
    inside = False
    for point in ring:
        bx, by = point[:2]
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        ax, ay = bx, by
    return inside


def region_name(folder: Path, lat: float, lng: float) -> str | None:
    from .trip_manager import wgs84_to_gcj02

    y, x = wgs84_to_gcj02(lat, lng)
    path = folder / "regions.json"
    try:
        matches = {
            name
            for west, south, east, north, name, rings in _regions(
                path, path.stat().st_mtime_ns
            )
            if west <= x <= east
            and south <= y <= north
            and _inside(rings[0], x, y)
            and not any(_inside(hole, x, y) for hole in rings[1:])
        }
        return matches.pop() if len(matches) == 1 else None
    except (OSError, ValueError, TypeError, IndexError, KeyError):
        return None
