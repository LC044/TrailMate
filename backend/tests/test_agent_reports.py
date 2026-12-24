import io
import json
import os
import zipfile
from types import SimpleNamespace

import pytest
from app.agent import sandbox
from app.agent.api import agent_router
from app.agent.dialogue import delegate
from app.agent.schedule import advance, assess
from app.agent.supervisor import Supervisor
from app.database import migrate_database
from app.roadbook.trip_manager import TripManager
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture
def fixture(tmp_path):
    path = tmp_path / "report.sqlite"
    migrate_database(path)
    manager = TripManager(path, tmp_path / "trips", amap_key="")
    manager.get_trip_profile("test")
    cfg = SimpleNamespace(
        db_path=path,
        slow_agent_mode="active",
        slow_agent_allow_exec=True,
        slow_agent_tasks="daily_review,artifact_job",
        slow_agent_retention_days=7,
        slow_agent_lease_sec=30,
    )
    service = Supervisor(
        SimpleNamespace(active_trip_id="test", trip_manager=manager),
        cfg,
        tmp_path / "workspace",
    )
    with service.store.db() as db:
        for day in range(1, 8):
            for t, lat, z in [
                ("08:00", 30, 100),
                ("08:01", 30.01, 125),
                ("10:00", 30.1, 900),
            ]:
                db.execute(
                    """INSERT INTO telemetry_logs(trip_id,recorded_at,lat,lng,altitude_m,is_simulated)
                    VALUES('test',?,?,100,?,1)""",
                    (f"2026-12-{day:02d} {t}:00", lat, z),
                )
        folder = manager.trips_dir / "test" / "Day01" / "timelapse"
        folder.mkdir(parents=True)
        photo = folder / "frame.jpg"
        Image.new("RGB", (60, 30)).save(photo)
        for _ in range(2):
            db.execute(
                """INSERT INTO timelapse_frames(trip_id,trip_day,lat,lng,file_path)
                          VALUES('test',1,30,100,?)""",
                (str(photo),),
            )
    app = FastAPI()
    app.include_router(agent_router(service))
    return service, TestClient(app, client=("127.0.0.1", 50000)), photo


async def run(fixture, enrich=False):
    service, client, photo = fixture
    original = photo.read_bytes()
    accepted = client.post(
        "/api/agent/tasks",
        headers={"Idempotency-Key": "test"},
        json={
            "kind": "artifact_job",
            "goal": "根据七日统计简述行程",
            "source_refs": ["photos"],
            "allow_cloud": enrich,
            "constraints": {"enrich": enrich},
        },
    )
    assert accepted.status_code == 202
    await service.run(service.store.claim("test"))
    task = service.store.get("test", accepted.json()["task_id"])
    assert task["payload"], task["reason"]
    info = task["payload"]["artifact"]
    url = "/api/agent/artifacts/" + info["id"]
    download = client.get(url)
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        facts = json.loads(archive.read("facts.json"))
        assert len(facts["stats"]["days"]) == 7
        for day in facts["stats"]["days"].values():
            assert (
                day["gain_m"] == 25
                and day["gaps"] >= 1
                and day["km"] == pytest.approx(1.112)
            )
        assert len([p for p in archive.namelist() if p.startswith("photos/")]) == 1
        assert "conversation" not in facts and facts["simulated"]
        assert len(json.loads(archive.read("manifest.json"))["files"]) == 3
    assert original == photo.read_bytes()
    service.host.active_trip_id = "other"
    assert client.get(url).status_code == 404
    service.host.active_trip_id = "test"
    (service.reports.root / (info["id"] + ".zip")).write_bytes(b"x" * info["bytes"])
    assert client.get(url).status_code == 404
    return task, facts


async def test_offline_stats_and_integrity(fixture, monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: None)
    task, facts = await run(fixture)
    assert task["status"] == "partial" and "gpx_stats" not in facts


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_DOCKER") != "1", reason="requires pinned local container"
)
async def test_pinned_gpx_container(fixture):
    task, facts = await run(fixture)
    assert task["status"] == "succeeded", task["payload"]["missing"]
    assert facts["gpx_stats"] == facts["stats"] and task["metrics"]["tools"] == 1


@pytest.mark.parametrize("photos", [True, False])
async def test_evening_photo_commitment_requires_result(fixture, photos):
    service, _, photo = fixture
    service.host.blackboard = SimpleNamespace(trip_day=1)
    if not photos:
        photo.unlink()
    store = service.store
    text = "车叫小蓝，想看云海，今晚帮我选照片"
    with store.db() as db:
        db.execute(
            """INSERT INTO dialogue_turns(turn_uid,trip_id,role,planned_text,spoken_text)
            VALUES('turn','test','user',?,?)""",
            (text, text),
        )
    assert "七点" in await delegate(service, text, "turn")
    service.reviews.withdraw("test", "云海")
    assert all("云海" not in row["spoken_text"] for row in service.reviews.list("test"))
    assert store.claim("test") is None
    advance(store, "test", 1, "18:59", True)
    advance(store, "test", 1, "19:01", False)
    assert store.claim("test") is None
    advance(store, "test", 1, "19:02", True)
    job = store.claim("test")
    assert service.reviews.list("test")[0]["commitment"] == "watching"
    await service.run(job)
    state = service.reviews.list("test")[0]
    assert (state["commitment"] == "completed") == photos
    if photos:
        assert service.reports.download(
            "test", state["completed_by"].removeprefix("artifact:")
        )
    assert store.claim("test") is None


