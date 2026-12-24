import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.agent.ledger import Conflict, Ledger, Missing
from app.agent.retention import collect
from app.agent.review import GOALS, Reviews
from app.agent.supervisor import Supervisor
from app.database import migrate_database
from app.main import TrailMateOrchestrator
from app.memory.working_memory import WorkingMemory


def make_ledger(tmp):
    path = tmp / "resilience.sqlite"
    migrate_database(path)
    return Ledger(path)


async def test_interrupt_before_slow_tablet_and_busy_sqlite(tmp_path):
    ledger = make_ledger(tmp_path)
    memory = WorkingMemory(ledger.path, "A")
    uid = memory.begin_assistant_turn(1, require_ack=True)
    memory.add_planned_sentence(uid, "前半句。")
    memory.add_planned_sentence(uid, "不该记住。")
    memory.ack_sentence(uid, 0)
    app = TrailMateOrchestrator.__new__(TrailMateOrchestrator)
    app._speak_task = app._playback = None
    app.working_memory = memory
    app.asr_vad = Mock()
    app.gatekeeper = Mock()
    app.blackboard = SimpleNamespace(cognitive_load="low")
    sent = asyncio.Event()

    class Stalled:
        async def send_json(self, packet):
            await asyncio.sleep(3)

    class Tablet:
        async def send_json(self, packet):
            assert packet == {"type": "interrupt"}
            sent.set()

    tablet = Tablet()
    app.clients = {Stalled(), tablet}
    with ledger.db():
        start = time.perf_counter()
        call = asyncio.create_task(app.user_interrupt())
        await asyncio.wait_for(sent.wait(), timeout=0.05)
        assert time.perf_counter() - start < 0.05
        await asyncio.sleep(0.08)
        assert not call.done()
    assert (await call)["spoken_text"] == "前半句。"
    assert app.clients == {tablet}
    assert not memory.ack_sentence(uid, 1)
    with ledger.db(False) as db:
        assert (
            db.execute("SELECT spoken_text FROM dialogue_turns").fetchone()[0]
            == "前半句。"
        )


def test_privacy_clear_disposes_scoped_files_and_suppresses_replay(tmp_path):
    store = make_ledger(tmp_path)
    root = tmp_path / "agent"
    root.mkdir()
    with store.db() as db:
        for trip in ("A", "B"):
            db.execute(
                """INSERT INTO dialogue_turns(turn_uid,trip_id,role,planned_text,spoken_text)
                VALUES(?,?,'user','我想看日出','我想看日出')""",
                (trip, trip),
            )
    reviews = Reviews(store)
    reviews.scan("A", GOALS.keys())
    reviews.scan("B", GOALS.keys())
    job = store.claim("A")
    checkpoint = root / (job["thread_id"] + ".sqlite")
    checkpoint.write_text("fixture")
    (root / "original.gpx").write_text("not managed")
    store.privacy("A", "clear", 1, 1)
    with pytest.raises(Conflict):
        store.privacy("A", "clear", 1, 1)
    with pytest.raises(Missing):
        store.finish(job, "failed")
    collect(SimpleNamespace(store=store, settings=SimpleNamespace(), directory=root))
    assert not checkpoint.exists() and (root / "original.gpx").exists()
    Reviews(Ledger(store.path)).scan("A", GOALS.keys())
    assert store.listing("A")["tasks"] == [] and store.listing("B")["tasks"]
    with store.db(False) as db:
        assert db.execute("SELECT COUNT(*) FROM dialogue_turns").fetchone()[0] == 2


async def test_withdraw_retires_existing_report_and_stops_reimport(tmp_path):
    from app.roadbook.trip_manager import TripManager

    store = make_ledger(tmp_path)
    manager = TripManager(store.path, tmp_path / "trips", amap_key="")
    manager.get_trip_profile("A")
    config = SimpleNamespace(
        db_path=store.path,
        slow_agent_mode="active",
        slow_agent_lease_sec=30,
        slow_agent_allow_exec=False,
        slow_agent_retention_days=7,
    )
    service = Supervisor(
        SimpleNamespace(active_trip_id="A", trip_manager=manager),
        config,
        tmp_path / "worker",
    )
    with store.db() as db:
        db.execute("""INSERT INTO dialogue_turns(turn_uid,trip_id,role,planned_text,spoken_text)
            VALUES('a','A','user','我想看日出','我想看日出')""")

    async def report(key):
        task = store.submit(
            "A", key, "artifact_job", {"goal": "报告", "source_refs": ["conversation"]}
        )
        job = store.claim("A")
        await service.run(job)
        info = store.get("A", task["task_id"])["payload"]["artifact"]
        return info["id"], job

    ident, _ = await report("r1")
    assert service.reports.download("A", ident)
    service.reviews.withdraw("A", "日出")
    with pytest.raises(Missing):
        service.reports.download("A", ident)
    collect(service)
    assert not (service.reports.root / (ident + ".zip")).exists()
    _, job = await report("r2")
    snapshot, _ = await service.reports.tracks(job, False)
    assert service.reports.read(job, snapshot)[0]["conversation"] == []


async def test_network_permission_and_local_preemption(tmp_path):
    store = make_ledger(tmp_path)
    flags = SimpleNamespace(input_busy=lambda: False, cognition_busy=lambda: False)
    router = SimpleNamespace(
        resolve_cloud_endpoint=lambda *args: SimpleNamespace(
            base_url="https://example.invalid", model="synthetic", api_key="fixture"
        ),
        resolve_local_endpoint=lambda *args: SimpleNamespace(
            base_url="http://localhost:11434/v1"
        ),
    )
    host = SimpleNamespace(
        active_trip_id="A",
        gatekeeper=flags,
        llm_router=router,
        fast_brain=SimpleNamespace(network_tier="L1"),
    )
    cfg = SimpleNamespace(
        db_path=store.path,
        slow_agent_mode="active",
        slow_agent_lease_sec=30,
        slow_agent_allow_cloud=True,
    )
    service = Supervisor(host, cfg, tmp_path / "worker")
    task = store.submit("A", "one", "route_plan", {"goal": "测试", "allow_cloud": True})
    job = store.claim("A")
    targets = []
    for level in ("L1", "L2", "L3", "L1"):
        host.fast_brain.network_tier = level
        targets.append(service.endpoint(job)[1])
    assert targets == [True, False, False, True]
    job["input"] = json.dumps({"goal": "no external data"})
    assert not service.endpoint(job)[1]
    assert store.get("A", task["task_id"])["status"] == "running"


def test_sensitive_nested_text_stays_local():
    from app.agent.supervisor import sensitive

    assert sensitive({"guides": [{"text": "家庭住址保密"}]})
    assert sensitive({"constraints": {"instruction": "请核对血压记录"}})
    assert sensitive({"guide": {"text": "纬度 36.123456"}})
    assert not sensitive({"guide": {"text": "预计驾驶128分钟"}})
