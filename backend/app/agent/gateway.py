"""One loopback MCP server per leased job. No mounted public routes or cabin controls."""

import asyncio
import secrets
import socket
from contextlib import asynccontextmanager, nullcontext

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.responses import Response

from .ledger import digest, encode


class InternalServer(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


@asynccontextmanager
async def evidence_gateway(service, job, packet):
    snapshot = packet["request"]["evidence"]
    token = secrets.token_urlsafe(32)
    remaining = packet["budget"][1]
    mcp = MCPServer("trailmate-trip-snapshot")

    @mcp.tool()
    async def read_evidence(ref: str) -> str:
        """按资料编号读取当前旅程授权的只读资料。"""
        nonlocal remaining
        if (
            ref not in snapshot
            or remaining <= 0
            or service.host.active_trip_id != job["trip_id"]
        ):
            raise ValueError("UNAVAILABLE")
        remaining -= 1
        await asyncio.to_thread(service.store.heartbeat, job)
        return encode(snapshot[ref])

    app = mcp.streamable_http_app(
        stateless_http=True, json_response=True, max_request_body_size=16384
    )

    async def guard(scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not secrets.compare_digest(auth, ("Bearer " + token).encode()):
                return await Response(status_code=403)(scope, receive, send)
        await app(scope, receive, send)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(
            guard,
            host="127.0.0.1",
            port=port,
            log_config=None,
            proxy_headers=False,
            access_log=False,
            ws="none",
            lifespan="on",
            timeout_graceful_shutdown=1,
        )
        server = InternalServer(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(4):
                while not server.started:
                    if task.done():
                        raise OSError("MCP_UNAVAILABLE")
                    await asyncio.sleep(0.01)
            # Checkpoints contain only references and content fingerprints.
            request = dict(
                packet["request"], evidence={k: digest(v) for k, v in snapshot.items()}
            )
            yield dict(
                packet,
                request=request,
                mcp={
                    "transport": "streamable_http",
                    "url": f"http://127.0.0.1:{port}/mcp",
                    "headers": {"Authorization": "Bearer " + token},
                },
            )
        finally:
            server.should_exit = True
            await asyncio.gather(task, return_exceptions=True)
