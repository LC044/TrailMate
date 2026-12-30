"""Trip-local evidence and revocable suggestions, independent of legacy consolidation."""

import re
from datetime import datetime

from ..memory.boundaries import allowed, blocked_words
from ..brain.conversation_return import RISK, SKIP, SUBJECTS
from .ledger import Conflict, Missing, uid

GOALS = {
    "memory_review": "从本批用户发言提取外号、经历、偏好、愿望和未完成的事。",
    "commitment_review": "核对用户提到的委托、愿望和提醒，不执行操作。",
    "topic_plan": "从用户明确提过的词中选零至三个可以自然接续的话题。",
}
SUPPRESS = re.compile(
    r"(?:别再提|别提|不要再提|别聊|不喜欢|忘掉|忘记|删掉|不想聊|不想看)(?:了|关于)?([^，。！？；、]{1,20})"
)
PRIVATE = re.compile(r"密码|密钥|手机号|身份证|住址|病历|用药|血压|[0-9]{6}")
CATEGORIES = {
    "nickname",
    "experience",
    "preference",
    "hypothesis",
    "wish",
    "promise",
    "reminder",
    "unfinished",
    "topic",
}


class Reviews:
    def __init__(self, store):
        self.store = store

    def scan(self, trip, kinds):
        available = GOALS.keys() & kinds
        if not available:
            return
        now = self.store.now()
        with self.store.db() as db:
            state = self.store.state(db, trip)
            if not state["review_enabled"]:
                return
            epoch = state["epoch"]
            blocked = blocked_words(db, trip)
            db.execute(
                """UPDATE agent_commitments SET state='completed',completed_by='trigger:'||trigger_id
                WHERE trip_id=? AND epoch=? AND state='watching' AND trigger_id IN
                (SELECT id FROM event_triggers WHERE trip_id=? AND fired_at IS NOT NULL)""",
                (trip, epoch, trip),
            )
            for kind in sorted(available):
                cursor = db.execute(
                    "SELECT last_id,updated_at FROM agent_cursors WHERE trip_id=? AND epoch=? AND kind=?",
                    (trip, epoch, kind),
                ).fetchone()
                if kind == "topic_plan" and cursor and now - cursor[1] < 1200000:
                    continue
                batch = db.execute(
                    """SELECT id,turn_uid,spoken_text,created_at FROM dialogue_turns
                    WHERE trip_id=? AND role='user' AND id>? AND spoken_text<>'' ORDER BY id LIMIT 3""",
                    (trip, max(cursor[0] if cursor else 0, state["review_floor"])),
                ).fetchall()
                if not batch:
                    continue
                refs = []
                for turn in batch:
                    text = turn["spoken_text"]
                    if not allowed(text, blocked) or PRIVATE.search(text) or SUPPRESS.search(text) or len(text) < 4:
                        continue
                    if kind == "commitment_review" and not re.search(
                        "想|希望|帮我|答应|提醒|到时候|下次|再聊", text
                    ):
                        continue
                    if kind == "topic_plan" and (
                        SKIP.search(text)
                        or RISK.search(text)
                        or not any(re.search(x[0], text) for x in SUBJECTS.values())
                    ):
                        continue
                    observed = int(
                        datetime.fromisoformat(turn["created_at"]).timestamp() * 1000
                    )
                    db.execute(
                        """INSERT OR IGNORE INTO agent_evidence(evidence_id,trip_id,epoch,source_type,
                                source_id,version,observed_at) VALUES(?,?,?,'dialogue',?,1,?)""",
                        (uid(), trip, epoch, turn["turn_uid"], observed),
                    )
                    ref = db.execute(
                        """SELECT evidence_id FROM agent_evidence WHERE trip_id=? AND epoch=?
                        AND source_id=? AND source_type='dialogue' AND revoked_at IS NULL""",
                        (trip, epoch, turn["turn_uid"]),
                    ).fetchone()
                    if (
                        ref
                        and not db.execute(
                            """SELECT 1 FROM agent_observations WHERE evidence_id=?
                            AND state='muted'""",
                            (ref[0],),
                        ).fetchone()
                    ):
                        refs.append(ref[0])
                if refs:
                    task = self.store.enqueue(
                        db,
                        trip,
                        f"{kind}:{batch[-1]['id']}",
                        kind,
                        {
                            "goal": GOALS[kind],
                            "source_refs": refs,
                            "allow_cloud": False,
                        },
                        "review",
                    )
                    db.executemany(
                        "INSERT OR IGNORE INTO agent_sources VALUES(?,?)",
                        [(task["task_id"], ref) for ref in refs],
                    )
                db.execute(
                    "INSERT OR REPLACE INTO agent_cursors VALUES(?,?,?,?,?)",
                    (
                        trip,
                        epoch,
                        kind,
                        batch[-1]["id"],
                        now if refs else cursor[1] if cursor else 0,
                    ),
                )

    def snapshot(self, job):
        with self.store.db(False) as db:
            rows = db.execute(
                """SELECT d.spoken_text,d.trip_day,d.created_at,e.evidence_id FROM agent_sources a
                JOIN agent_evidence e USING(evidence_id)
                JOIN dialogue_turns d ON d.turn_uid=e.source_id AND d.trip_id=e.trip_id
                WHERE a.task_id=? AND e.trip_id=? AND e.epoch=? AND e.revoked_at IS NULL AND d.role='user'
                ORDER BY d.id""",
                (job["task_id"], job["trip_id"], job["epoch"]),
            ).fetchall()
        return {
            f"turn-{i}": {
                "text": r["spoken_text"][:400],
                "day": r["trip_day"],
                "time": r["created_at"],
                "source": r["evidence_id"],
            }
            for i, r in enumerate(rows)
        }

    def project(self, request, section):
        def apply(db, row, payload, result):
            trip, epoch, now = row["trip_id"], row["epoch"], self.store.now()
            items = payload.get("observations", [])[:16]
            # Keep explicit wishes distinct from a preference elsewhere in the batch.
            if row["kind"] in {"memory_review", "commitment_review"}:
                for ref in payload["refs"]:
                    source = request["evidence"].get(ref)
                    if not source or re.search(
                        r"不想|没有|没想|要是|假如|如果|[?？]|别人", source["text"]
                    ):
                        continue
                    for phrase in re.split(r"[，,。；！]", source["text"]):
                        phrase = phrase.strip()
                        nickname = re.fullmatch(
                            r"(?:我家|我的|咱们的|这辆)?车(?:子)?(?:就|以后)?叫([一-龥A-Za-z0-9]{1,12})",
                            phrase,
                        )
                        if (
                            nickname
                            and not nickname[1].startswith(
                                ("什么", "啥", "不上", "不动")
                            )
                            and not any(
                                i["ref"] == ref
                                and i["category"] == "nickname"
                                and i["quote"] in phrase
                                for i in items
                            )
                        ):
                            items.append(
                                {
                                    "ref": ref,
                                    "category": "nickname",
                                    "quote": nickname[1],
                                }
                            )
                        if re.fullmatch(
                            r"(?:我|我们)?(?:很|好|还)?(?:想看|想去|希望去|希望能看).{1,36}",
                            phrase,
                        ) and not any(
                            x["ref"] == ref
                            and x["category"] == "wish"
                            and x["quote"] in phrase
                            for x in items
                        ):
                            items.append(
                                {"ref": ref, "category": "wish", "quote": phrase}
                            )
            for item in items:
                ref, category, quote = (
                    item["ref"],
                    item["category"],
                    item["quote"].strip(),
                )
                if ref not in payload["refs"] or category not in CATEGORIES:
                    continue
                source = request["evidence"].get(ref)
                if (
                    not source
                    or not quote
                    or quote not in source["text"]
                    or len(quote) > 140
                ):
                    continue
                evidence = source["source"]
                if (
                    category == "promise"
                    and re.search("选|挑|整理", quote)
                    and db.execute(
                        """
                    SELECT 1 FROM agent_schedule s JOIN agent_evidence e ON s.source_turn=e.source_id
                    WHERE e.evidence_id=?""",
                        (evidence,),
                    ).fetchone()
                ):
                    continue
                if not db.execute(
                    """SELECT 1 FROM agent_sources a JOIN agent_evidence e USING(evidence_id)
                        WHERE a.task_id=? AND evidence_id=? AND e.revoked_at IS NULL""",
                    (row["task_id"], evidence),
                ).fetchone():
                    raise Conflict("REVOKED")
                if db.execute(
                    """SELECT 1 FROM agent_observations WHERE evidence_id=? AND
                    (state='muted' OR (state='confirmed' AND category=?))""",
                    (evidence, category),
                ).fetchone():
                    continue
                if category == "topic" and row["kind"] == "topic_plan":
                    for subject, (pattern, _, _) in SUBJECTS.items():
                        if (
                            not re.fullmatch(pattern, quote)
                            or SKIP.search(source["text"])
                            or RISK.search(source["text"])
                        ):
                            continue
                        db.execute(
                            """INSERT OR IGNORE INTO agent_topics
                            VALUES(?,?,?,?,?,?,?,?,NULL)""",
                            (
                                uid(),
                                evidence,
                                trip,
                                source["day"],
                                quote,
                                subject,
                                section,
                                now + 1200000,
                            ),
                        )
                    continue
                state = (
                    "candidate"
                    if category in {"preference", "hypothesis"}
                    else "observed"
                )
                db.execute(
                    "INSERT OR IGNORE INTO agent_observations VALUES(?,?,?,?,?,?)",
                    (uid(), evidence, category, quote, state, now),
                )
                if category in {"wish", "promise", "reminder", "unfinished"}:
                    match = (
                        db.execute(
                            """SELECT id,status FROM event_triggers WHERE trip_id=? AND
                        length(remind_message)>=2 AND instr(?,remind_message)>0 ORDER BY id DESC LIMIT 1""",
                            (trip, quote),
                        ).fetchone()
                        if category == "reminder"
                        else None
                    )
                    db.execute(
                        """INSERT OR IGNORE INTO agent_commitments
                        (id,trip_id,epoch,origin_id,kind,state,condition,trigger_id,task_id)
                        VALUES(?,?,?,?,?,'watching',?,?,?)""",
                        (
                            uid(),
                            trip,
                            epoch,
                            evidence,
                            category,
                            quote,
                            match["id"] if match else None,
                            row["task_id"],
                        ),
                    )

        return apply

    def list(self, trip):
        with self.store.db(False) as db:
            rows = db.execute(
                """SELECT o.id,o.category,o.quote,o.state,e.observed_at,d.trip_day,
                CASE WHEN e.source_type='photo_request' THEN o.quote ELSE d.spoken_text END AS spoken_text,
                c.state AS commitment,c.due_at,c.trigger_id,c.completed_by
                FROM agent_observations o JOIN agent_evidence e USING(evidence_id)
                JOIN agent_trip_state s USING(trip_id,epoch)
                JOIN dialogue_turns d ON d.turn_uid=e.source_id AND d.trip_id=e.trip_id
                LEFT JOIN agent_commitments c ON c.origin_id=e.evidence_id AND c.kind=o.category
                WHERE e.trip_id=? AND e.revoked_at IS NULL ORDER BY e.observed_at DESC LIMIT 100""",
                (trip,),
            )
            return [dict(r) for r in rows]

    def change(self, trip, item, action, correction=""):
        with self.store.db() as db:
            row = db.execute(
                """SELECT o.*,e.epoch,e.source_id FROM agent_observations o
                JOIN agent_evidence e USING(evidence_id) JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE o.id=? AND e.trip_id=? AND e.revoked_at IS NULL""",
                (item, trip),
            ).fetchone()
            if not row:
                raise Missing()
            now = self.store.now()
            evidence = row["evidence_id"]
            if action == "forget":
                db.execute(
                    "UPDATE agent_evidence SET revoked_at=? WHERE evidence_id=?",
                    (now, evidence),
                )
            elif action in {"mute", "confirm", "correct", "complete", "defer"}:
                text = correction.strip() if action == "correct" else row["quote"]
                if not text or len(text) > 140:
                    raise ValueError("INVALID_TEXT")
                if action in {"complete", "defer"}:
                    changed = db.execute(
                        """UPDATE agent_commitments SET state=?,completed_by=?
                        WHERE origin_id=? AND kind=?""",
                        (
                            "completed" if action == "complete" else "deferred",
                            "user" if action == "complete" else None,
                            evidence,
                            row["category"],
                        ),
                    )
                    if not changed.rowcount:
                        raise Conflict("NOT_COMMITMENT")
                else:
                    state = "muted" if action == "mute" else "confirmed"
                    db.execute(
                        "UPDATE agent_observations SET state=?,quote=?,updated_at=? WHERE id=?",
                        (state, text, now, item),
                    )
                    db.execute(
                        "UPDATE agent_commitments SET condition=?,state=? WHERE origin_id=? AND kind=?",
                        (text, state, evidence, row["category"]),
                    )
            else:
                raise Conflict("INVALID_ACTION")
            if action in {"forget", "mute", "correct", "complete", "defer"}:
                db.execute(
                    """DELETE FROM agent_tasks WHERE source='reassessment' AND task_id IN
                    (SELECT task_id FROM agent_sources WHERE evidence_id=?)""",
                    (evidence,),
                )
                db.execute("DELETE FROM agent_topics WHERE evidence_id=?", (evidence,))
                db.execute(
                    """DELETE FROM companion_notes WHERE trip_id=? AND kind='conversation_subject'
                           AND instr(?,tag)>0""",
                    (trip, row["quote"]),
                )
            return {"ok": True}

    def withdraw(self, trip, word):
        with self.store.db() as db:
            epoch = self.store.state(db, trip)["epoch"]
            db.execute(
                """INSERT OR IGNORE INTO agent_evidence
                (evidence_id,trip_id,epoch,source_type,source_id,version,observed_at,revoked_at)
                SELECT lower(hex(randomblob(16))),trip_id,?,'dialogue',turn_uid,1,?,?
                FROM dialogue_turns WHERE trip_id=? AND role='user' AND instr(spoken_text,?)>0""",
                (epoch, self.store.now(), self.store.now(), trip, word),
            )
            db.execute(
                """UPDATE agent_evidence SET revoked_at=? WHERE trip_id=? AND revoked_at IS NULL
                AND ((source_type='dialogue' AND source_id IN (SELECT turn_uid FROM dialogue_turns WHERE trip_id=?
                AND role='user' AND instr(spoken_text,?)>0)) OR (source_type='photo_request' AND evidence_id IN
                (SELECT evidence_id FROM agent_observations WHERE instr(quote,?)>0)))""",
                (self.store.now(), trip, trip, word, word),
            )
            db.execute(
                """DELETE FROM companion_notes WHERE trip_id=? AND kind='conversation_subject'
                        AND (instr(?,tag)>0 OR instr(tag,?)>0)""",
                (trip, word, word),
            )
