"""Short SQLite transactions. Call from a thread, never the audio loop."""

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from uuid import uuid4

KINDS = {
    "quick_lookup",
    "route_plan",
    "guide_analysis",
    "daily_review",
    "topic_plan",
    "memory_review",
    "commitment_review",
    "artifact_job",
}
ACTIVE = {
    "scheduled",
    "queued",
    "running",
    "waiting_network",
    "waiting_input",
    "paused",
    "waiting_approval",
}
CURRENT = """
 SELECT t.trip_id,t.epoch,t.kind,t.source,t.created_at AS accepted_at,r.*,
        a.payload,a.evidence_refs,a.valid_until,p.proposal_id,p.digest,p.expires_at,
        EXISTS(SELECT 1 FROM agent_events h WHERE h.task_id=t.task_id AND h.revision=r.revision
               AND h.event_key='result_heard') AS result_heard,
        (SELECT max(ev.seq) FROM agent_events ev WHERE ev.task_id=t.task_id AND ev.revision=r.revision) AS event_seq
 FROM agent_tasks t JOIN agent_trip_state s ON s.trip_id=t.trip_id AND s.epoch=t.epoch
 JOIN agent_runs r ON r.task_id=t.task_id AND r.revision=t.current_revision
 LEFT JOIN agent_results a ON a.task_id=r.task_id AND a.revision=r.revision
 LEFT JOIN agent_proposals p ON p.result_id=a.result_id
 WHERE t.trip_id=?
"""


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


def encode(value):
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def uid():
    return uuid4().hex


def public(row):
    data = dict(row)
    for field in ("lease_token", "lease_until", "thread_id", "next_at"):
        data.pop(field)
    for key in ("input", "payload", "evidence_refs", "metrics"):
        if data[key] is not None:
            data[key] = json.loads(data[key])
    data["input"].pop("guides", None)
    state = data["status"]
    if data["kind"] == "quick_lookup" and state == "cancelled":
        data["payload"] = None
    data["result_heard"] = bool(data["result_heard"])
    data["state"] = state
    data["step"] = {
        "queued": "accepted",
        "running": "analyzing",
        "waiting_approval": "review",
        "succeeded": "completed",
    }.get(state, state)
    data["summary"] = (data.get("payload") or {}).get("summary") or data["input"].get(
        "goal", ""
    )
    actions = []
    if state in {"queued", "running", "waiting_network"}:
        actions.append("pause")
    if state in {"paused", "waiting_network"}:
        actions.append("resume")
    if state in {"partial", "failed", "stale", "cancelled", "waiting_input"}:
        actions.append("retry")
    if state not in {"applying", "reconciling", "cancelled"}:
        actions.append("amend")
    if state in ACTIVE:
        actions.append("cancel")
    if state == "waiting_approval":
        actions.extend(["prepare", "reject"])
    data["actions"] = actions
    return data


