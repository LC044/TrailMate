"""Short-lived motion evidence for discretionary conversation only."""

from collections import deque
from dataclasses import dataclass, field
from math import ceil


@dataclass
class DrivingWindow:
    label: str = "等待行驶数据"
    reason: str = ""
    until: float = 0
    last: float | None = None
    moving: bool = False
    slowdowns: deque = field(default_factory=lambda: deque(maxlen=6))
    last_heading: float | None = None

    def hold(self, now, seconds, reason):
        if now + seconds >= self.until:
            self.until, self.reason = now + seconds, reason

    def remaining(self, now):
        return max(0, ceil(self.until - now))

    def sample(self, bb, now, age=0):
        speed = bb.speed_kmh
        if bb.gps_unavailable or (
            bb.gps_source == "phone_push" and age > 6 and speed >= 12
        ):
            self.label = "运动数据过期"
            self.hold(now, 15, self.label)
            self.last_heading = None
            return
        if self.last is not None and now - self.last > 6:
            self.hold(now, 15, "重新确认行驶状态")
            self.last_heading = None
        self.last = now
        if speed >= 25:
            self.moving = True
        elif self.moving and speed <= 16:
            self.moving = False
            self.slowdowns.append(now)
        while self.slowdowns and self.slowdowns[0] < now - 120:
            self.slowdowns.popleft()
        turn = (
            self.last_heading is not None
            and abs((bb.heading_deg - self.last_heading + 180) % 360 - 180) >= 30
        )
        self.last_heading = bb.heading_deg if speed >= 15 else None
        if bb.decel_3s_kmh >= 20:
            self.hold(now, 60, "急减速后等待稳定")
        if turn or bb.yaw_change_2min_deg >= 110:
            self.hold(now, 30, "转向后等待稳定")
        if len(self.slowdowns) >= 2:
            self.hold(now, 30, "反复降速，暂缓闲聊")
        if bb.decel_3s_kmh >= 20:
            self.label = "急减速"
        elif turn or bb.yaw_change_2min_deg >= 110:
            self.label = "明显转向"
        elif len(self.slowdowns) >= 2:
            self.label = "反复走停"
        elif bb.is_night_driving:
            self.label = "夜间"
        elif bb.stable_cruise:
            self.label = "稳定巡航"
        elif speed >= 72:
            self.label = "高速变化中"
        elif speed < 12:
            self.label = "低速或停车"
        else:
            self.label = "普通行驶"
