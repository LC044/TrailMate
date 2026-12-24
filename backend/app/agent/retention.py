"""Garbage-collect only generated objects below the private Agent workspace."""

import re
import time

KEY = re.compile(r"^[a-f0-9]{32}$")
OBJECT = re.compile(r"^[a-f0-9]{32}\.(?:partial|zip)$")


def collect(service):
    store = service.store
    now = store.now()
    cutoff = (
        now
        - max(1, getattr(service.settings, "slow_agent_retention_days", 7)) * 86400000
    )
    directory = service.directory
    if directory.is_symlink() or (directory / "reports").is_symlink():
        raise OSError("UNSAFE_WORKSPACE")
    with store.db() as db:
        db.execute(
            """DELETE FROM agent_tasks WHERE task_id IN (
            SELECT t.task_id FROM agent_tasks t JOIN agent_runs r
            ON r.task_id=t.task_id AND r.revision=t.current_revision
            WHERE r.status IN ('succeeded','partial','failed','stale','cancelled')
            AND r.updated_at<? LIMIT 100)""",
            (cutoff,),
        )
        db.execute("DELETE FROM agent_artifacts WHERE expires_at<=?", (now,))
        db.execute("DELETE FROM agent_topics WHERE expires_at<=?", (now,))
        db.execute(
            "DELETE FROM agent_decisions WHERE decision IS NULL AND expires_at<=?",
            (now,),
        )
        queued = [
            r[0] for r in db.execute("SELECT thread_id FROM agent_cleanup LIMIT 100")
        ]
        live = {r[0] for r in db.execute("SELECT object_key FROM agent_artifacts")}
        expired = [
            r[0]
            for r in db.execute("SELECT object_key FROM agent_object_cleanup LIMIT 100")
        ]
    removed = []
    for key in queued:
        if not KEY.fullmatch(key):
            continue
        try:
            for extension in (
                ".sqlite",
                ".sqlite-shm",
                ".sqlite-wal",
                ".sqlite-journal",
            ):
                (directory / (key + extension)).unlink(missing_ok=True)
            removed.append((key,))
        except OSError:
            continue
    if removed:
        with store.db() as db:
            db.executemany("DELETE FROM agent_cleanup WHERE thread_id=?", removed)
    for key in expired:
        if OBJECT.fullmatch(key) and key not in live:
            try:
                (directory / "reports" / key).unlink(missing_ok=True)
            except OSError:
                continue
            with store.db() as db:
                db.execute(
                    "DELETE FROM agent_object_cleanup WHERE object_key=?", (key,)
                )
    for path in (directory / "reports").glob("*"):
        if (
            path.name not in live
            and OBJECT.fullmatch(path.name)
            and path.stat().st_mtime < time.time() - 120
        ):
            path.unlink(missing_ok=True)
    return sum(
        p.stat().st_size
        for base in (directory, directory / "reports")
        for p in base.glob("*")
        if p.is_file() and not p.is_symlink()
    )
