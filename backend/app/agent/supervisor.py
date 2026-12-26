"""One isolated inference process per lease. All data crosses private pipes."""

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from urllib.parse import urlsplit

from ..config import ROOT_DIR
from ..llm_usage import record_agent_attempt
from .approval_sync import reconcile
from .gateway import evidence_gateway
from .guides import citations, documents, paragraphs
from .ledger import Conflict, Ledger, Missing, digest, encode
from .lookup import run_lookup
from .planning import RoadTimes, evaluate, unresolved_conditions
from .reports import REPORTS, Reports
from .retention import collect
from .review import GOALS, Reviews
from .schedule import advance, assess

logger = logging.getLogger(__name__)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
PRIVATE_TEXT = re.compile(
    r"(?i)sk-[\w-]{12,}|1[3-9]\d{9}|\d{1,3}\.\d{5,}|(?:api[_ -]?key|bearer|password)\s*[:= ]"
    r"|身份证|密码|密钥|病历|用药|血压|银行卡|家庭住址|声纹|原始录音|[\w.+-]+@[\w.-]+\.\w+"
)


def sensitive(value):
    if isinstance(value, dict):
        return any(sensitive(v) for v in value.values())
    if isinstance(value, list):
        return any(sensitive(v) for v in value)
    return bool(PRIVATE_TEXT.search(str(value)))


WORKER = ROOT_DIR / "agent_worker"
PYTHON = WORKER / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
BUDGET = {
    "quick_lookup": (0, 2, 0, 0, 8),
    "route_plan": (8, 20, 3000, 48000, 180),
    "guide_analysis": (8, 16, 2000, 48000, 180),
    "memory_review": (2, 4, 1000, 10000, 45),
    "topic_plan": (2, 4, 600, 6000, 30),
    "commitment_review": (2, 4, 600, 6000, 30),
    "daily_review": (4, 12, 2400, 32000, 120),
    "artifact_job": (4, 10, 1200, 16000, 300),
}


