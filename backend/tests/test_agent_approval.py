import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from app.agent.api import agent_router
from app.agent.planning import RoadTimes, evaluate, schedule
from app.agent.supervisor import Supervisor
from app.config import Settings
from app.database import migrate_database
from app.roadbook.trip_manager import TripManager
from fastapi import FastAPI
from fastapi.testclient import TestClient


class Roads:
    def __init__(self, store):
        self.store = store

    async def fetch(self, nodes, pairs):
        return {
            p: {
                "minutes": 77,
                "meters": 78000,
                "source": "fixture",
                "at": self.store.now(),
            }
            for p in pairs
        }


@pytest.fixture
async def plan(tmp_path):
    path = tmp_path / "app.db"
    migrate_database(path)
    manager = TripManager(path, tmp_path / "trips", amap_key="")
    await manager.apply_dynamic_itinerary(
        "A",
        [
            {"name": name, "lat": 30 + i, "lng": 104 + i}
            for i, name in enumerate("甲乙丙丁")
        ],
    )
    cfg = SimpleNamespace(
        db_path=path,
        slow_agent_lease_sec=30,
        slow_agent_mode="active",
        slow_agent_tasks="route_plan",
        slow_agent_allow_cloud=False,
    )
    service = Supervisor(SimpleNamespace(active_trip_id="A", trip_manager=manager), cfg)
    store = service.store
    with store.db() as db:
        db.execute(
            "UPDATE custom_milestones SET visited_at='today' WHERE trip_id='A' AND route_order=1"
        )
    store.submit("A", "once", "route_plan", {"goal": "交换乙丙"})
    job = store.claim("A")
    draft = {
        "summary": "交换",
        "order": ["node-0", "node-2", "node-1", "node-3"],
        "refs": ["itinerary"],
        "missing": [],
    }
    assert await evaluate(
        store, job, draft, {"days": 2, "fixed_stays": ["node-2"]}, Roads(store)
    )
    store.finish(job, "waiting_approval", payload=draft, refs=draft["refs"])
    task = store.get("A", job["task_id"])
    app = FastAPI()
    app.include_router(agent_router(service))
    client = TestClient(
        app, client=("127.0.0.1", 50000), headers={"X-Agent-Client": "1" * 32}
    )
    base = "/api/agent/proposals/" + task["proposal_id"]
    lock = {"revision": 1, "digest": task["digest"]}
    return SimpleNamespace(
        service=service,
        store=store,
        manager=manager,
        client=client,
        base=base,
        lock=lock,
        task=task,
    )


def prepare(p, actor="1"):
    headers = {"X-Agent-Client": actor * 32}
    r = p.client.post(p.base + "/prepare", json=p.lock, headers=headers)
    assert r.status_code == 200, r.text
    return {
        "json": dict(
            **p.lock,
            request_id="confirm-" + actor,
            decision="approve",
            nonce=r.json()["nonce"],
        ),
        "headers": headers,
    }


def names(p):
    return "".join(
        n["name"] for n in p.manager.get_trip_profile("A")["custom_milestones"]
    )


def test_concurrent_decisions_and_receipt(plan):
    p = plan
    calls = [prepare(p, "1"), prepare(p, "2")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(
            pool.map(lambda kw: p.client.post(p.base + "/decision", **kw), calls)
        )
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = next(i for i, r in enumerate(replies) if r.status_code == 200)
    assert (
        p.client.post(p.base + "/decision", **calls[winner]).json()
        == replies[winner].json()
    )
    assert names(p) == "甲丙乙丁"
    with p.store.db(False) as db:
        assert db.execute("SELECT count(*) FROM agent_effects").fetchone()[0] == 1
        assert (
            db.execute(
                "SELECT count(*) FROM timeline_events WHERE event_type='route_changed'"
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT visited_at FROM custom_milestones WHERE route_order=1"
            ).fetchone()[0]
            == "today"
        )
        assert (
            db.execute(
                "SELECT count(*) FROM route_geometries WHERE trip_id='A'"
            ).fetchone()[0]
            == 0
        )
    assert p.store.get("A", p.task["task_id"])["status"] == "succeeded"


def test_abort_before_receipt_rolls_back_all(plan):
    p = plan
    kw = prepare(p)
    with p.store.db() as db:
        db.execute("""CREATE TRIGGER fail_effect BEFORE INSERT ON agent_effects
                   BEGIN SELECT RAISE(ABORT,'power cut'); END""")
    assert p.client.post(p.base + "/decision", **kw).status_code == 503
    assert names(p) == "甲乙丙丁"
    assert not p.client.get("/api/agent/itinerary").json()["confirmed_days"]
    assert p.store.get("A", p.task["task_id"])["status"] == "waiting_approval"
    with p.store.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM timeline_events WHERE event_type='route_changed'"
            ).fetchone()[0]
            == 0
        )
        db.execute("DROP TRIGGER fail_effect")
    assert p.client.post(p.base + "/decision", **kw).status_code == 200


