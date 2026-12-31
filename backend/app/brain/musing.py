"""Cabin adapter for the portable companion."""

import json
import re
import sqlite3
import time

from ..companion_core import Companion
from ..companion_core.mind import FAVORITE, REST, SUN
from ..memory import connect_memory_db

__all__ = ["FAVORITE", "SHOP_RULE", "SUN", "Musing"]

SHOP_RULE = re.compile(
    r"你那家(?:小店|店|面馆)(?:下雨天|雨天|下雪天)(?:有什么|有没有)(?:特别的)?规矩[呢啊呀]?[？?。]*"
)


class Musing(Companion):
    def __init__(self, owner, personality):
        self.owner = owner
        super().__init__(
            personality, permits=owner.rapport.permits, presence=owner.rapport.presence
        )
        self.reload()

    def reload(self):
        self.reset_projects()
        self._dirty = None
        self._version = None
        try:
            with connect_memory_db(self.owner.db, nonblocking=True) as db:
                db.execute("BEGIN")
                self._version = self._consent(db)
                row = db.execute(
                    "SELECT body FROM companion_notes WHERE trip_id=? AND kind='imagination' AND day=0 AND tag='projects'",
                    (self.owner.trip,),
                ).fetchone()
                if self._version and row:
                    self.restore(json.loads(row[0]))
        except (sqlite3.Error, ValueError, TypeError):
            self._version = None

    def _consent(self, db):
        row = db.execute(
            "SELECT epoch,consent_revision,review_enabled FROM agent_trip_state WHERE trip_id=?",
            (self.owner.trip,),
        ).fetchone()
        if row is None:
            return (1, 1)
        return (row[0], row[1]) if row[2] else None

    def confirm(self, line, day, now):
        if not super().confirm(line, day, now):
            return False
        self.mark_dirty()
        return True

    def mark_dirty(self):
        if self._version:
            self._dirty = (
                self._version,
                json.dumps(self.checkpoint(), ensure_ascii=False),
            )

    def forget_design(self, text):
        if not super().forget_design(text):
            return False
        self.mark_dirty()
        self.flush()
        return True

    def flush(self):
        """Called in idle reflection, never in the playback callback."""
        pending = self._dirty
        if not pending:
            return
        version, body = pending
        try:
            with connect_memory_db(self.owner.db, nonblocking=True) as db:
                db.execute("BEGIN IMMEDIATE")
                if version == self._consent(db):
                    db.execute(
                        """INSERT INTO companion_notes(trip_id,day,kind,tag,body)
                           VALUES(?,0,'imagination','projects',?)
                           ON CONFLICT(trip_id,day,kind,tag) DO UPDATE SET body=excluded.body""",
                        (self.owner.trip, body),
                    )
            if self._dirty is pending:
                self._dirty = None
        except sqlite3.Error:
            pass

    def persona(self):
        name = super().persona()
        if name == "witty_roast" and self.owner.rapport.state["humor"] < 0:
            return "calm_veteran"
        return name

    def ready(self, bb, now):
        return (
            self.owner.trip == bb.trip_id
            and bb.cognitive_load == "low"
            and not bb.quiet_remaining_min
            and now >= self.owner.rest_until
            and not self.owner.radio
            and not self.owner.game
        )

    def listen(self, text, bb, now, persona, question=False):
        if not persona or not self.persona() or self.owner.trip != bb.trip_id:
            self.clear()
            return None
        if text in REST:
            self.owner.quiet_until = max(self.owner.quiet_until, now + 900)
            self.owner.returns.clear()
        elif not self.ready(bb, now):
            self.clear()
            return None
        return self.respond(text, bb.trip_day, now, observed=True, question=question)

    def context(self, text, bb):
        now = time.monotonic()
        if not self.ready(bb, now):
            return ""
        scene = self.prompt(text, bb.trip_day, now)
        return scene + "不提驾驶。" if scene else ""

    def candidate(self, bb, now):
        if (
            not self.ready(bb, now)
            or bb.is_night_driving
            or bb.driver_mood_hint in ("tired", "mild_ams")
            or bb.gps_unavailable
            or bb.speed_kmh <= 15
            or bb.persona_stance == "focused_buddy"
        ):
            return None
        return self.suggest(bb.trip_day, now)
