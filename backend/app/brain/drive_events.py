"""GPS-only observations. No model calls, camera reads or speech in the detector."""

import logging
import shutil
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..memory import TimelineService, connect_memory_db

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DriveEvent:
    kind: str
    title: str
    detail: str
    roll: float = 0
    pitch: float = 0


class DriveEvents:
    def __init__(self):
        self.scope = None
        self.last = None
        self.cool = {}
        self.sequence = 0
        self.motion = None
        self.clear()

    def clear(self):
        self.speed = deque(maxlen=180)
        self.yaw = deque(maxlen=2400)
        self.height = deque(maxlen=2400)
        self.heading = None
        self.last_turn = None
        self.bends = False
        self.straight = None
        self.traffic = False
        self.slow = None
        self.flow = None
        self.fast = None
        self.cruise = deque(maxlen=1200)
        self.motion = None

    def hud(self, now):
        if not self.motion or not 0 <= now - self.motion[0] < 1.5:
            return None
        return self.motion[1]

    def sample(self, scope, t, v, heading, alt=None, source="unknown", stop_go=False):
        if scope != self.scope:
            self.scope = scope
            self.last = None
            self.cool.clear()
        if self.last is not None and t <= self.last:
            return []
        if self.last is None or t - self.last > 6:
            self.clear()
        self.last = t
        if v is None or not 0 <= v <= 300:
            self.clear()
            return []
        items = []

        def emit(kind, title, detail, cd=60, roll=0, pitch=0):
            if t < self.cool.get(kind, 0):
                return
            self.cool[kind] = t + cd
            items.append(DriveEvent(kind, title, detail, roll, pitch))

        self.speed.append((t, v))
        while self.speed[0][0] < t - 8.5:
            self.speed.popleft()
        peak = max(s for ts, s in self.speed if t - ts <= 3.5)
        low = min(s for _, s in self.speed)
        if peak >= 34 and peak - v >= 20:
            emit(
                "brake",
                "急减速",
                f"约{peak:.0f} → {v:.0f} km/h，降速发生在 3.5 秒内",
                15,
                pitch=-min(1, (peak - v) / 35),
            )
            self.speed.clear()
            self.speed.append((t, v))
        elif len(self.speed) >= 3 and v >= 48 and v - low >= 22:
            emit(
                "accel",
                "明显提速",
                f"约{low:.0f} → {v:.0f} km/h，提速发生在 8.5 秒内",
                60,
                pitch=0.55,
            )
            self.speed.clear()
            self.speed.append((t, v))

        if heading is None or not 0 <= heading <= 360 or v < 12:
            self.heading = None
            self.last_turn = None
            self.yaw.clear()
            self.bends = False
            self.straight = None
        else:
            diff = (
                0
                if self.heading is None
                else (heading - self.heading + 180) % 360 - 180
            )
            self.heading = heading
            self.yaw.append((t, diff))
            while self.yaw[0][0] < t - 120:
                self.yaw.popleft()
            angle = sum(a for ts, a in self.yaw if t - ts <= 12)
            if abs(angle) < 15:
                self.last_turn = None
            total = sum(abs(a) for _, a in self.yaw)
            if total >= 200 and v >= 18 and not self.bends:
                self.bends = True
                emit("bends", "连续转弯", f"近两分钟累计航向变化约{total:.0f}°", 180)
            if self.bends:
                if v >= 20 and sum(abs(a) for ts, a in self.yaw if t - ts <= 8) < 12:
                    if self.straight is None:
                        self.straight = t
                    if t - self.straight >= 5:
                        self.bends = False
                        self.straight = None
                        self.yaw.clear()
                        emit(
                            "straight",
                            "转弯后恢复直行",
                            "连续转向后，航向趋于稳定",
                            180,
                        )
                else:
                    self.straight = None
            elif abs(angle) >= 155 and len(self.yaw) >= 3:
                emit(
                    "reverse",
                    "疑似掉头",
                    f"12 秒内航向变化约{abs(angle):.0f}°",
                    45,
                    roll=0.45 if angle > 0 else -0.45,
                )
                self.yaw.clear()
            elif abs(angle) >= 40 and abs(diff) > 2 and angle * diff > 0:
                side = "右" if angle > 0 else "左"
                if side != self.last_turn and t >= self.cool.get("turn", 0):
                    self.last_turn = side
                    emit(
                        "right" if angle > 0 else "left",
                        f"向{side}转弯",
                        f"航向向{side}变化约{abs(angle):.0f}°",
                        8,
                        roll=0.65 if angle > 0 else -0.65,
                    )
                    self.cool["turn"] = t + 13

        if 2 <= v < 12:
            if self.slow is None:
                self.slow = t
        else:
            self.slow = None
        if (stop_go and v < 35) or (self.slow is not None and t - self.slow >= 25):
            if not self.traffic:
                emit(
                    "traffic",
                    "持续低速或走停",
                    "速度轨迹显示低速行驶或反复降速，原因未确认",
                    120,
                    roll=0.28,
                )
            self.traffic = True
        if self.traffic and v >= 35:
            if self.flow is None:
                self.flow = t
            if t - self.flow >= 30:
                emit("flow", "恢复行驶", "低速后已连续 30 秒保持 35 km/h 以上", 120)
                self.traffic = False
        else:
            self.flow = None

        if v > 110:
            if self.fast is None:
                self.fast = t
            elif t - self.fast >= 10:
                emit(
                    "fast",
                    "持续较高车速",
                    f"车速持续超过 110 km/h，当前约{v:.0f} km/h。未核对道路限速",
                    600,
                )
        else:
            self.fast = None
        if 72 <= v <= 110 and self.heading is not None:
            self.cruise.append((t, v))
            while len(self.cruise) > 1 and self.cruise[1][0] <= t - 60:
                self.cruise.popleft()
            speeds = [s for _, s in self.cruise]
            if (
                t - self.cruise[0][0] >= 60
                and max(speeds) - min(speeds) <= 6
                and sum(abs(a) for ts, a in self.yaw if t - ts <= 60) < 15
            ):
                emit(
                    "cruise",
                    "平稳巡航",
                    f"连续一分钟车速和航向较稳定，当前约{v:.0f} km/h",
                    1800,
                )
        else:
            self.cruise.clear()

        if v < 12 or source not in ("sensor", "terrain", "simulation") or alt is None:
            self.height.clear()
        else:
            if self.height and self.height[-1][2] != source:
                self.height.clear()
            self.height.append((t, alt, source))
            while self.height[0][0] < t - 120:
                self.height.popleft()
            if len(self.height) >= 8 and t - self.height[0][0] >= 60:
                delta = alt - self.height[0][1]
                if abs(delta) >= 60 and abs(alt - self.height[-3][1]) < 25:
                    word = "上升" if delta > 0 else "下降"
                    basis = "地形估算" if source == "terrain" else "高度读数"
                    emit(
                        "climb" if delta > 0 else "descent",
                        "持续爬升" if delta > 0 else "持续下降",
                        f"{basis}在{t - self.height[0][0]:.0f}秒内{word}约{abs(delta):.0f}米",
                        300,
                    )
                    self.height.clear()
        for item in items:
            if item.roll or item.pitch:
                self.sequence += 1
                self.motion = (
                    t,
                    {
                        "seq": self.sequence,
                        "kind": item.kind,
                        "roll": item.roll,
                        "pitch": item.pitch,
                    },
                )
                break
        return items


