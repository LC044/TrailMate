import asyncio
import sqlite3
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import ACCESS_COOKIE_NAME, access_password_enabled, verify_session_token
from .approval import Approval
from .ledger import Conflict, Missing, digest, encode
from .planning import anchor, confirmed_days, itinerary, signature
from .retention import collect
from .supervisor import BUDGET, PYTHON


class Privacy(BaseModel, extra="forbid"):
    action: Literal["enable", "disable", "clear"]
    epoch: int = Field(ge=1)
    consent_revision: int = Field(ge=1)


class Prepare(BaseModel, extra="forbid"):
    revision: int = Field(ge=1)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Decision(Prepare):
    decision: Literal["approve", "reject"]
    request_id: str = Field(min_length=1, max_length=128)
    nonce: str | None = Field(None, max_length=128)


async def actor(
    request: Request, x_agent_client: str = Header(min_length=16, max_length=128)
):
    return digest([request.cookies.get(ACCESS_COOKIE_NAME), x_agent_client])


class Guide(BaseModel, extra="forbid"):
    name: str = Field(pattern=r"^[^/\\:\x00-\x1f]+\.(?i:md|txt)$", max_length=120)
    text: str = Field(min_length=1, max_length=240000)


class Submit(BaseModel, extra="forbid"):
    kind: str
    goal: str = Field(min_length=1, max_length=2000)
    constraints: dict = Field(default_factory=dict)
    source_refs: list[str] = Field(default_factory=list, max_length=64)
    allow_cloud: bool = False
    allow_maps: bool = False
    guides: list[Guide] = Field(default_factory=list, max_length=4)


class ReviewChange(BaseModel, extra="forbid"):
    action: Literal["confirm", "correct", "mute", "forget", "complete", "defer"]
    correction: str = Field("", max_length=140)


class Action(BaseModel, extra="forbid"):
    action: Literal["pause", "resume", "cancel", "amend", "retry"]
    expected_revision: int = Field(ge=1)
    request_id: str = Field(min_length=1, max_length=128)
    constraints: dict | None = None
    retain_cloud: bool = False