class Supervisor:
    def __init__(self, cabin, settings, directory=None):
        self.host = cabin
        self.settings = settings
        self.store = Ledger(
            settings.db_path, lease_sec=max(6, settings.slow_agent_lease_sec)
        )
        self.reviews = Reviews(self.store)
        self.next_scan = 0
        self.next_sync = 0
        self.resume_after = 0
        self.notice_key = None
        self.workspace_bytes = 0
        self.directory = directory or ROOT_DIR / "data" / "agent"
        self.reports = Reports(self)
        self.task = None
        self.notifier = None
        self.lookup_task = None
        self.lookup_ready = asyncio.Event()
        self.refreshes = set()
        self.last_error = None
        self.shadow_result = None

    @property
    def kinds(self):
        return {
            s.strip() for s in self.settings.slow_agent_tasks.split(",")
        } & BUDGET.keys()

    @property
    def enabled(self):
        return self.settings.slow_agent_mode == "active"

    async def notice(self):
        trip = self.host.active_trip_id
        try:
            item = await asyncio.wait_for(
                asyncio.to_thread(self.store.pending_notice, trip), 0.05
            )
        except (sqlite3.Error, TimeoutError):
            return None
        if (
            not item
            or self.host.active_trip_id != trip
            or item["kind"] not in self.kinds
        ):
            return None

        self.notice_key = (trip, item["task_id"], item["revision"])

        async def save():
            try:
                await asyncio.to_thread(
                    self.store.notice_heard, trip, item["task_id"], item["revision"]
                )
            except sqlite3.Error as exc:
                self.last_error = type(exc).__name__

        def heard():
            task = asyncio.create_task(save())
            self.refreshes.add(task)
            task.add_done_callback(self.refreshes.discard)

        if item["kind"] == "quick_lookup":
            return json.loads(item["payload"])["summary"], heard
        label = {
            "route_plan": "行程方案",
            "guide_analysis": "攻略分析",
            "daily_review": "今日回顾",
            "artifact_job": "旅行报告",
        }[item["kind"]]
        suffix = {
            "waiting_approval": "已整理好，停车后再确认。",
            "partial": "已整理了一部分，还有资料没核实。",
            "succeeded": "已整理好，详情在旅程手账里。",
        }[item["status"]]
        return label + suffix, heard

    async def notice_current(self):
        trip = self.host.active_trip_id
        try:
            item = await asyncio.wait_for(
                asyncio.to_thread(self.store.pending_notice, trip), 0.05
            )
        except (sqlite3.Error, TimeoutError):
            return False
        return bool(
            self.enabled
            and item
            and self.host.active_trip_id == trip
            and self.notice_key == (trip, item["task_id"], item["revision"])
        )

    def start(self):
        if self.enabled and not self.task:
            self.host.gatekeeper.agent_notice = self.notice
            self.task = asyncio.create_task(self.poll())
            self.notifier = asyncio.create_task(self.notify())
            if "quick_lookup" in self.kinds:
                self.lookup_task = asyncio.create_task(self.lookup_loop())

        elif self.settings.slow_agent_mode == "shadow" and not self.task:
            self.task = asyncio.create_task(self.shadow())

    async def lookup_loop(self):
        # This lane uses only CPU and read-only providers. Never queue behind an Agent.
        while self.enabled:
            self.lookup_ready.clear()
            try:
                job = await asyncio.to_thread(
                    self.store.claim, self.host.active_trip_id, {"quick_lookup"}
                )
                if job:
                    await self.run(job)
                    continue
            except (Conflict, Missing, sqlite3.Error):
                pass
            try:
                await asyncio.wait_for(self.lookup_ready.wait(), 1)
            except TimeoutError:
                pass

    async def shadow(self):
        self.shadow_result = "running"
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                str(PYTHON),
                "-I",
                "-X",
                "utf8",
                str(WORKER / "runner.py"),
                "--shadow",
                cwd=WORKER,
                env=self.environment(),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            code = await asyncio.wait_for(proc.wait(), 45)
            self.shadow_result = "passed" if code == 0 else "failed"
        except (TimeoutError, OSError) as exc:
            self.last_error = type(exc).__name__
            self.shadow_result = "failed"
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    async def stop(self):
        if self.notifier:
            self.host.gatekeeper.agent_notice = None
        if self.task:
            tasks = [t for t in (self.task, self.notifier, self.lookup_task) if t]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.notifier = None
            self.task = None
        for task in self.refreshes:
            task.cancel()
        await asyncio.gather(*self.refreshes, return_exceptions=True)

    async def refresh_route(self, trip):
        if trip != self.host.active_trip_id:
            return
        self.host._refresh_trip_profile_cache()
        engine = self.host.gatekeeper.cognition
        if engine:
            engine.planner.valid_until = 0
            engine.planner.options = []
            engine.planner.voice_offer = None
        self.host._sync_blackboard()
        await self.host.broadcast(self.host.build_hud_state())
        if self.host.fast_brain.network_tier == "L1":
            await self.host.trip_manager.compute_and_cache_driving_route(
                trip, force=True
            )
            if trip == self.host.active_trip_id:
                self.host._refresh_trip_profile_cache()
                await self.host.broadcast(self.host.build_hud_state())

    async def notify(self):
        cursors = {}
        while True:
            try:
                trip = self.host.active_trip_id
                if trip not in cursors:
                    cursors[trip] = (
                        await asyncio.to_thread(self.store.listing, trip, None, 1)
                    )["seq"]
                for event in await asyncio.to_thread(
                    self.store.events, trip, cursors[trip]
                ):
                    if trip != self.host.active_trip_id:
                        break
                    kind = (
                        "agent_proposal_ready"
                        if event["state"] == "waiting_approval"
                        else "agent_task_changed"
                    )
                    if event["state"] == "artifact_ready":
                        kind = "agent_artifact_ready"
                    if event["state"] == "applying":
                        task = asyncio.create_task(self.refresh_route(trip))
                        self.refreshes.add(task)
                        task.add_done_callback(self.refreshes.discard)
                    await self.host.broadcast(dict(type=kind, **event))
                    cursors[trip] = event["event_seq"]
            except Exception as exc:  # noqa: BLE001 - isolate each scheduler iteration
                self.last_error = type(exc).__name__
            await asyncio.sleep(0.75)

    def busy(self):
        return (
            self.host.gatekeeper.input_busy() or self.host.gatekeeper.cognition_busy()
        )

    async def poll(self):
        while True:
            try:
                if self.busy():
                    self.resume_after = time.monotonic() + 5
                foreground = time.monotonic() < self.resume_after
                if self.enabled and (
                    not foreground
                    or self.settings.slow_agent_allow_cloud
                    and self.remote_available()
                ):
                    if not foreground and time.monotonic() >= self.next_scan:
                        self.next_scan = time.monotonic() + 20
                        self.workspace_bytes = await asyncio.to_thread(collect, self)
                        if (
                            not self.host.blackboard.quiet_remaining_min
                            and self.host.blackboard.cognitive_load != "high"
                        ):
                            bb = self.host.blackboard
                            trip = self.host.active_trip_id
                            parked = bb.speed_kmh < 2 and not bb.gps_unavailable
                            await asyncio.to_thread(
                                advance,
                                self.store,
                                trip,
                                bb.trip_day,
                                bb.local_time_str,
                                parked,
                            )
                            if (
                                "route_plan" in self.kinds
                                and trip == self.host.active_trip_id
                            ):
                                engine = self.host.gatekeeper.cognition
                                stops = engine.planner.view(bb) if engine else []
                                delay = max((x["delay"] or 0 for x in stops), default=0)
                                warning = bool(
                                    re.search(
                                        "暴雪|冰雹|大雾|暴雨|大雨|[89]级",
                                        bb.prefetched_brief or "",
                                    )
                                )
                                await asyncio.to_thread(
                                    assess,
                                    self.store,
                                    trip,
                                    bb.trip_day,
                                    parked,
                                    bb.is_cruise_mode,
                                    delay,
                                    warning,
                                )
                            await asyncio.to_thread(
                                self.reviews.scan, self.host.active_trip_id, self.kinds
                            )
                    if (
                        self.workspace_bytes
                        >= self.settings.slow_agent_workspace_quota_mb * 1024 * 1024
                    ):
                        self.last_error = "WORKSPACE_FULL"
                        await asyncio.sleep(5)
                        continue
                    job = await asyncio.to_thread(
                        self.store.claim,
                        self.host.active_trip_id,
                        self.kinds - {"quick_lookup"},
                        cloud_only=foreground,
                    )
                    if job:
                        await self.run(job)
                    elif (
                        not foreground
                        and PYTHON.exists()
                        and time.monotonic() >= self.next_sync
                    ):
                        self.next_sync = time.monotonic() + 10
                        await reconcile(self, PYTHON, WORKER)
            except (Missing, Conflict):
                pass
            except Exception as exc:  # noqa: BLE001 - isolate each scheduler iteration
                self.last_error = type(exc).__name__
                logger.warning("Agent scheduler: %s", self.last_error)
            await asyncio.sleep(1)

    def snapshot(self, job):
        trip = job["trip_id"]
        data = json.loads(job["input"])
        if job["kind"] in GOALS:
            return {
                "kind": job["kind"],
                "goal": data["goal"],
                "evidence": self.reviews.snapshot(job),
            }
        profile = self.host.trip_manager.get_trip_profile(trip)
        mode = profile["route_mode"]
        nodes = profile.get("custom_milestones") or []
        if mode == "cruise":
            nodes = []
        elif mode != "custom":
            with self.store.db(False) as db:
                nodes = db.execute(
                    "SELECT name,visited_at FROM milestones ORDER BY route_order"
                ).fetchall()
        route = [
            {
                "id": f"node-{i}",
                "name": n["name"],
                "visited": bool(dict(n).get("visited_at")),
            }
            for i, n in enumerate(nodes)
        ]
        evidence = {"itinerary": {"mode": mode, "nodes": route}}
        if job["source"] == "reassessment":
            with self.store.db(False) as db:
                wishes = [
                    r[0]
                    for r in db.execute(
                        """SELECT c.condition FROM agent_sources s
                    JOIN agent_commitments c ON c.origin_id=s.evidence_id
                    JOIN agent_trip_state a USING(trip_id,epoch)
                    WHERE s.task_id=? AND c.trip_id=? AND c.kind='wish' AND c.state='confirmed'
                    AND a.review_enabled=1 ORDER BY c.id""",
                        (job["task_id"], trip),
                    )
                ]
                if wishes:
                    evidence["confirmed_wishes"] = wishes
        if data.get("guides"):
            evidence = documents(data["guides"], data["goal"])
        elif job["kind"] == "guide_analysis" or "guide" in data.get("source_refs", []):
            source = profile.get("custom_guide_doc")
            if source is None:
                source = self.host.trip_manager.retrieve_guide_snippets(
                    trip, data["goal"], max_chars=6000
                )
            evidence.update(paragraphs(source, data["goal"]))
        return {
            "kind": job["kind"],
            "goal": data["goal"],
            "constraints": {
                k: v
                for k, v in data.get("constraints", {}).items()
                if k != "itinerary_version"
            },
            "evidence": evidence,
        }

    def remote_available(self):
        if self.host.fast_brain.network_tier != "L1":
            return False
        resolve = getattr(self.host.llm_router, "resolve_cloud_endpoint", None)
        ep = resolve and resolve("background", "L1")
        return bool(ep and urlsplit(ep.base_url).hostname not in LOCAL_HOSTS)

    def endpoint(self, job):
        router = self.host.llm_router
        tier = self.host.fast_brain.network_tier
        cloud = (
            self.settings.slow_agent_allow_cloud
            and job["source"] == "user"
            and json.loads(job["input"]).get("allow_cloud") is True
        )
        if tier == "L1" and hasattr(router, "resolve_cloud_endpoint"):
            endpoint = router.resolve_cloud_endpoint("background", "L1")
            if endpoint and urlsplit(endpoint.base_url).hostname in LOCAL_HOSTS:
                return endpoint, False
            if endpoint and cloud:
                return endpoint, True
        endpoint = router.resolve_local_endpoint("background")
        if urlsplit(endpoint.base_url).hostname not in LOCAL_HOSTS:
            return None, False
        return endpoint, False

    async def run(self, job):
        if job["kind"] == "quick_lookup":
            return await run_lookup(self, job)
        start = time.monotonic()

        async def finish(status, reason="", **kwargs):
            self.last_error = reason or None
            await asyncio.to_thread(self.store.finish, job, status, reason, **kwargs)

        async def fallback(request, code):
            if job["kind"] in GOALS:
                return await finish(
                    "waiting_network" if job["attempt"] < 3 else "failed", code
                )
            evidence = request["evidence"]
            if job["kind"] == "guide_analysis":
                refs = [k for k in evidence if k.startswith("guide-")]
                summary = (
                    f"已在本地找到 {len(refs)} 段相关攻略。可展开下方依据核对原文。"
                )
            else:
                refs = ["itinerary"]
                nodes = [
                    n["name"]
                    for n in evidence["itinerary"]["nodes"]
                    if not n["visited"]
                ]
                summary = (
                    "当前未打卡的节点有 " + " → ".join(nodes[:20])
                    if nodes
                    else "当前没有待核对的路线节点。"
                )
            draft = {
                "summary": summary,
                "refs": refs,
                "missing": ["模型分析暂不可用，仅保留本地资料。"],
            }
            draft["citations"] = citations(draft, evidence)
            return await finish(
                "partial",
                code,
                payload=draft,
                refs=refs,
                metrics={
                    "slot": "local",
                    "tokens": None,
                    "elapsed_ms": int((time.monotonic() - start) * 1000),
                },
            )

        try:
            if job["kind"] in REPORTS:
                task = asyncio.create_task(self.reports.run(job))
                try:
                    async with asyncio.timeout(BUDGET[job["kind"]][-1]):
                        while not task.done():
                            await asyncio.wait(
                                {task}, timeout=min(2, self.store.lease / 3000)
                            )
                            if not task.done():
                                await asyncio.to_thread(
                                    self.store.heartbeat, job, monitoring_report=True
                                )
                        await task
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                return
            request = await asyncio.to_thread(self.snapshot, job)
            if job["kind"] in GOALS and not request["evidence"]:
                return await finish("stale", "EVIDENCE_REVOKED")
            if job["kind"] == "guide_analysis" and not any(
                key.startswith("guide-") for key in request["evidence"]
            ):
                return await finish("waiting_input", "GUIDE_REQUIRED")
            if not PYTHON.exists():
                return await fallback(request, "WORKER_MISSING")
            endpoint, online = self.endpoint(job)
            if not endpoint:
                return await fallback(request, "NO_ENDPOINT")
            if online and sensitive(request):
                return await finish("paused", "PRIVATE_DATA")
            await asyncio.to_thread(self.store.heartbeat, job)
            *budget, seconds = BUDGET[job["kind"]]
            self.directory.mkdir(exist_ok=True, parents=True)
            checkpoint = self.directory / (job["thread_id"] + ".sqlite")
            packet = {
                "request": request,
                "thread_id": job["thread_id"],
                "checkpoint": str(checkpoint),
                "budget": budget,
                "endpoint": {
                    "base_url": endpoint.base_url,
                    "model": endpoint.model,
                    "api_key": endpoint.api_key,
                },
            }
            async with asyncio.timeout(seconds):
                response = await self.invoke(job, packet, online)
            if response.get("error"):
                code = response["error"]
                if (
                    code
                    in {
                        "APITimeoutError",
                        "APIConnectionError",
                        "RateLimitError",
                        "InternalServerError",
                    }
                    and online
                    and job["attempt"] < 3
                ):
                    return await finish("waiting_network", code)
                return await fallback(request, code)
            draft = response["draft"]
            if (
                set(draft["refs"]) - request["evidence"].keys()
                or not draft["summary"].strip()
            ):
                return await finish("failed", "INVALID_DRAFT")
            if digest(request) != digest(await asyncio.to_thread(self.snapshot, job)):
                return await finish("stale", "INPUT_CHANGED")
            metrics = dict(
                response["metrics"],
                elapsed_ms=int((time.monotonic() - start) * 1000),
                slot="background" if online else "offline",
            )
            ready = False
            draft["citations"] = citations(draft, request["evidence"])
            if job["kind"] == "guide_analysis":
                files = json.loads(job["input"]).get("guides", [])
                covered = set()
                for entry in draft["citations"].values():
                    if entry.get("document"):
                        covered.add(entry["document"])
                        entry["name"] = files[entry["document"] - 1]["name"]
                if len(covered) < len(files):
                    draft["missing"].append(
                        "部分攻略尚无核验引用，不能据此确定各版本一致。"
                    )
            if job["kind"] == "guide_analysis" and not draft["citations"]:
                draft["missing"].append("未能核实攻略段落")
            if job["kind"] == "route_plan":
                data = json.loads(job["input"])
                draft["missing"].extend(
                    unresolved_conditions(request["goal"], request["constraints"])
                )
                roads = RoadTimes(
                    self.host.trip_manager.amap_key,
                    lambda: (
                        data.get("allow_maps")
                        and self.host.fast_brain.network_tier == "L1"
                        and self.host.active_trip_id == job["trip_id"]
                    ),
                    self.store.now,
                )
                async with asyncio.timeout(15):
                    ready = await evaluate(
                        self.store, job, draft, request["constraints"], roads
                    )
            status = (
                "partial"
                if draft["missing"] or draft["order"] or not draft["refs"]
                else "succeeded"
            )
            if (
                ready
                and job["source"] == "user"
                and self.settings.slow_agent_mode == "active"
            ):
                status = "waiting_approval"
            projection = None
            if job["kind"] in GOALS and self.settings.slow_agent_mode == "active":
                projection = self.reviews.project(
                    request, self.host.blackboard.current_section
                )
            await finish(
                status,
                payload=draft,
                refs=draft["refs"],
                metrics=metrics,
                project=projection,
                valid_until=draft.get("valid_until"),
            )
        except (Conflict, Missing):
            raise
        except asyncio.CancelledError:
            await finish("queued", "SHUTDOWN")
            raise
        except InterruptedError:
            self.resume_after = time.monotonic() + 5
            await finish("queued", "PREEMPTED")
        except TimeoutError:
            await finish("failed", "TIMEOUT")
        except (OSError, ValueError, KeyError, sqlite3.Error, TypeError) as exc:
            await finish("failed", type(exc).__name__)

    async def enrich(self, job, facts):
        if not PYTHON.exists():
            return "", {}
        endpoint, online = self.endpoint(job)
        if not endpoint:
            return "", {}
        data = json.loads(job["input"])
        evidence = {
            "route": {
                k: facts[k] for k in ("origin", "destination", "day", "simulated")
            },
            "statistics": facts["stats"],
        }
        if not online:
            evidence.update(
                events=facts["events"][:12],
                journal=facts["journal"][:8],
                descriptions=facts["descriptions"][:6],
                commitments=facts["commitments"][:8],
            )
        request = {"kind": job["kind"], "goal": data["goal"], "evidence": evidence}
        if online and sensitive(request):
            return "", {}
        self.directory.mkdir(exist_ok=True, parents=True)
        packet = {
            "request": request,
            "thread_id": job["thread_id"],
            "checkpoint": str(self.directory / (job["thread_id"] + ".sqlite")),
            "budget": BUDGET[job["kind"]][:4],
            "endpoint": {
                "base_url": endpoint.base_url,
                "model": endpoint.model,
                "api_key": endpoint.api_key,
            },
        }
        try:
            async with asyncio.timeout(90):
                response = await self.invoke(job, packet, online)
            if "statistics" not in response.get("draft", {}).get("refs", []):
                return "", {"model_error": response.get("error", "MISSING_STATISTICS")}
            return response["draft"]["summary"], dict(
                response["metrics"], slot="background" if online else "offline"
            )
        except (OSError, ValueError, TimeoutError):
            return "", {}

    async def invoke(self, job, packet, online):
        async with evidence_gateway(self, job, packet) as scoped:
            return await self._process(job, scoped, online)

    @staticmethod
    def environment():
        return {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "PATH",
                "WINDIR",
                "LOCALAPPDATA",
                "USERPROFILE",
                "HOME",
            }
        }

    async def _process(self, job, packet, online):
        env = self.environment()
        proc = await asyncio.create_subprocess_exec(
            str(PYTHON),
            "-I",
            "-X",
            "utf8",
            str(WORKER / "runner.py"),
            cwd=self.directory,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        calls = {}

        async def exchange():
            proc.stdin.write(encode(packet).encode())
            await proc.stdin.drain()
            proc.stdin.close()
            response = {"error": "WORKER_ERROR"}
            while line := await proc.stdout.readline():
                message = json.loads(line)
                if "event" not in message:
                    response = message
                    continue
                event = message["event"]
                ident = message["id"]
                if event == "start":
                    calls[ident] = (time.monotonic(), time.time_ns() // 1_000_000)
                elif event in {"success", "error"} and ident in calls:
                    record_agent_attempt(
                        self.store.path,
                        packet["endpoint"],
                        online,
                        calls.pop(ident),
                        event,
                        message.get("usage"),
                        message.get("error_type"),
                    )
            await proc.wait()
            return response if not proc.returncode else {"error": "WORKER_ERROR"}

        work = asyncio.create_task(exchange())
        try:
            next_beat = time.monotonic()
            while True:
                if (
                    job["trip_id"] != self.host.active_trip_id
                    or not self.enabled
                    or (not online and self.busy())
                    or self.endpoint(job)[1] != online
                ):
                    raise InterruptedError()
                if time.monotonic() >= next_beat:
                    await asyncio.to_thread(self.store.heartbeat, job)
                    next_beat = time.monotonic() + min(1, self.store.lease / 3000)
                if work.done():
                    return work.result()
                await asyncio.wait({work}, timeout=0.15)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await asyncio.gather(work, return_exceptions=True)
            for started in calls.values():
                record_agent_attempt(
                    self.store.path, packet["endpoint"], online, started, "cancelled"
                )