def test_reassessment_follows_change_only(fixture):
    service, _, _ = fixture
    store = service.store
    for _ in range(10):
        assess(store, "test", 1, False, False, 5, False)
    assert store.listing("test")["tasks"] == []
    for _ in range(3):
        assess(store, "test", 1, False, False, 31, True)
    tasks = store.listing("test")["tasks"]
    assert len(tasks) == 1 and tasks[0]["source"] == "reassessment"
    assert not tasks[0]["input"]["allow_cloud"]


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_MATRIX") != "1"
    or os.getenv("RUN_AGENT_LIVE") != "1"
    or os.getenv("RUN_AGENT_DOCKER") != "1",
    reason="matrix with real model endpoints and Docker",
)
@pytest.mark.parametrize("model", ["deepseek", "qwen3.5:9b", "qwen3.5:4b"])
async def test_model_gpx(fixture, model):
    from app.config import Settings

    cfg = Settings()
    service, _, _ = fixture
    service.settings.slow_agent_allow_cloud = True
    host = service.host
    host.gatekeeper = SimpleNamespace(
        input_busy=lambda: False, cognition_busy=lambda: False
    )
    host.fast_brain = SimpleNamespace(
        network_tier="L1" if model == "deepseek" else "L3"
    )
    host.llm_router = SimpleNamespace(
        resolve_cloud_endpoint=lambda *a: SimpleNamespace(
            model=cfg.llm_bg_model,
            base_url=cfg.llm_bg_base_url,
            api_key=cfg.llm_bg_api_key,
        ),
        resolve_local_endpoint=lambda *a: SimpleNamespace(
            base_url="http://127.0.0.1:11434/v1", model=model, api_key="ollama"
        ),
    )
    task, facts = await run(fixture, True)
    assert facts["gpx_stats"] == facts["stats"]
    assert task["metrics"].get("model_calls", 0) > 0, task["metrics"].get("model_error")


async def test_sandbox_policy_and_input_limit(monkeypatch):
    async def inspect(*args, **kwargs):
        for flag, value in [
            ("--network", "none"),
            ("--read-only", None),
            ("--pull", "never"),
            ("--user", "65534:65534"),
            ("--memory", "512m"),
            ("--pids-limit", "64"),
            ("--cap-drop", "ALL"),
        ]:
            assert flag in args and (not value or args[args.index(flag) + 1] == value)
        assert not {
            "--volume",
            "--mount",
            "--privileged",
            "-v",
            "sh",
            "bash",
        }.intersection(args)
        assert args[-1] == sandbox.script() and sandbox.IMAGE in args
        raise OSError("sandbox unavailable")

    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(sandbox.asyncio, "create_subprocess_exec", inspect)
    with pytest.raises(ValueError, match="INPUT_LIMIT"):
        await sandbox.analyze(b"<!DOCTYPE gpx>")
    with pytest.raises(OSError, match="sandbox unavailable"):
        await sandbox.analyze(b"<gpx/>")


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_DOCKER") != "1", reason="requires pinned local container"
)
async def test_real_sandbox_timeout():
    import asyncio

    with pytest.raises(asyncio.TimeoutError):
        await sandbox.analyze(b"<gpx/>", timeout=0.001)


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_DOCKER") != "1", reason="requires pinned local container"
)
async def test_real_sandbox_boundaries(monkeypatch, tmp_path):
    # Only this test substitutes a fixed diagnostic for the GPX program.
    marker = tmp_path / "synthetic-host-only.txt"
    marker.write_text("synthetic", encoding="utf8")
    diagnostic = """
import json, os, resource, socket, sys
from pathlib import Path

marker = sys.stdin.read()
def denied(path, mode):
    try:
        with open(path, mode):
            return False
    except OSError:
        return True

root = Path("/sys/fs/cgroup")
print(json.dumps(dict(version="1.0", days={}, uid=os.getuid(),
    host_absent=denied(marker, "rb"), readonly=denied("/tmp/demo.sqlite", "xb"),
    interfaces=sorted(name for _,name in socket.if_nameindex()),
    memory=int((root / "memory.max").read_text()),
    pids=int((root / "pids.max").read_text()),
    cpu=(root / "cpu.max").read_text().split(),
    file_limit=resource.getrlimit(resource.RLIMIT_FSIZE)[1])))
"""
    monkeypatch.setattr(sandbox, "script", lambda: diagnostic)
    observed = await sandbox.analyze(marker.as_posix().encode())
    assert observed["uid"] == 65534
    assert observed["host_absent"] and observed["readonly"]
    assert observed["interfaces"] == ["lo"]
    assert observed["memory"] == 512 * 1024**2
    assert observed["pids"] == 64
    quota, period = map(int, observed["cpu"])
    assert quota / period == 0.1
    assert observed["file_limit"] == 256 * 1024**2
