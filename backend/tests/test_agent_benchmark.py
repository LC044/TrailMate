"""Opt-in desktop replay. Captures timings, never audio, original trips or model keys."""

import asyncio
import json
import os
import statistics
import time
from types import SimpleNamespace

import pytest
from app.agent.supervisor import Supervisor
from app.config import Settings
from app.database import migrate_database
from app.main import TrailMateOrchestrator


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_BENCH") != "1", reason="requires local speech models"
)
async def test_realtime_during_offline_report_load(tmp_path, monkeypatch):
    db_path = tmp_path / "bench.sqlite"
    monkeypatch.setattr(Settings, "db_path", property(lambda _: db_path))
    migrate_database(db_path)
    cabin = TrailMateOrchestrator()
    trip = cabin.active_trip_id
    cabin.fast_brain.network_tier = "L3"
    cabin.blackboard.cognitive_load = "low"
    monkeypatch.setattr(cabin, "_sync_blackboard", dict)
    cfg = SimpleNamespace(
        slow_agent_mode="active",
        slow_agent_allow_exec=True,
        db_path=db_path,
        slow_agent_lease_sec=30,
        slow_agent_retention_days=7,
    )
    worker = Supervisor(cabin, cfg, tmp_path / "agent")
    with worker.store.db() as db:
        db.executemany(
            """INSERT INTO telemetry_logs(trip_id,recorded_at,lat,lng,altitude_m,is_simulated)
                       VALUES(?,datetime('2026-01-01',?,'localtime'),?,?,?,1)""",
            [
                (trip, f"+{i} seconds", 30 + i * 0.0001, 102, 100 + i % 20)
                for i in range(20000)
            ],
        )

    class Probe:
        async def send_json(self, msg):
            if msg["type"] == "interrupt":
                self.interrupt = time.perf_counter()
            elif msg["type"] == "audio_chunk" and not self.first:
                self.first = time.perf_counter()
                self.provider = msg["tts_provider"]

    probe = Probe()
    cabin.clients = {probe}

    async def roundtrip():
        probe.first = 0
        start = time.perf_counter()
        await cabin.submit_dialogue("你在听吗", from_voice=True)
        await cabin._speak_task
        assert probe.first > start and probe.provider.startswith("local_"), getattr(
            probe, "provider", None
        )
        edge = time.perf_counter()
        await cabin.user_interrupt()
        assert 0 <= (probe.interrupt - edge) < 0.05
        return ((probe.first - start) * 1000, (probe.interrupt - edge) * 1000)

    enabled = asyncio.Event()
    samples = []

    async def load():
        while enabled.is_set():
            key = str(len(samples))
            started = time.perf_counter()
            task = await asyncio.to_thread(
                worker.store.submit, trip, key, "artifact_job", {"goal": "统计里程"}
            )
            accepted = (time.perf_counter() - started) * 1000
            await worker.run(await asyncio.to_thread(worker.store.claim, trip))
            result = await asyncio.to_thread(worker.store.get, trip, task["task_id"])
            assert result["status"] == "succeeded", result["reason"]
            assert result["metrics"]["tools"] == 1
            samples.append(accepted)

    for _ in range(4):
        await roundtrip()
    results = [[], []]
    # Alternate ABBA blocks to reduce drift from warm caches and temperature.
    for active in [0, 1, 1, 0]:
        if active:
            enabled.set()
            task = asyncio.create_task(load())
        try:
            for _ in range(50):
                results[active].append(await roundtrip())
        finally:
            if active:
                enabled.clear()
                await task

    def p95(values):
        return round(statistics.quantiles(values, n=100, method="inclusive")[94], 2)

    base, busy = [p95([x[0] for x in group]) for group in results]
    print(
        json.dumps(
            {
                "provider": probe.provider,
                "engine": cabin.tts.active_offline_model_dir,
                "rounds_per_group": 100,
                "base_ms": base,
                "loaded_ms": busy,
                "delta_percent": round(100 * (busy / base - 1), 2),
                "jobs": len(samples),
                "accept_ms": p95(samples),
                "max_interrupt_ms": round(
                    max(x[1] for group in results for x in group), 3
                ),
            }
        )
    )
    assert busy <= 1.1 * base and p95(samples) <= 300
