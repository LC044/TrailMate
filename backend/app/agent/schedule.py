"""Host-owned triggers. A wish can prompt a review but cannot grant file access."""

import json
import re

from .ledger import digest, encode, uid

PHOTO = re.compile(
    r"(?:今晚|今天晚上|晚上).{0,10}(?:帮我|替我|给我)(?:挑选|选|挑|整理).{0,8}(?:照片|相片|底片)"
)
BLOCK = re.compile("如果|假如|不要|不用|别|吗|提醒|能不能|不想|[？?]")


def scheduled_photos(text):
    return PHOTO.search(text) and not BLOCK.search(text)


def reserve(store, trip, text, key, turn, day):
    text = PHOTO.search(text).group()
    with store.db() as db:
        state = store.state(db, trip)
        data = {
            "goal": text,
            "source_refs": ["photos"],
            "constraints": {"day": day},
            "allow_cloud": False,
        }
        task = store.enqueue(db, trip, key, "daily_review", data, "user")
        inserted = db.execute(
            "INSERT OR IGNORE INTO agent_schedule VALUES(?,?,1140,?,NULL)",
            (task["task_id"], day, turn),
        )
        if inserted.rowcount:
            db.execute(
                """UPDATE agent_runs SET status='scheduled',reason='EVENING'
                WHERE task_id=? AND revision=1""",
                (task["task_id"],),
            )
            store.event(db, task["task_id"], 1, "scheduled", "EVENING")
            db.execute(
                """INSERT OR IGNORE INTO agent_evidence(evidence_id,trip_id,epoch,source_type,
                source_id,version,observed_at) VALUES(?,?,?,'photo_request',?,1,?)""",
                (uid(), trip, state["epoch"], turn, store.now()),
            )
            evidence = db.execute(
                """SELECT evidence_id FROM agent_evidence WHERE trip_id=? AND epoch=?
                AND source_type='photo_request' AND source_id=? AND revoked_at IS NULL""",
                (trip, state["epoch"], turn),
            ).fetchone()
            if not evidence:
                raise ValueError("REVOKED")
            db.execute(
                "INSERT INTO agent_sources VALUES(?,?)", (task["task_id"], evidence[0])
            )
            db.execute(
                """INSERT OR IGNORE INTO agent_commitments
                (id,trip_id,epoch,origin_id,kind,state,condition,task_id)
                VALUES(?,?,?,?,'promise','watching',?,?)""",
                (uid(), trip, state["epoch"], evidence[0], text, task["task_id"]),
            )
            db.execute(
                """INSERT OR IGNORE INTO agent_observations
                VALUES(?,?,'promise',?,'observed',?)""",
                (uid(), evidence[0], text, store.now()),
            )
        return task["task_id"]


def advance(store, trip, day, clock, parked):
    hour, minute = map(int, clock.split(":"))
    with store.db() as db:
        due = db.execute(
            """SELECT task_id,due_day,due_minute FROM agent_schedule
            JOIN agent_tasks t USING(task_id) JOIN agent_trip_state s USING(trip_id,epoch)
            JOIN agent_runs r USING(task_id)
            WHERE t.trip_id=? AND t.current_revision=r.revision AND r.status='scheduled'""",
            (trip,),
        ).fetchall()
        for item in due:
            row = store.current(db, trip, item["task_id"])
            if day != item["due_day"] or row["deadline"] <= store.now():
                store.transition(db, row, "stale", "EXPIRED")
            elif parked and hour * 60 + minute >= item["due_minute"]:
                db.execute(
                    """UPDATE agent_runs SET route_revision=(SELECT route_revision FROM agent_trip_state WHERE trip_id=?),
                    consent_revision=(SELECT consent_revision FROM agent_trip_state WHERE trip_id=?),
                    evidence_revision=(SELECT evidence_revision FROM agent_trip_state WHERE trip_id=?)
                    WHERE thread_id=?""",
                    (trip, trip, trip, row["thread_id"]),
                )
                store.transition(db, row, "queued")


def assess(store, trip, day, parked, cruise, delay, warning):
    """Review material changes once. Neither coordinates nor free-form model text are triggers."""
    now = store.now()
    with store.db() as db:
        state = store.state(db, trip)
        epoch = state["epoch"]
        old = db.execute(
            "SELECT * FROM agent_change_state WHERE trip_id=? AND epoch=?",
            (trip, epoch),
        ).fetchone()
        stopped = (old["stopped_since"] if old else None) if parked else None
        if parked and stopped is None:
            stopped = now
        wishes = (
            [
                tuple(r)
                for r in db.execute(
                    """SELECT origin_id,condition FROM agent_commitments WHERE trip_id=?
            AND epoch=? AND kind='wish' AND state='confirmed' ORDER BY id DESC LIMIT 12""",
                    (trip, epoch),
                )
            ]
            if state["review_enabled"]
            else []
        )
        signal = {
            "day": day,
            "route": state["route_revision"],
            "delay": delay >= 30,
            "warning": bool(warning),
            "long_stop": bool(parked and now - stopped >= 3600000),
            "wishes": digest(wishes),
        }
        before = json.loads(old["baseline"]) if old else signal
        reasons = []
        if not cruise and before["day"] == day:
            for key, label in [
                ("route", "路线已变更"),
                ("delay", "地图预计抵达延后至少半小时"),
                ("warning", "前方天气提示发生变化"),
                ("long_stop", "停车已满一小时"),
                ("wishes", "新增明确确认的心愿"),
            ]:
                if (
                    signal[key] != before[key]
                    and signal[key]
                    and (key != "wishes" or wishes)
                ):
                    reasons.append(label)
        last = old["last_assessment"] if old else None
        signature = old["last_signature"] if old else None
        if reasons and last and now - last < 1200000:
            # Preserve changes until the coalescing window expires.
            signal = before
        elif reasons:
            signature = digest([signal, reasons])
            goal = (
                "、".join(reasons)
                + "。请复核剩余路段，列出需要驾驶员确认的事项，不改道。"
            )
            task = store.enqueue(
                db,
                trip,
                f"recheck:{now // 1200000}:{signature}",
                "route_plan",
                {"goal": goal, "allow_cloud": False},
                "reassessment",
            )
            db.executemany(
                "INSERT OR IGNORE INTO agent_sources VALUES(?,?)",
                [(task["task_id"], source) for source, _ in wishes],
            )
            last = now
        db.execute(
            "INSERT OR REPLACE INTO agent_change_state VALUES(?,?,?,?,?,?)",
            (trip, epoch, encode(signal), stopped, last, signature),
        )