@pytest.mark.parametrize(
    "cause", ["progress", "profile", "reset", "other_actor", "timeout", "reject"]
)
def test_stale_confirmation(plan, cause):
    p = plan
    kw = prepare(p)
    if cause == "progress":
        with p.store.db() as db:
            db.execute(
                "UPDATE custom_milestones SET visited_at='later' WHERE route_order=2"
            )
    elif cause == "profile":
        p.manager.update_trip_profile("A", {"destination_name": "别处"})
    elif cause == "reset":
        p.store.reset("A")
    elif cause == "other_actor":
        kw["headers"] = {"X-Agent-Client": "x" * 32}
    elif cause == "timeout":
        now = p.store.clock()
        p.store.clock = lambda: now + 91
    else:
        assert (
            p.client.post(
                p.base + "/decision",
                json=dict(**p.lock, decision="reject", request_id="r"),
            ).status_code
            == 200
        )
    assert p.client.post(p.base + "/decision", **kw).status_code == 409
    assert names(p) == "甲乙丙丁"


def test_schedule_evidence_and_conflict():
    nodes = list("ABCD")
    legs = [{"minutes": 90}] * 3
    rules = {
        "days": 2,
        "fixed_stays": ["B"],
        "stop_minutes": {"C": 60},
        "reserve_min": 30,
        "depart_min": 480,
    }
    days, errors = schedule(nodes, legs, rules, 4)
    assert not errors and days[1]["day"] == 5 and days[1]["finish"] == 750
    assert schedule(nodes, legs, dict(rules, latest_min=749), 4)[1]
    assert schedule(nodes, [None] * 3, rules, 4)[1]


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_LIVE") != "1", reason="opt-in synthetic cloud test"
)
@pytest.mark.parametrize(
    "model",
    ["deepseek"]
    + (["qwen3.5:9b", "qwen3.5:4b"] if os.getenv("RUN_AGENT_MATRIX") == "1" else []),
)
async def test_deepseek_through_confirmation(tmp_path, monkeypatch, model):
    monkeypatch.setattr(
        Settings, "db_path", property(lambda self: tmp_path / "synthetic.sqlite")
    )
    cfg = Settings(slow_agent_mode="active", slow_agent_allow_cloud=True)
    assert "deepseek" in cfg.llm_bg_model.lower()
    migrate_database(cfg.db_path)
    manager = TripManager(cfg.db_path, tmp_path / "trips", amap_key="")
    await manager.apply_dynamic_itinerary(
        "A",
        [
            {"name": name, "lat": 30 + i, "lng": 104 + i}
            for i, name in enumerate("甲乙丙丁")
        ],
    )
    host = SimpleNamespace(
        active_trip_id="A",
        trip_manager=manager,
        fast_brain=SimpleNamespace(network_tier="L1"),
        llm_router=SimpleNamespace(
            resolve_cloud_endpoint=lambda *a: SimpleNamespace(
                model=cfg.llm_bg_model,
                base_url=cfg.llm_bg_base_url,
                api_key=cfg.llm_bg_api_key,
            )
        ),
    )
    if model != "deepseek":
        host.fast_brain.network_tier = "L3"
        host.gatekeeper = SimpleNamespace(
            input_busy=lambda: False, cognition_busy=lambda: False
        )
        host.llm_router.resolve_local_endpoint = lambda *a: SimpleNamespace(
            base_url="http://127.0.0.1:11434/v1", model=model, api_key="ollama"
        )
    service = Supervisor(host, cfg, tmp_path / "worker")
    monkeypatch.setattr(RoadTimes, "fetch", Roads(service.store).fetch)
    app = FastAPI()
    app.include_router(agent_router(service))
    client = TestClient(
        app, client=("127.0.0.1", 50000), headers={"X-Agent-Client": "1" * 32}
    )
    route = client.get("/api/agent/itinerary").json()
    task = client.post(
        "/api/agent/tasks",
        headers={"Idempotency-Key": "synthetic"},
        json={
            "kind": "route_plan",
            "allow_cloud": True,
            "allow_maps": True,
            "constraints": {"days": 2, "itinerary_version": route["version"]},
            "goal": "请将原行程的乙丙交换，重排为甲丙乙丁，保留起终点。只需输出新顺序和变化，车程和住宿由主机核验，无需列为缺失项。",
        },
    ).json()
    await service.run(service.store.claim("A"))
    row = service.store.get("A", task["task_id"])
    assert row["status"] == "waiting_approval", (row["reason"], row["payload"])
    assert names(SimpleNamespace(manager=manager)) == "甲乙丙丁"
    p = SimpleNamespace(
        client=client,
        manager=manager,
        base="/api/agent/proposals/" + row["proposal_id"],
        lock={"revision": 1, "digest": row["digest"]},
    )
    assert client.post(p.base + "/decision", **prepare(p)).status_code == 200
    assert names(p) == "甲丙乙丁"


