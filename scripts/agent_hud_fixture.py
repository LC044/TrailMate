"""Local-only, disposable HUD integration host without physical microphones or cameras."""

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.config import Settings, settings


def run(root):
    trips = root / "trips"
    trips.mkdir()
    Settings.db_path = property(lambda _: root / "fixture.db")
    Settings.trips_dir = property(lambda _: trips)
    settings.run_mode = "mock_g318"
    settings.amap_web_key = ""
    settings.slow_agent_mode = "active"
    settings.slow_agent_allow_cloud = False
    settings.slow_agent_allow_exec = False
    settings.slow_agent_tasks = "guide_analysis,route_plan,daily_review,artifact_job"
    settings.ollama_text_model = "qwen3.5:4b"

    from app.main import agent_service, app, orchestrator, power

    agent_service.directory = root / "worker"
    agent_service.reports.root = agent_service.directory / "reports"
    orchestrator.trip_manager.update_trip_profile(
        orchestrator.active_trip_id,
        {"custom_guide_doc": "甲地到乙地驾驶187分钟。\n\n乙地到丙地驾驶316分钟。"},
    )
    orchestrator._refresh_trip_profile_cache()

    @asynccontextmanager
    async def demo(_):
        if "--demo-road-times" in sys.argv:
            # Four synthetic waypoints, no external map or real driver input.
            from app.agent.planning import RoadTimes

            async def fixture_legs(self, nodes, pairs):
                return {
                    pair: {
                        "minutes": 77,
                        "meters": 78000,
                        "source": "仿真车程",
                        "at": self.clock(),
                    }
                    for pair in pairs
                }

            RoadTimes.fetch = fixture_legs
            await orchestrator.trip_manager.apply_dynamic_itinerary(
                orchestrator.active_trip_id,
                [
                    {"name": n, "lat": 30 + i, "lng": 104 + i}
                    for i, n in enumerate("甲乙丙丁")
                ],
            )
            orchestrator._refresh_trip_profile_cache()
        power.state = "running"
        orchestrator.fast_brain.network_tier = "L3"
        orchestrator.trailmate_status = "idle"
        agent_service.start()
        try:
            yield
        finally:
            await agent_service.stop()

    app.router.lifespan_context = demo
    uvicorn.run(app, host="127.0.0.1", port=18974, access_log=False)


if __name__ == "__main__":
    with TemporaryDirectory(
        prefix="trailmate-private-hud-", ignore_cleanup_errors=True
    ) as tmp:
        run(Path(tmp))
