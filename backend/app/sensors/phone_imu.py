"""Short-lived, single-source evidence for GPS events. No independent triggers."""

from collections import deque
from dataclasses import replace


class PhoneImu:
    def __init__(self):
        self.owner = None
        self.samples = deque(maxlen=36)
        self.scope = None

    def release(self, owner):
        if self.owner == owner:
            self.owner = None
            self.samples.clear()

    def ingest(self, owner, data, now, scope):
        if not isinstance(data, dict):
            return None
        clean = {}
        for key, limit in (("forward", 16), ("lateral", 16), ("bump", 32), ("yaw", 95)):
            value = data.get(key)
            if type(value) not in (int, float) or not -limit <= value <= limit:
                return None
            clean[key] = value
        if self.samples:
            age = now - self.samples[-1][0]
            if age > 0.6 or self.scope != scope:
                self.release(self.owner)
            elif self.owner != owner or age < 0.07:
                return None
        self.owner = owner
        self.scope = scope
        self.samples.append((now, clean))
        return clean

    def confirm(self, event, observed, scope):
        if not self.samples or self.scope != scope:
            return event
        if not 0 <= observed - self.samples[-1][0] <= 0.45:
            return event
        rules = {
            "left": ("yaw", -1, 7),
            "right": ("yaw", 1, 7),
            "brake": ("forward", -1, 1.4),
            "accel": ("forward", 1, 1.0),
        }
        if event.kind not in rules:
            return event
        key, sign, threshold = rules[event.kind]
        streak = 0
        previous = None
        for stamp, data in self.samples:
            if observed - stamp > 2.5:
                continue
            if previous is None or stamp - previous > 0.25:
                streak = 0
            previous = stamp
            streak = streak + 1 if data[key] * sign >= threshold else 0
            if streak >= 3:
                return replace(event, detail=event.detail + " · 手机惯性同向确认")
        return event