async def test_changed_stops_cannot_redirect_stays(plan):
    route = plan.client.get("/api/agent/itinerary").json()
    assert [n["name"] for n in route["stops"]] == list("乙丙丁")
    with plan.store.db() as db:
        db.execute("UPDATE custom_milestones SET name='新站' WHERE name='乙'")
    result = plan.client.post(
        "/api/agent/tasks",
        headers={"Idempotency-Key": "changed"},
        json={
            "kind": "route_plan",
            "goal": "第二站过夜",
            "constraints": {
                "itinerary_version": route["version"],
                "fixed_stays": ["node-2"],
            },
        },
    )
    assert result.status_code == 409 and result.json()["detail"] == "ITINERARY_CHANGED"


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_LOCAL") != "1", reason="needs LangGraph environment"
)
@pytest.mark.parametrize("before", [True, False])
async def test_langgraph_approval_recovery(plan, tmp_path, before):
    from app.agent.approval_sync import pending, reconcile
    from app.agent.supervisor import PYTHON, WORKER

    service = plan.service
    service.directory = tmp_path / "approval"
    if before:
        await reconcile(service, PYTHON, WORKER)
        assert pending(plan.store, "A") is None
        assert names(plan) == "甲乙丙丁"
    request = prepare(plan)
    assert plan.client.post(plan.base + "/decision", **request).status_code == 200
    assert pending(plan.store, "A")["committed"] == 1
    await reconcile(service, PYTHON, WORKER)
    assert pending(plan.store, "A") is None
    with plan.store.db() as db:
        db.execute("DELETE FROM agent_events WHERE event_key='graph:approved'")
    await reconcile(service, PYTHON, WORKER)
    assert pending(plan.store, "A") is None
    assert names(plan) == "甲丙乙丁"
    with plan.store.db(False) as db:
        assert db.execute("SELECT count(*) FROM agent_effects").fetchone()[0] == 1


def test_freeform_requirements_need_host_verification():
    from app.agent.planning import unresolved_conditions

    goal = "我订好了第二天的酒店，天黑前到"
    assert len(unresolved_conditions(goal, {})) == 2
    assert (
        unresolved_conditions(goal, {"fixed_stays": ["node-1"], "latest_min": 1020})
        == []
    )
    assert unresolved_conditions("重排", {"instruction": "必须有房"})


def test_approved_days_survive_agent_cleanup_only(plan):
    assert plan.client.post(plan.base + "/decision", **prepare(plan)).status_code == 200

    def days():
        return plan.client.get("/api/agent/itinerary").json()["confirmed_days"]

    current = days()
    assert [d["names"] for d in current] == [["甲", "丙"], ["丙", "乙", "丁"]]
    assert [d["drive"] for d in current] == [77, 154]
    plan.store.reset("A")
    assert days() == current
    plan.manager.update_trip_profile("A", {"destination_name": "新终点"})
    assert not days()
