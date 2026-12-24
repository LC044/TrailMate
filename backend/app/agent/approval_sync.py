"""Reconcile LangGraph wait points with committed decisions after restart."""

import asyncio

from .ledger import encode


def pending(store, trip):
    with store.db(False) as db:
        row = db.execute(
            """SELECT p.proposal_id,p.status,r.task_id,r.revision,r.thread_id,
            coalesce(d.decision_id,'closed-'||p.proposal_id) AS decision_id,
            e.receipt IS NOT NULL AS committed
            FROM agent_proposals p JOIN agent_results a USING(result_id)
            JOIN agent_runs r USING(task_id,revision)
            JOIN agent_tasks t USING(task_id) JOIN agent_trip_state s USING(trip_id,epoch)
            LEFT JOIN agent_decisions d ON d.proposal_id=p.proposal_id AND d.decision IS NOT NULL
            LEFT JOIN agent_effects e ON e.proposal_id=p.proposal_id
            WHERE t.trip_id=? AND (p.status<>'approved' OR (d.decision='approve' AND e.receipt IS NOT NULL))
            AND NOT EXISTS (SELECT 1 FROM agent_events v WHERE v.task_id=r.task_id AND v.revision=r.revision
                AND v.event_key='graph:'||p.status)
            ORDER BY p.status='pending',r.updated_at LIMIT 1""",
            (trip,),
        ).fetchone()
        return dict(row) if row else None


def acknowledge(store, row):
    with store.db() as db:
        if not db.execute(
            "SELECT 1 FROM agent_runs WHERE thread_id=?", (row["thread_id"],)
        ).fetchone():
            db.execute(
                "INSERT OR IGNORE INTO agent_cleanup VALUES(?,?)",
                (row["thread_id"], store.now()),
            )
            return
        db.execute(
            """INSERT OR IGNORE INTO agent_events(task_id,revision,event_key,type,summary,at_ms)
            VALUES(?,?,?,'graph_synced','',?)""",
            (row["task_id"], row["revision"], "graph:" + row["status"], store.now()),
        )


async def reconcile(service, python, worker):
    row = await asyncio.to_thread(pending, service.store, service.host.active_trip_id)
    if not row:
        return
    service.directory.mkdir(parents=True, exist_ok=True)
    packet = {
        key: row[key] for key in ("proposal_id", "status", "decision_id", "committed")
    }
    packet["checkpoint"] = str(service.directory / (row["thread_id"] + ".sqlite"))
    proc = await asyncio.create_subprocess_exec(
        str(python),
        "-I",
        "-X",
        "utf8",
        str(worker / "approval_graph.py"),
        cwd=service.directory,
        env=service.environment(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.communicate(encode(packet).encode()), 30)
        if proc.returncode:
            raise OSError("APPROVAL_SYNC_FAILED")
        await asyncio.to_thread(acknowledge, service.store, row)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