def agent_router(service):
    async def check_trip(request: Request, x_trip_id: str | None = Header(None)):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            raise HTTPException(403, "CROSS_ORIGIN")
        if request.method != "GET":
            if service.settings.slow_agent_mode != "active":
                raise HTTPException(409, "DISABLED")
            remote = not request.client or request.client.host not in {
                "127.0.0.1",
                "::1",
            }
            if remote and (
                not access_password_enabled()
                or not verify_session_token(request.cookies.get(ACCESS_COOKIE_NAME))
            ):
                raise HTTPException(403, "TRUSTED_OPERATOR_REQUIRED")
        if x_trip_id and unquote(x_trip_id) != service.host.active_trip_id:
            raise HTTPException(409, "TRIP_CHANGED")

    api = APIRouter(prefix="/api/agent", dependencies=[Depends(check_trip)])
    store = service.store
    approval = Approval(service)

    async def call(fn, *args):
        trip = service.host.active_trip_id
        try:
            result = await asyncio.to_thread(fn, trip, *args)
            if trip != service.host.active_trip_id:
                raise Missing()
            return result
        except Missing:
            raise HTTPException(404, "NOT_FOUND")
        except Conflict as exc:
            raise HTTPException(429 if str(exc) == "QUEUE_FULL" else 409, str(exc))
        except ValueError:
            raise HTTPException(422, "INVALID_TASK")
        except sqlite3.Error:
            raise HTTPException(503, "STORAGE_UNAVAILABLE")

    @api.post("/tasks", status_code=202)
    async def submit(
        body: Submit, idempotency_key: str = Header(min_length=1, max_length=128)
    ):
        if (
            not service.enabled
            or body.kind not in service.kinds
            or body.kind in {"topic_plan", "memory_review", "commitment_review"}
        ):
            raise HTTPException(409, "DISABLED")
        data = body.model_dump(exclude={"kind"})
        if body.guides and (
            body.kind != "guide_analysis"
            or any(not g.text.strip() or "\x00" in g.text for g in body.guides)
        ):
            raise HTTPException(422, "INVALID_GUIDE")
        if (
            len(encode(body.model_dump(exclude={"guides"}))) > 12000
            or len(encode(data).encode()) > 1024 * 1024
        ):
            raise HTTPException(413, "INPUT_LIMIT")
        return await call(store.submit, idempotency_key, body.kind, data)

    def options(trip):
        with store.db(False) as db:
            meta, nodes = itinerary(db, trip)
            return {
                "version": signature(meta, nodes),
                "confirmed_days": confirmed_days(db, trip),
                "day": meta["current_day"],
                "stops": [
                    {"id": k, "name": n["name"]}
                    for k, n in list(nodes.items())[anchor(nodes) + 1 :]
                ],
            }

    @api.get("/itinerary")
    async def itinerary_options():
        return await call(options)

    @api.get("/hud")
    async def hud():
        return await call(store.hud) if service.enabled else None

    @api.get("/tasks")
    async def listing(
        before: int | None = None,
        limit: int = Query(30, ge=1, le=100),
        status: str | None = None,
        source: Literal["user", "review", "reassessment"] | None = None,
    ):
        return await call(store.listing, before, limit, status, source)

    @api.get("/tasks/{task}")
    async def detail(task: str):
        return await call(store.get, task)

    @api.post("/tasks/{task}/actions")
    async def action(task: str, body: Action):
        if len(encode(body.constraints)) > 8000:
            raise HTTPException(413, "INPUT_LIMIT")
        return await call(
            store.action,
            task,
            body.action,
            body.expected_revision,
            body.request_id,
            body.constraints,
            body.retain_cloud,
        )

    @api.post("/proposals/{proposal}/prepare")
    async def prepare(proposal: str, body: Prepare, operator: str = Depends(actor)):
        return await call(approval.prepare, proposal, body, operator)

    @api.post("/proposals/{proposal}/decision")
    async def decision(proposal: str, body: Decision, operator: str = Depends(actor)):
        return await call(approval.decide, proposal, body, operator)

    @api.get("/artifacts/{ident}")
    async def artifact(ident: str):
        raw = await call(service.reports.download, ident)
        return Response(
            raw,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="TrailMate-report.zip"',
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def cleanup():
        try:
            service.workspace_bytes = await asyncio.to_thread(collect, service)
        except (OSError, sqlite3.Error):
            service.last_error = "CLEANUP_PENDING"

    @api.post("/privacy")
    async def privacy(body: Privacy, x_trip_id: str = Header(min_length=1)):
        result = await call(
            store.privacy, body.action, body.epoch, body.consent_revision
        )
        if hasattr(service.host, "companion"):
            service.host.companion.returns.clear()
            if musing := getattr(service.host.companion, "musing", None):
                musing.reload()
            if relationship := getattr(service.host.companion, "relationship", None):
                relationship.invalidate()
        await cleanup()
        return result

    @api.get("/observations")
    async def observations():
        return await call(service.reviews.list)

    @api.post("/observations/{item}")
    async def edit(item: str, body: ReviewChange):
        result = await call(service.reviews.change, item, body.action, body.correction)
        if hasattr(service.host, "companion"):
            service.host.companion.returns.clear()
        await cleanup()
        return result

    @api.get("/diagnostics")
    async def diagnostics():
        stats = await call(store.diagnostics)
        return dict(
            mode=service.settings.slow_agent_mode,
            kinds=sorted(
                service.kinds - {"topic_plan", "memory_review", "commitment_review"}
            ),
            budgets={
                k: {
                    "model_calls": b[0],
                    "tools": b[1],
                    "output_tokens": b[2],
                    "tokens": b[3],
                    "seconds": b[4],
                }
                for k, b in BUDGET.items()
                if k in service.kinds
            },
            worker_installed=PYTHON.exists(),
            running=bool(service.task and not service.task.done()),
            shadow_result=service.shadow_result,
            last_error=service.last_error,
            cloud=service.settings.slow_agent_allow_cloud,
            workspace_bytes=service.workspace_bytes,
            retention_days=getattr(service.settings, "slow_agent_retention_days", 7),
            sandbox_enabled=service.settings.slow_agent_allow_exec,
            **stats,
        )

    return api
