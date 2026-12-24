import os
from types import SimpleNamespace

import pytest
from app.agent.ledger import Ledger, Missing
from app.agent.review import GOALS, Reviews
from app.agent.supervisor import Supervisor
from app.brain.companion import TripCompanion
from app.database import migrate_database


@pytest.fixture
def reviews(tmp_path):
    path = tmp_path / "reviews.sqlite"
    migrate_database(path)
    store = Ledger(path)
    with store.db() as db:
        for uid, role, text in [
            ("driver", "user", "车叫小蓝，想看云海，晚上帮我选照片"),
            ("assistant", "assistant", "你喜欢草原"),
            ("later", "user", "旅途中我最喜欢云海"),
        ]:
            db.execute(
                """INSERT INTO dialogue_turns(turn_uid,trip_id,role,planned_text,spoken_text,consolidated)
                      VALUES(?,'A',?,?,?,1)""",
                (uid, role, text, text),
            )
    return Reviews(store)


def project(reviews, kind, items):
    store = reviews.store
    job = store.claim("A", {kind})
    evidence = reviews.snapshot(job)
    assert all("草原" not in r["text"] for r in evidence.values())
    obs = [{"ref": "turn-0", "category": k, "quote": v} for k, v in items]
    store.finish(
        job,
        "succeeded",
        payload={"refs": ["turn-0"], "summary": "test", "observations": obs},
        project=reviews.project({"evidence": evidence}, "湖边"),
    )
    return job


def test_multiple_intents_independent_of_legacy_and_revoke(reviews):
    store = reviews.store
    reviews.scan("A", GOALS.keys())
    job = project(
        reviews,
        "memory_review",
        [
            ("nickname", "小蓝"),
            ("wish", "想看云海"),
            ("promise", "晚上帮我选照片"),
            ("preference", "你喜欢草原"),
        ],
    )
    assert not reviews.list("B")
    rows = reviews.list("A")
    assert len(rows) == 3
    assert {r["category"] for r in rows} == {"nickname", "wish", "promise"}
    wish = next(r for r in rows if r["category"] == "wish")
    assert wish["commitment"] == "watching"
    reviews.change("A", wish["id"], "complete")
    assert any(r["completed_by"] == "user" for r in reviews.list("A"))
    late = store.claim("A", {"commitment_review"})
    reviews.change("A", wish["id"], "forget")
    assert not reviews.list("A")
    with pytest.raises(Missing):
        store.finish(late, "failed")
    with pytest.raises(Missing):
        store.get("A", job["task_id"])
    Reviews(Ledger(store.path)).scan("A", GOALS.keys())
    assert store.claim("A", {"memory_review"}) is None


def test_suppressed_before_scan(reviews):
    reviews.withdraw("A", "云海")
    reviews.scan("A", GOALS.keys())
    assert not reviews.store.listing("A")["tasks"]


@pytest.mark.skipif(os.getenv("RUN_AGENT_LOCAL") != "1", reason="needs local Ollama")
async def test_real_review_on_local_qwen(reviews, tmp_path):
    model = os.environ.get("REVIEW_MODEL", "qwen3.5:4b")
    endpoint = SimpleNamespace(
        model=model, api_key="ollama", base_url="http://127.0.0.1:11434/v1"
    )
    host = SimpleNamespace(
        active_trip_id="A",
        blackboard=SimpleNamespace(current_section="湖边"),
        gatekeeper=SimpleNamespace(
            input_busy=lambda: False, cognition_busy=lambda: False
        ),
        llm_router=SimpleNamespace(resolve_local_endpoint=lambda _: endpoint),
        fast_brain=SimpleNamespace(network_tier="L3"),
    )
    cfg = SimpleNamespace(
        slow_agent_mode="active",
        slow_agent_allow_cloud=False,
        slow_agent_lease_sec=30,
        db_path=reviews.store.path,
    )
    supervisor = Supervisor(host, cfg, tmp_path / "workspace")
    reviews.scan("A", {"memory_review"})
    job = reviews.store.claim("A")
    await supervisor.run(job)
    task = reviews.store.get("A", job["task_id"])
    assert task["status"] in {"succeeded", "partial"}, task["reason"]
    assert {"nickname", "wish", "promise"} <= {
        x["category"] for x in reviews.list("A")
    }, task["payload"]


def test_topic_uses_local_pool_and_heard_marker(reviews):
    reviews.scan("A", {"topic_plan"})
    project(reviews, "topic_plan", [("topic", "云海"), ("topic", "盲目超车")])
    planner = TripCompanion(reviews.store.path, "A").returns
    planner.agent_enabled = True
    assert not planner.collect(1, 100, "别处")
    planner.prepared = planner.collect(1, 100, "湖边 ")
    assert len(planner.prepared) == 1
    bb = SimpleNamespace(
        trip_day=1,
        gps_unavailable=False,
        off_route=False,
        current_section="湖边",
        nearest_milestone=None,
    )
    assert planner.pick(bb, 101, False)[1] == "云海"
    assert not planner.pick(bb, 1500, True)
    planner.heard(1, "云海")
    assert not planner.collect(1, 102, "湖边 ")


def test_seven_days_confirm_and_revoke(reviews):
    from app.agent.schedule import assess

    store = reviews.store
    reviews.scan("A", {"memory_review"})
    project(reviews, "memory_review", [("wish", "想看云海")])
    wish = next(x for x in reviews.list("A") if x["category"] == "wish")
    assess(store, "A", 1, False, False, 0, False)
    reviews.change("A", wish["id"], "confirm")
    assess(store, "A", 1, False, False, 0, False)
    recheck = store.listing("A", source="reassessment")["tasks"][0]
    assert not recheck["input"]["allow_cloud"]
    for day in range(2, 8):
        with store.db() as db:
            db.execute(
                """INSERT INTO dialogue_turns(turn_uid,trip_id,trip_day,role,planned_text,spoken_text,created_at)
                 VALUES(?,'A',?,'user','喜欢云海','喜欢云海',?)""",
                (str(day), day, f"2026-12-{day:02d} 10:00:00"),
            )
        reviews = Reviews(Ledger(store.path))
        reviews.scan("A", {"memory_review"})
        project(reviews, "memory_review", [("preference", "喜欢云海")])
    assert {r["trip_day"] for r in reviews.list("A")} == set(range(1, 8))
    reviews.change("A", wish["id"], "correct", "希望看湖泊")
    with pytest.raises(Missing):
        store.get("A", recheck["task_id"])
    reviews.withdraw("A", "云海")
    reviews = Reviews(Ledger(store.path))
    reviews.scan("A", GOALS.keys())
    assert reviews.list("A") == [] and reviews.list("B") == []
    assert not store.claim("A")


async def test_legacy_model_does_not_duplicate_agent_review():
    from unittest.mock import AsyncMock, Mock

    from app.brain.slow_brain import SlowBrain

    turns = [
        {"id": i, "trip_day": 1, "role": "user", "spoken_text": "桌面测试普通句子"}
        for i in (1, 2)
    ]
    memory = SimpleNamespace(
        fetch_unconsolidated_turns=lambda limit: turns, mark_turns_consolidated=Mock()
    )
    legacy = SimpleNamespace(
        cfg=SimpleNamespace(slow_agent_mode="active", slow_agent_tasks="memory_review"),
        working_memory=memory,
        _try_llm_memory_extract=AsyncMock(),
    )
    result = await SlowBrain.consolidate_recent_dialogue(legacy)
    assert result["turns_scanned"] == 2
    memory.mark_turns_consolidated.assert_called_once_with([1, 2])
    legacy._try_llm_memory_extract.assert_not_awaited()
