"""
公网访问密码闸门（可选，默认关闭）。

- 通过环境变量 / .env 配置 `ACCESS_PASSWORD` 即可开启：所有 `/api/*` 接口与 `/ws/hud` 实时总线
  都要求先输入访问密码换取 HttpOnly 会话 Cookie；密码留空时完全放行（本地开发 / 车载局域网免登录）。
- 登录只需要输入一个密码，无用户名；会话有效期默认 7 天（`ACCESS_SESSION_HOURS` 可调）。
- 会话令牌使用 HMAC-SHA256 签名，签名密钥由「本机持久化随机密钥 + 当前访问密码」派生：
  修改 `ACCESS_PASSWORD` 后所有旧会话立即失效；重启服务不会把已登录设备踢下线。
- 登录接口内置按来源 IP 的失败次数限流，防止公网暴力穷举。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .config import settings

ACCESS_COOKIE_NAME = "tc_access"
MAX_LOGIN_FAILURES = 8
LOGIN_FAILURE_WINDOW_SEC = 600
_OPEN_API_PATHS = frozenset({"/api/auth/status", "/api/auth/login", "/api/auth/logout"})

_lock = threading.Lock()
_failures: dict[str, deque[float]] = defaultdict(deque)
_secret_cache: dict[str, bytes] = {}


def access_password_enabled() -> bool:
    return bool((settings.access_password or "").strip())


def _session_secret() -> bytes:
    """读取（或首次生成）持久化会话随机密钥，存放于 data/trips/.access_session_secret。"""
    path = settings.trips_dir / ".access_session_secret"
    try:
        if path.is_file():
            raw = path.read_text(encoding="utf-8").strip()
            if raw:
                return raw.encode("utf-8")
    except OSError:
        pass
    fresh = secrets.token_hex(32)
    try:
        path.write_text(fresh, encoding="utf-8")
    except OSError:
        # 极端只读场景下降级为进程内随机密钥（重启后需重新登录）
        pass
    return fresh.encode("utf-8")


def _signing_key() -> bytes:
    """签名密钥 = HMAC(持久化随机密钥, 当前访问密码)：改密码即刻作废旧会话。"""
    secret = _session_secret()
    pwd = (settings.access_password or "").strip().encode("utf-8")
    cache_key = hashlib.sha256(secret + b"\0" + pwd).hexdigest()
    with _lock:
        cached = _secret_cache.get("key")
        if cached is not None and _secret_cache.get("id") == cache_key.encode():
            return cached
    # 保留原签名域，升级后已登录的平板仍可使用现有会话。
    derived = hmac.new(secret, b"tibetcopilot-access\0" + pwd, hashlib.sha256).digest()
    with _lock:
        _secret_cache["id"] = cache_key.encode()
        _secret_cache["key"] = derived
    return derived


def _session_ttl_sec() -> int:
    try:
        hours = float(settings.access_session_hours)
    except (TypeError, ValueError):
        hours = 168.0
    return max(300, int(hours * 3600))


def issue_session_token() -> str:
    exp = int(time.time()) + _session_ttl_sec()
    payload = f"{exp}.{secrets.token_hex(8)}".encode("utf-8")
    body = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_session_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    body, _, sig = token.partition(".")
    if not body or not sig:
        return False
    expected = hmac.new(_signing_key(), body.encode("ascii", "ignore"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        padded = body + "=" * (-len(body) % 4)
        exp_raw, _, _nonce = base64.urlsafe_b64decode(padded).decode("utf-8").partition(".")
        return int(exp_raw) >= int(time.time())
    except Exception:
        return False


def _cookies_from_scope(scope: dict[str, Any]) -> dict[str, str]:
    for key, value in scope.get("headers") or []:
        if key.lower() == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:
                return {}
            return {name: morsel.value for name, morsel in jar.items()}
    return {}


def is_scope_authorized(scope: dict[str, Any]) -> bool:
    if not access_password_enabled():
        return True
    cookies = _cookies_from_scope(scope)
    return verify_session_token(cookies.get(ACCESS_COOKIE_NAME))


def is_request_authorized(request: Request) -> bool:
    return is_scope_authorized(request.scope)


def is_ws_authorized(ws: Any) -> bool:
    return is_scope_authorized(ws.scope)


class AccessGateMiddleware:
    """纯 ASGI 中间件：只拦截未登录的 /api/* 请求（静态资源与首页照常放行，以便前端弹出登录闸门）。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and access_password_enabled():
            path = scope.get("path", "")
            method = str(scope.get("method", "GET")).upper()
            if (
                method != "OPTIONS"
                and path.startswith("/api/")
                and path not in _OPEN_API_PATHS
                and not is_scope_authorized(scope)
            ):
                resp = JSONResponse(
                    status_code=401,
                    content={"ok": False, "auth_required": True, "detail": "请先输入访问密码登录"},
                )
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# 认证接口：/api/auth/status | /api/auth/login | /api/auth/logout
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/auth", tags=["auth"])


class AccessLoginPayload(BaseModel):
    password: str = ""


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-real-ip") or "").strip()
    if forwarded:
        return forwarded
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _prune_failures(ip: str, now: float) -> deque[float]:
    q = _failures[ip]
    while q and now - q[0] > LOGIN_FAILURE_WINDOW_SEC:
        q.popleft()
    return q


@router.get("/status")
async def auth_status(request: Request) -> dict[str, Any]:
    enabled = access_password_enabled()
    return {
        "ok": True,
        "enabled": enabled,
        "authenticated": (not enabled) or is_request_authorized(request),
        "session_hours": round(_session_ttl_sec() / 3600.0, 1),
    }


@router.post("/login")
async def auth_login(payload: AccessLoginPayload, request: Request) -> JSONResponse:
    if not access_password_enabled():
        return JSONResponse({"ok": True, "enabled": False, "authenticated": True})

    ip = _client_ip(request)
    now = time.time()
    with _lock:
        recent = _prune_failures(ip, now)
        if len(recent) >= MAX_LOGIN_FAILURES:
            retry_after = max(1, int(LOGIN_FAILURE_WINDOW_SEC - (now - recent[0])))
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "detail": f"密码错误次数过多，请约 {max(1, retry_after // 60)} 分钟后再试",
                },
            )

    expected = (settings.access_password or "").strip()
    supplied = payload.password or ""
    ok = False
    if supplied and len(supplied) <= 512:
        ok = hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))

    if not ok:
        with _lock:
            _prune_failures(ip, now).append(now)
        return JSONResponse(status_code=401, content={"ok": False, "detail": "访问密码不正确"})

    with _lock:
        _failures.pop(ip, None)
    resp = JSONResponse({"ok": True, "enabled": True, "authenticated": True})
    resp.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=issue_session_token(),
        max_age=_session_ttl_sec(),
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@router.post("/logout")
async def auth_logout() -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    return resp