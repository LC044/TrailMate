"""Two-click, version-bound route approval with exactly one business receipt."""

import json
import secrets

from ..roadbook.trip_manager import TripManager
from .ledger import Conflict, Missing, digest, encode, uid
from .planning import anchor, check_order, itinerary, schedule, signature


class Approval:
    def __init__(self, service):
        self.service = service
        self.store = service.store

    def _load(self, db, trip, proposal, body):
        ref = db.execute(
            """SELECT a.task_id FROM agent_proposals p JOIN agent_results a USING(result_id)
            JOIN agent_tasks t USING(task_id) WHERE p.proposal_id=? AND t.trip_id=? AND p.status='pending'""",
            (proposal, trip),
        ).fetchone()
        if not ref:
            raise Conflict("STALE_PROPOSAL")
        row = self.store.current(db, trip, ref[0])
        data = json.loads(row["payload"] or "{}")
        state = self.store.state(db, trip)
        if (
            self.service.host.active_trip_id != trip
            or self.service.settings.slow_agent_mode != "active"
            or row["kind"] != "route_plan"
            or row["status"] != "waiting_approval"
            or row["proposal_id"] != proposal
            or row["revision"] != body.revision
            or row["digest"] != body.digest
            or digest(data) != body.digest
            or row["expires_at"] <= self.store.now()
            or any(
                state[k] != row[k]
                for k in ("route_revision", "consent_revision", "evidence_revision")
            )
        ):
            raise Conflict("STALE_PROPOSAL")
        meta, nodes = itinerary(db, trip)
        order = data.get("order", [])
        if signature(meta, nodes) != data.get("basis") or check_order(nodes, order):
            raise Conflict("PROGRESS_CHANGED")
        plan = data["plans"][-1]
        days, errors = schedule(
            order[anchor(nodes) :],
            plan["legs"],
            data["constraints"],
            meta["current_day"],
        )
        if errors or days != plan["days"] or plan["order"] != order or data["missing"]:
            raise Conflict("INVALID_PLAN")
        return row, data, meta, nodes

    def prepare(self, trip, proposal, body, actor):
        with self.store.db() as db:
            row, data, _, _ = self._load(db, trip, proposal, body)
            nonce = secrets.token_urlsafe(32)
            expires = min(row["expires_at"], self.store.now() + 90000)
            db.execute(
                """DELETE FROM agent_decisions WHERE decision IS NULL AND
                       (expires_at<=? OR (proposal_id=? AND actor_id=?))""",
                (self.store.now(), proposal, actor),
            )
            db.execute(
                """INSERT INTO agent_decisions(decision_id,proposal_id,actor_id,revision,digest,
                       nonce_hash,expires_at) VALUES(?,?,?,?,?,?,?)""",
                (
                    uid(),
                    proposal,
                    actor,
                    body.revision,
                    body.digest,
                    digest(nonce),
                    expires,
                ),
            )
            return {"nonce": nonce, "expires_at": expires, "plans": data["plans"]}

    def decide(self, trip, proposal, body, actor):
        with self.store.db() as db:
            prior = db.execute(
                """SELECT d.*,e.receipt,t.trip_id FROM agent_decisions d
                JOIN agent_proposals p USING(proposal_id) JOIN agent_results a USING(result_id)
                JOIN agent_tasks t USING(task_id) LEFT JOIN agent_effects e USING(proposal_id)
                WHERE d.actor_id=? AND d.request_id=?""",
                (actor, body.request_id),
            ).fetchone()
            if prior:
                if prior["trip_id"] != trip:
                    raise Missing()
                if (
                    prior["proposal_id"],
                    prior["revision"],
                    prior["digest"],
                    prior["decision"],
                ) != (proposal, body.revision, body.digest, body.decision):
                    raise Conflict("KEY_REUSED")
                return (
                    json.loads(prior["receipt"])
                    if prior["receipt"]
                    else {"decision": "reject"}
                )
            row, data, meta, nodes = self._load(db, trip, proposal, body)
            now = self.store.now()
            if body.decision == "reject":
                db.execute(
                    """INSERT INTO agent_decisions(decision_id,proposal_id,actor_id,revision,digest,
                    expires_at,request_id,decision,decided_at) VALUES(?,?,?,?,?,?,?,'reject',?)""",
                    (
                        uid(),
                        proposal,
                        actor,
                        body.revision,
                        body.digest,
                        now,
                        body.request_id,
                        now,
                    ),
                )
                self.store.transition(db, row, "cancelled", "REJECTED")
                return {"decision": "reject"}
            consumed = db.execute(
                """UPDATE agent_decisions SET request_id=?,decision='approve',decided_at=?
                WHERE actor_id=? AND proposal_id=? AND nonce_hash=? AND expires_at>?
                AND decision IS NULL AND revision=? AND digest=?""",
                (
                    body.request_id,
                    now,
                    actor,
                    proposal,
                    digest(body.nonce),
                    now,
                    body.revision,
                    body.digest,
                ),
            )
            if consumed.rowcount != 1:
                raise Conflict("CONFIRMATION_REQUIRED")
            db.execute(
                """UPDATE agent_proposals SET status='approved',approved_by=?,decision_at=?
                        WHERE proposal_id=?""",
                (actor, now, proposal),
            )
            self.store.transition(db, row, "applying")
            ordered = [nodes[k] for k in data["order"]]
            start = anchor(nodes)
            meters = 0
            ordered[-1]["dist_to_lhasa_km"] = 0
            for i, leg in reversed(list(enumerate(data["plans"][-1]["legs"], start))):
                meters += leg["meters"]
                ordered[i]["dist_to_lhasa_km"] = round(meters / 1000, 1)
            summary = " → ".join(n["name"] for n in ordered)
            new = TripManager.commit_route(
                db,
                trip,
                ordered,
                ordered[0]["name"],
                ordered[-1]["name"],
                f"{ordered[0]['name']}自驾至{ordered[-1]['name']}",
                summary,
                None,
                (row["epoch"], row["route_revision"]),
                preserve=start + 1 if meta["route_mode"] == "custom" else 0,
            )
            plan = data["plans"][-1]
            priced_at = min(leg["at"] for leg in plan["legs"])
            indices = {node: i for i, node in enumerate(data["order"], 1)}
            db.executemany(
                """INSERT INTO trip_route_days
                (trip_id,route_revision,trip_day,start_order,end_order,depart_min,finish_min,
                 drive_min,stop_min,reserve_min,priced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        trip,
                        new,
                        d["day"],
                        indices[d["order"][0]],
                        indices[d["order"][-1]],
                        d["depart"],
                        d["finish"],
                        d["drive"],
                        d["stop"],
                        d["reserve"],
                        priced_at,
                    )
                    for d in plan["days"]
                ],
            )
            event = db.execute(
                """INSERT INTO timeline_events(trip_id,trip_day,event_type,title,summary)
                VALUES(?,?,'route_changed','已确认新行程',?)""",
                (trip, meta["current_day"], summary),
            )
            receipt = {
                "decision": "approve",
                "proposal_id": proposal,
                "route_revision": new,
                "event_id": event.lastrowid,
            }
            db.execute(
                "INSERT INTO agent_effects VALUES(?,?,?,?,?,?)",
                (
                    "route:" + proposal,
                    proposal,
                    row["route_revision"],
                    new,
                    encode(receipt),
                    now,
                ),
            )
            self.store.transition(db, row, "succeeded")
            return receipt
