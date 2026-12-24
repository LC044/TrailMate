from concurrent.futures import ThreadPoolExecutor

import pytest
from app.agent.ledger import Conflict, Ledger, Missing
from app.database import migrate_database


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "agent.sqlite"
    migrate_database(path)
    now = [100]
    return Ledger(path, lambda: now[0]), now


def submit(store):
    return store.submit("A", "once", "route_plan", {"goal": "比较两天行程"})


def test_atomic_submission_and_claim(ledger):
    store, _ = ledger
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = list(pool.map(lambda _: submit(store), range(4)))
        jobs = list(pool.map(lambda _: store.claim("A"), range(4)))
    assert len({r["task_id"] for r in tasks}) == 1
    assert len([j for j in jobs if j]) == 1
    assert "lease_token" not in store.listing("A")["tasks"][0]
    with pytest.raises(Conflict):
        store.submit("A", "once", "route_plan", {"goal": "不同目标"})


def test_power_loss_and_late_worker(ledger):
    store, now = ledger
    task = submit(store)["task_id"]
    old = store.claim("A")
    now[0] += 20
    store.heartbeat(old)
    now[0] += 15
    store = Ledger(store.path, store.clock)
    assert store.claim("A") is None
    now[0] += 16
    new = store.claim("A")
    assert new["thread_id"] == old["thread_id"]
    with pytest.raises(Conflict):
        store.finish(old, "failed")
    store.finish(new, "succeeded", payload={"summary": "已完成"})
    assert store.get("A", task)["payload"]["summary"] == "已完成"
    assert store.claim("A") is None


def test_amend_cancel_and_reset(ledger):
    store, _ = ledger
    task = submit(store)["task_id"]
    old = store.claim("A")
    args = ("A", task, "amend", 1, "a", ["天黑前入住"])
    assert store.action(*args) == store.action(*args)
    assert submit(store)["revision"] == 2
    with pytest.raises(Conflict):
        store.action("A", task, "cancel", 1, "b")
    with pytest.raises(Conflict):
        store.heartbeat(old)
    store.action("A", task, "pause", 2, "c")
    assert store.claim("A") is None
    store.action("A", task, "resume", 2, "d")
    new = store.claim("A")
    store.action("A", task, "cancel", 2, "e")
    with pytest.raises(Conflict):
        store.finish(new, "succeeded", payload={"summary": "late"})
    with pytest.raises(Missing):
        store.get("B", task)
    store.reset("A")
    assert not store.listing("A")["tasks"]
    assert submit(store)["task_id"] != task


def test_proposal_timeout_and_network_backoff(ledger):
    store, now = ledger
    task = submit(store)["task_id"]
    store.finish(store.claim("A"), "waiting_network")
    assert store.claim("A") is None
    now[0] += 31
    store.finish(store.claim("A"), "waiting_approval", payload={"days": [1, 2]})
    assert store.get("A", task)["proposal_id"]
    now[0] += 1801
    assert store.claim("A") is None
    assert store.get("A", task)["status"] == "stale"


def test_monitor_heartbeat_after_report_commit(ledger):
    store, _ = ledger
    store.submit("A", "one", "artifact_job", {"goal": "制作报告"})
    job = store.claim("A")
    store.finish(job, "succeeded", payload={"summary": "完成"})
    store.heartbeat(job, monitoring_report=True)
    with pytest.raises(Conflict):
        store.heartbeat(job)
    with pytest.raises(Conflict):
        store.heartbeat(dict(job, attempt=0), monitoring_report=True)
    with pytest.raises(Conflict):
        store.finish(job, "failed")


def test_automatic_backlog_reserves_capacity_for_user(ledger):
    store, _ = ledger
    for i in range(16):
        store.submit("A", f"auto-{i}", "memory_review", {"goal": "整理"}, "review")
    with pytest.raises(Conflict, match="QUEUE_FULL"):
        store.submit("A", "overflow", "memory_review", {"goal": "整理"}, "review")
    task = submit(store)
    assert (
        task["state"] == "queued" and task["event_seq"] and "cancel" in task["actions"]
    )
    assert store.claim("A")["task_id"] == task["task_id"]


def test_sensitive_resume_never_republishes(ledger):
    store, _ = ledger
    body = {"goal": "资料核对", "allow_cloud": True, "allow_maps": True}
    task = store.submit("A", "private", "route_plan", body)["task_id"]
    store.finish(store.claim("A"), "paused", "PRIVATE_DATA")
    retry = store.action("A", task, "resume", 1, "local")
    assert (
        retry["revision"] == 2
        and not retry["input"]["allow_cloud"]
        and not retry["input"]["allow_maps"]
    )
    assert store.submit("A", "private", "route_plan", body)["revision"] == 2


def test_upgrade_existing_trip_with_backup(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from shutil import copyfile

    from app import database

    scripts = tmp_path / "old"
    scripts.mkdir()
    for script in sorted(database.MIGRATIONS.glob("*.sql"))[:4]:
        copyfile(script, scripts / script.name)
    db = tmp_path / "trip.sqlite"
    with monkeypatch.context() as scoped:
        scoped.setattr(database, "MIGRATIONS", scripts)
        assert migrate_database(db) == 4
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE milestones SET visited_at='before' WHERE id=1")
    assert migrate_database(db) >= 10
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute(
            "SELECT visited_at FROM milestones WHERE id=1"
        ).fetchone() == ("before",)
    assert len(list((tmp_path / "backups").glob("*"))) == 1
    assert migrate_database(db) >= 10
    assert len(list((tmp_path / "backups").glob("*"))) == 1