class Ledger:
    def __init__(self, path, clock=time.time, lease_sec=30):
        self.path, self.clock = path, clock
        self.lease = lease_sec * 1000

    def now(self):
        return int(self.clock() * 1000)

    @contextmanager
    def db(self, write=True):
        with closing(sqlite3.connect(self.path, timeout=0.18)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def state(db, trip):
        db.execute("INSERT OR IGNORE INTO agent_trip_state(trip_id) VALUES(?)", (trip,))
        return db.execute(
            "SELECT * FROM agent_trip_state WHERE trip_id=?", (trip,)
        ).fetchone()

    @staticmethod
    def current(db, trip, task):
        row = db.execute(CURRENT + " AND t.task_id=?", (trip, task)).fetchone()
        if not row:
            raise Missing()
        return row

    def get(self, trip, task):
        with self.db(False) as db:
            return public(self.current(db, trip, task))

    def diagnostics(self, trip):
        with self.db(False) as db:
            counts = db.execute(
                """SELECT r.status,count(*) FROM agent_runs r JOIN agent_tasks t USING(task_id)
                JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE t.trip_id=? AND t.current_revision=r.revision GROUP BY r.status""",
                (trip,),
            )
            stats = dict(counts)
            pending = dict(
                db.execute(
                    """SELECT r.status,count(*) FROM agent_tasks t JOIN agent_runs r USING(task_id)
                JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE t.trip_id=? AND t.current_revision=r.revision AND t.source='user'
                AND r.status IN ('running','queued','waiting_approval','waiting_input','waiting_network')
                GROUP BY r.status""",
                    (trip,),
                )
            )
            failures = db.execute(
                """SELECT e.summary,count(*) AS n FROM agent_events e
                JOIN agent_tasks t USING(task_id) JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE t.trip_id=? AND e.summary<>'' GROUP BY e.summary ORDER BY n DESC LIMIT 12""",
                (trip,),
            )
            preferences = db.execute(
                "SELECT review_enabled,epoch,consent_revision FROM agent_trip_state WHERE trip_id=?",
                (trip,),
            ).fetchone()
            return {
                "counts": stats,
                "pending": pending,
                "reasons": dict(failures),
                "review_enabled": bool(preferences[0]) if preferences else True,
                "epoch": preferences[1] if preferences else 1,
                "consent_revision": preferences[2] if preferences else 1,
            }

    def privacy(self, trip, action, epoch, revision):
        with self.db() as db:
            state = self.state(db, trip)
            if state["epoch"] != epoch or state["consent_revision"] != revision:
                raise Conflict("PRIVACY_CHANGED")
            db.execute("DELETE FROM companion_notes WHERE trip_id=? AND (tag='neko_shadow_v1' OR kind IN ('relationship','imagination'))", (trip,))
            if action == "clear":
                self.reset_in(db, trip)
            elif action == "disable":
                db.execute(
                    """DELETE FROM agent_tasks WHERE trip_id=? AND source='review'""",
                    (trip,),
                )
                db.execute("DELETE FROM agent_topics WHERE trip_id=?", (trip,))
            elif action != "enable":
                raise ValueError("UNKNOWN_ACTION")
            db.execute(
                """UPDATE agent_trip_state SET review_enabled=?,consent_revision=consent_revision+1,
                       review_floor=(SELECT coalesce(max(id),0) FROM dialogue_turns WHERE trip_id=?)
                       WHERE trip_id=?""",
                (
                    action == "enable"
                    if action != "clear"
                    else bool(state["review_enabled"]),
                    trip,
                    trip,
                ),
            )
        return self.diagnostics(trip)

    def hud(self, trip):
        with self.db(False) as db:
            row = db.execute(
                """SELECT t.kind,r.status,a.payload,a.valid_until FROM agent_tasks t
              JOIN agent_trip_state s USING(trip_id,epoch)
              JOIN agent_runs r ON r.task_id=t.task_id AND r.revision=t.current_revision
              LEFT JOIN agent_results a ON a.task_id=t.task_id AND a.revision=t.current_revision
              WHERE t.trip_id=? AND t.source='user'
                AND r.route_revision=s.route_revision AND r.evidence_revision=s.evidence_revision
                AND r.consent_revision=s.consent_revision AND r.deadline>?
                AND (r.status IN ('queued','running') OR r.updated_at>?)
                AND (a.valid_until IS NULL OR a.valid_until>?)
              ORDER BY r.updated_at DESC,t.rowid DESC LIMIT 1""",
                (trip, self.now(), self.now() - 12000, self.now()),
            ).fetchone()
            if not row:
                return None
            detail = ""
            if (
                row["kind"] == "quick_lookup"
                and row["payload"]
                and row["status"] in ("partial", "succeeded")
            ):
                detail = json.loads(row["payload"])["summary"]
            elif row["status"] in (
                "waiting_approval",
                "partial",
                "succeeded",
                "waiting_input",
            ):
                detail = "停车后可在手账里查看"
            return {"kind": row["kind"], "status": row["status"], "detail": detail}

    def pending_notice(self, trip):
        now = self.now()
        with self.db(False) as db:
            row = db.execute(
                """SELECT t.kind,r.task_id,r.revision,r.status,CASE WHEN t.kind='quick_lookup' THEN a.payload END AS payload
                FROM agent_tasks t JOIN agent_trip_state s USING(trip_id,epoch)
                JOIN agent_runs r ON r.task_id=t.task_id AND r.revision=t.current_revision
                JOIN agent_results a ON a.task_id=r.task_id AND a.revision=r.revision
                WHERE t.trip_id=? AND t.source='user' AND a.valid_until>?
                AND r.updated_at BETWEEN ? AND ?
                AND r.route_revision=s.route_revision AND r.evidence_revision=s.evidence_revision
                AND r.consent_revision=s.consent_revision
                AND ((t.kind='route_plan' AND r.status='waiting_approval' AND EXISTS
                     (SELECT 1 FROM agent_proposals p WHERE p.result_id=a.result_id
                      AND p.status='pending' AND p.expires_at>?))
                  OR (t.kind IN ('quick_lookup','guide_analysis','artifact_job','daily_review','route_plan')
                      AND r.status IN ('partial','succeeded')))
                AND NOT EXISTS (SELECT 1 FROM agent_events e WHERE e.task_id=r.task_id
                    AND e.revision=r.revision AND e.event_key='result_heard')
                ORDER BY r.updated_at DESC LIMIT 1""",
                (trip, now, now - 1200000, now, now),
            ).fetchone()
            return dict(row) if row else None

    def notice_heard(self, trip, task, rev):
        with self.db() as db:
            db.execute(
                """INSERT OR IGNORE INTO agent_events(task_id,revision,event_key,type,summary,at_ms)
                SELECT task_id,current_revision,'result_heard','result_heard','',?
                FROM agent_tasks JOIN agent_trip_state USING(trip_id,epoch)
                WHERE trip_id=? AND task_id=? AND current_revision=?""",
                (self.now(), trip, task, rev),
            )

    def events(self, trip, after):
        with self.db(False) as db:
            return [
                dict(r)
                for r in db.execute(
                    """
                SELECT e.seq AS event_seq,t.kind,t.source,t.trip_id,t.epoch,e.task_id,e.revision,e.type AS state
                FROM agent_events e JOIN agent_tasks t USING(task_id)
                JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE t.trip_id=? AND e.seq>? ORDER BY e.seq LIMIT 100
            """,
                    (trip, after),
                )
            ]

    def listing(self, trip, before=None, limit=30, status=None, source=None):
        with self.db(False) as db:
            seq = db.execute(
                """SELECT max(e.seq) FROM agent_events e JOIN agent_tasks t USING(task_id)
                JOIN agent_trip_state s USING(trip_id,epoch) WHERE t.trip_id=?""",
                (trip,),
            ).fetchone()[0]
            rows = db.execute(
                CURRENT
                + """ AND (? IS NULL OR r.status=?)
                AND (? IS NULL OR t.source=?) AND (? IS NULL OR t.rowid<?) ORDER BY t.rowid DESC LIMIT ?""",
                (trip, status, status, source, source, before, before, limit + 1),
            ).fetchall()
            cursor = None
            if len(rows) > limit:
                cursor = db.execute(
                    "SELECT rowid FROM agent_tasks WHERE task_id=?",
                    (rows[limit - 1]["task_id"],),
                ).fetchone()[0]
            return {
                "seq": seq or 0,
                "tasks": list(map(public, rows[:limit])),
                "next_cursor": cursor,
            }

    def event(self, db, task, rev, status, reason=""):
        db.execute(
            "INSERT INTO agent_events(task_id,revision,event_key,type,summary,at_ms) VALUES(?,?,?,?,?,?)",
            (task, rev, uid(), status, reason, self.now()),
        )

    def transition(self, db, row, status, reason="", delay=0):
        task, rev = row["task_id"], row["revision"]
        db.execute(
            """UPDATE agent_runs SET status=?,reason=?,updated_at=?,next_at=?,
            lease_token=NULL,lease_until=NULL WHERE task_id=? AND revision=?""",
            (status, reason, self.now(), self.now() + delay, task, rev),
        )
        if row["status"] == "waiting_approval":
            db.execute(
                "UPDATE agent_proposals SET status=? WHERE proposal_id=? AND status='pending'",
                (status, row["proposal_id"]),
            )
        self.event(db, task, rev, status, reason)

    def new_run(self, db, state, task, rev, data):
        # Preserve room for direct requests when automatic reviews accumulate.
        count = db.execute(
            """SELECT count(*) FROM agent_tasks t JOIN agent_runs r USING(task_id)
                 WHERE t.trip_id=? AND t.epoch=? AND t.current_revision=r.revision AND t.task_id<>?
                 AND r.status IN ('queued','running','waiting_network','scheduled','paused','waiting_input','waiting_approval')""",
            (state["trip_id"], state["epoch"], task),
        ).fetchone()[0]
        kind, source = db.execute(
            "SELECT kind,source FROM agent_tasks WHERE task_id=?", (task,)
        ).fetchone()
        if count >= 64 or (count >= 16 and source != "user"):
            raise Conflict("QUEUE_FULL")
        constraints = data.get("constraints")
        if isinstance(constraints, dict) and "itinerary_version" in constraints:
            from .planning import itinerary, signature

            if constraints["itinerary_version"] != signature(
                *itinerary(db, state["trip_id"])
            ):
                raise Conflict("ITINERARY_CHANGED")
        now = self.now()
        db.execute(
            """INSERT INTO agent_runs(task_id,revision,status,input,route_revision,
            consent_revision,evidence_revision,thread_id,created_at,deadline,updated_at)
            VALUES(?,?,'queued',?,?,?,?,?,?,?,?)""",
            (
                task,
                rev,
                encode(data),
                state["route_revision"],
                state["consent_revision"],
                state["evidence_revision"],
                uid(),
                now,
                now + (120000 if kind == "quick_lookup" else 86400000),
                now,
            ),
        )
        self.event(db, task, rev, "queued")

    def submit(self, trip, key, kind, data, source="user"):
        if not key or kind not in KINDS or not data.get("goal", "").strip():
            raise ValueError("invalid task")
        with self.db() as db:
            return self.enqueue(db, trip, key, kind, data, source)

    def enqueue(self, db, trip, key, kind, data, source):
        state = self.state(db, trip)
        orig = db.execute(
            """SELECT t.task_id,kind,input,source FROM agent_tasks t
            JOIN agent_runs r USING(task_id) WHERE trip_id=? AND epoch=? AND request_key=?
            AND revision=1""",
            (trip, state["epoch"], key),
        ).fetchone()
        if orig:
            if (kind, encode(data), source) != (
                orig["kind"],
                orig["input"],
                orig["source"],
            ):
                raise Conflict("KEY_REUSED")
            task = orig["task_id"]
        else:
            task = uid()
            priority = (
                0 if source == "user" else 1 if kind == "commitment_review" else 2
            )
            db.execute(
                "INSERT INTO agent_tasks VALUES(?,?,?,1,?,?,?,?,?)",
                (task, trip, state["epoch"], source, key, kind, self.now(), priority),
            )
            self.new_run(db, state, task, 1, data)
        return public(self.current(db, trip, task))

    def action(
        self,
        trip,
        task,
        action,
        expected_revision,
        request_id,
        constraints=None,
        retain_cloud=False,
    ):
        signature = digest(
            [action, expected_revision, constraints]
            + (["retain_cloud"] if retain_cloud else [])
        )
        with self.db() as db:
            row = self.current(db, trip, task)
            prior = db.execute(
                "SELECT * FROM agent_actions WHERE task_id=? AND request_id=?",
                (task, request_id),
            ).fetchone()
            if prior:
                if signature != prior["digest"]:
                    raise Conflict("KEY_REUSED")
                return json.loads(prior["response"])
            rev, status = row["revision"], row["status"]
            if rev != expected_revision:
                raise Conflict("OLD_REVISION")
            if action == "cancel" and (
                status in ACTIVE
                or (
                    row["kind"] == "quick_lookup"
                    and status in ("partial", "succeeded")
                    and row["valid_until"] > self.now()
                )
            ):
                self.transition(db, row, "cancelled")
                db.execute(
                    "UPDATE agent_commitments SET state='cancelled' WHERE task_id=? AND state='watching'",
                    (task,),
                )
            elif action == "pause" and status in {
                "queued",
                "running",
                "waiting_network",
            }:
                self.transition(db, row, "paused")
            elif (
                action == "resume"
                and status == "paused"
                and row["reason"] == "PRIVATE_DATA"
            ):
                # Never resume an external attempt with sensitive inputs. Keep
                # revision one intact for idempotent submission replay.
                data = json.loads(row["input"])
                data.update(allow_cloud=False, allow_maps=False)
                self.transition(db, row, "stale", "LOCAL_ONLY")
                self.new_run(db, self.state(db, trip), task, rev + 1, data)
                db.execute(
                    "UPDATE agent_tasks SET current_revision=? WHERE task_id=?",
                    (rev + 1, task),
                )
            elif action == "resume" and status in {"paused", "waiting_network"}:
                self.transition(db, row, "queued")
            elif (
                action == "amend"
                and constraints
                and status not in {"applying", "reconciling", "cancelled"}
                or action == "retry"
                and status
                in {"failed", "partial", "stale", "cancelled", "waiting_input"}
            ):
                data = json.loads(row["input"])
                if action == "amend":
                    # A spoken amendment never inherits consent to transmit its text.
                    data["allow_cloud"] = bool(
                        retain_cloud and data.get("allow_cloud") is True
                    )
                    if row["kind"] == "quick_lookup":
                        data["allow_maps"] = False
                    previous = data.get("constraints")
                    if isinstance(previous, dict) and isinstance(constraints, dict):
                        before = previous.get("instruction")
                        after = constraints.get("instruction")
                        if (
                            isinstance(before, str)
                            and isinstance(after, str)
                            and before
                            and after
                        ):
                            constraints = {
                                **constraints,
                                "instruction": before + "\n" + after,
                            }
                        if len(encode({**previous, **constraints})) > 12000:
                            raise Conflict("INPUT_LIMIT")
                    data["constraints"] = (
                        {**previous, **constraints}
                        if isinstance(previous, dict) and isinstance(constraints, dict)
                        else constraints
                    )
                if status in ACTIVE:
                    self.transition(db, row, "stale", "SUPERSEDED")
                self.new_run(db, self.state(db, trip), task, rev + 1, data)
                if status == "scheduled":
                    db.execute(
                        "UPDATE agent_runs SET status='scheduled',reason='EVENING' WHERE task_id=? AND revision=?",
                        (task, rev + 1),
                    )
                    self.event(db, task, rev + 1, "scheduled", "EVENING")
                db.execute(
                    "UPDATE agent_tasks SET current_revision=? WHERE task_id=?",
                    (rev + 1, task),
                )
            else:
                raise Conflict("INVALID_ACTION")
            result = public(self.current(db, trip, task))
            db.execute(
                "INSERT INTO agent_actions VALUES(?,?,?,?)",
                (task, request_id, signature, encode(result)),
            )
            return result

    def claim(self, trip, kinds=KINDS, *, cloud_only=False):
        now = self.now()
        with self.db() as db:
            rows = db.execute(
                CURRENT
                + """ AND (r.status='queued' OR
                (r.status='waiting_network' AND r.next_at<=?) OR
                (r.status='running' AND r.lease_until<=?) OR
                (r.status='waiting_approval' AND p.expires_at<=?) OR
                (r.status IN ('paused','waiting_input') AND r.deadline<=?))
                ORDER BY t.priority,t.rowid""",
                (trip, now, now, now, now),
            ).fetchall()
            chosen = None
            for row in rows:
                if min(row["expires_at"] or row["deadline"], row["deadline"]) <= now:
                    self.transition(db, row, "stale", "EXPIRED")
                elif row["status"] == "running" and row["attempt"] >= 4:
                    self.transition(db, row, "failed", "WORKER_LOST")
                elif chosen is None and row["kind"] in kinds:
                    if cloud_only and (
                        row["source"] != "user"
                        or json.loads(row["input"]).get("allow_cloud") is not True
                    ):
                        continue
                    chosen = row
            if chosen is None:
                return None
            task, rev = chosen["task_id"], chosen["revision"]
            db.execute(
                """UPDATE agent_runs SET status='running',attempt=attempt+1,reason='',
                lease_token=?,lease_until=?,updated_at=? WHERE task_id=? AND revision=?""",
                (secrets.token_urlsafe(), now + self.lease, now, task, rev),
            )
            self.event(db, task, rev, "running")
            return dict(self.current(db, trip, task))

    def leased(self, db, job):
        row = self.current(db, job["trip_id"], job["task_id"])
        if (
            row["status"] != "running"
            or row["revision"] != job["revision"]
            or row["lease_token"] != job["lease_token"]
            or row["lease_until"] <= self.now()
            or row["deadline"] <= self.now()
        ):
            raise Conflict("LEASE_LOST")
        state = self.state(db, job["trip_id"])
        if any(
            row[k] != state[k]
            for k in ("route_revision", "consent_revision", "evidence_revision")
        ):
            raise Conflict("STALE_INPUT")
        return row

    def heartbeat(self, job, *, monitoring_report=False):
        with self.db() as db:
            if monitoring_report:
                # A report can publish on a different executor thread between
                # task.done() and this transaction. Never renew a finished lease.
                current = self.current(db, job["trip_id"], job["task_id"])
                if (
                    current["thread_id"] == job["thread_id"]
                    and current["attempt"] == job["attempt"]
                    and current["kind"] in {"daily_review", "artifact_job"}
                    and current["status"] in {"succeeded", "partial"}
                ):
                    return
            row = self.leased(db, job)
            db.execute(
                "UPDATE agent_runs SET lease_until=? WHERE thread_id=?",
                (self.now() + self.lease, row["thread_id"]),
            )

    def finish(
        self,
        job,
        status,
        reason="",
        payload=None,
        refs=(),
        metrics=None,
        valid_until=None,
        project=None,
    ):
        if status not in {
            "failed",
            "partial",
            "succeeded",
            "waiting_approval",
            "waiting_input",
            "waiting_network",
            "paused",
            "queued",
            "stale",
        }:
            raise ValueError(status)
        with self.db() as db:
            row = self.leased(db, job)
            if status in {"succeeded", "partial", "waiting_approval"}:
                if not payload:
                    raise ValueError("missing result")
                result, fingerprint = uid(), digest(payload)
                expires = min(valid_until or row["deadline"], row["deadline"])
                if expires <= self.now():
                    raise Conflict("EXPIRED")
                db.execute(
                    "INSERT INTO agent_results VALUES(?,?,?,?,?,?,?,?)",
                    (
                        result,
                        row["task_id"],
                        row["revision"],
                        row["kind"],
                        encode(payload),
                        encode(refs),
                        expires,
                        fingerprint,
                    ),
                )
                if project:
                    project(db, row, payload, result)
                if status == "waiting_approval":
                    db.execute(
                        "INSERT INTO agent_proposals VALUES(?,?,?,?,'pending',?,NULL,NULL)",
                        (
                            uid(),
                            result,
                            row["route_revision"],
                            fingerprint,
                            min(expires, self.now() + 1800000),
                        ),
                    )
            db.execute(
                "UPDATE agent_runs SET metrics=? WHERE thread_id=?",
                (encode(metrics or {}), row["thread_id"]),
            )
            self.transition(
                db, row, status, reason, 30000 if status == "waiting_network" else 0
            )

    def reset(self, trip):
        with self.db() as db:
            self.reset_in(db, trip)

    @classmethod
    def reset_in(cls, db, trip):
        cls.state(db, trip)
        db.execute("DELETE FROM companion_notes WHERE trip_id=? AND kind IN ('relationship','imagination')", (trip,))
        db.execute("UPDATE agent_trip_state SET epoch=epoch+1 WHERE trip_id=?", (trip,))
        for table in (
            "agent_tasks",
            "agent_change_state",
            "agent_commitments",
            "agent_evidence",
            "agent_cursors",
        ):
            db.execute(f"DELETE FROM {table} WHERE trip_id=?", (trip,))
