"""Keep authentication, static files and the power controls available in standby."""
import asyncio
import logging
from typing import Literal

from fastapi import Request
from fastapi.responses import JSONResponse

from .auth import access_password_enabled


class CabinPower:
    def __init__(self, cabin):
        self.cabin = cabin
        self.state = "running"
        self.task: asyncio.Task | None = None
        self.requests: set[asyncio.Task] = set()
        self.error = ""

    async def status(self):
        return JSONResponse({"state": self.state, "detail": self.error}, headers={"Cache-Control": "no-store"})

    async def control(self, request: Request, action: Literal["startup", "shutdown"]):
        local = (
            request.client and request.client.host in {"127.0.0.1", "::1"}
            and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
            and not any(name in request.headers for name in ("forwarded", "x-forwarded-for"))
        )
        # AccessGateMiddleware validates the session when a password is configured.
        if not local and not access_password_enabled():
            return JSONResponse({"detail": "远程启停需先配置访问密码并登录"}, status_code=403)
        if (request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"
                or request.headers.get("x-trailmate-confirm") != action):
            return JSONResponse({"detail": "请从主控同源页面确认操作"}, status_code=403)

        starting = action == "startup"
        target = "running" if starting else "stopped"
        pending = "starting" if starting else "stopping"
        if self.state == target or self.state == pending:
            return JSONResponse({"ok": True, "state": self.state})
        if self.state in {"starting", "stopping"}:
            return JSONResponse({"detail": "座舱正在切换状态，请稍候"}, status_code=409)
        self.state = pending
        self.error = ""
        self.task = asyncio.create_task(self._transition(starting))
        return JSONResponse({"ok": True, "state": pending}, status_code=202)

    async def _transition(self, starting: bool):
        try:
            if starting:
                await self.cabin.startup()
                self.state = "running"
                return
            try:
                await asyncio.wait_for(self.cabin.broadcast({"type": "system_shutdown"}), 1)
            except TimeoutError:
                pass
            await asyncio.gather(*(
                asyncio.wait_for(ws.close(code=4403), 1) for ws in list(self.cabin.clients)
            ), return_exceptions=True)
            # Let in-flight writes finish before releasing cameras and model processes.
            if self.requests:
                _, pending = await asyncio.wait(list(self.requests), timeout=3)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            await self.cabin.shutdown()
        except Exception:
            logging.exception("Cabin power transition failed")
            self.error = "启动失败，请重试" if starting else "停机异常，请检查主控日志"
            if starting:
                await self.cabin.shutdown()
        finally:
            if self.state != "running":
                self.state = "stopped"


class StandbyGate:
    def __init__(self, app, power: CabinPower):
        self.app = app
        self.power = power

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (scope["type"] != "http" or not path.startswith("/api/")
                or path.startswith(("/api/auth/", "/api/system/"))):
            return await self.app(scope, receive, send)
        if self.power.state != "running":
            response = JSONResponse({"detail": "座舱未运行"}, status_code=503)
            return await response(scope, receive, send)
        task = asyncio.current_task()
        self.power.requests.add(task)
        try:
            await self.app(scope, receive, send)
        finally:
            self.power.requests.discard(task)