def archive(db, trip, day, events, position, stamp, folder, frame=None, reserve=0):
    """Frozen trip, timestamp and frame so that switching trips cannot retag an event."""
    timeline = TimelineService(db, trip)
    rows = []
    for e in events:
        path = ""
        if frame is not None and e.kind in ("brake", "bends", "climb", "descent"):
            try:
                if shutil.disk_usage(folder).free < reserve * 1024**3:
                    raise OSError("Reserved disk space")
                target = Path(folder) / f"DRIVE_{uuid4().hex}.jpg"
                frame.convert("RGB").save(target, "JPEG", quality=85)
                path = str(target)
            except Exception:
                log.warning("Drive snapshot unavailable", exc_info=True)
        try:
            row = timeline.record_event(
                day,
                "drive_" + e.kind,
                e.title,
                e.detail,
                photo_path=path,
                event_time_override=stamp,
                **position,
            )
            rows.append(row)
        except Exception:
            log.exception("Cannot archive driving event %s", e.kind)

    return rows


def day_summary(db, trip, day):
    with connect_memory_db(db) as conn:
        counts = dict(
            conn.execute(
                """SELECT event_type,count(*) FROM timeline_events
          WHERE trip_id=? AND trip_day=? AND (event_type GLOB 'drive_*' OR event_type='parking_start')
          GROUP BY event_type""",
                (trip, day),
            )
        )
    labels = [
        ("转弯", ("drive_left", "drive_right")),
        ("疑似掉头", ("drive_reverse",)),
        ("连续转弯", ("drive_bends",)),
        ("提速", ("drive_accel",)),
        ("急减速", ("drive_brake",)),
        ("持续低速", ("drive_traffic",)),
        ("巡航", ("drive_cruise",)),
        ("较高车速", ("drive_fast",)),
        ("爬升", ("drive_climb",)),
        ("下降", ("drive_descent",)),
        ("停留", ("parking_start",)),
    ]
    parts = []
    for name, keys in labels:
        count = sum(counts.get(k, 0) for k in keys)
        if count:
            parts.append(f"{name} {count} 次")
    return {"trip": trip, "day": day, "summary": " · ".join(parts), "counts": counts}
