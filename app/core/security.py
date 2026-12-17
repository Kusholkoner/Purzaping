"""Authentication (local signed tokens, Supabase JWT, admin key), rate limiting, logging."""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass

import httpx
from fastapi import Depends, Header, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.errors import AppError

DEV_USER_ID = "00000000-0000-0000-0000-000000000001"


@dataclass
class User:
    id: str
    email: str | None = None
    role: str = "buyer"


_cache: dict[str, tuple[float, User]] = {}
_DEV_FALLBACK_SECRET = secrets.token_hex(32)


def _signing_secret(s: Settings) -> str:
    if s.auth_secret:
        return s.auth_secret
    if s.admin_api_key and s.admin_api_key != "change-me-long-random":
        return s.admin_api_key
    if s.app_env == "prod":
        raise AppError("misconfigured", "AUTH_SECRET must be configured in production.", 500)
    return _DEV_FALLBACK_SECRET


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    try:
        alg, salt_b64, dk_b64 = stored.split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001
        return False


def create_local_token(user_id: str, email: str | None, role: str, s: Settings, ttl_s: int = 7 * 86400) -> str:
    payload = {"sub": user_id, "email": email, "role": role, "exp": int(time.time()) + ttl_s}
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_secret(s).encode("utf-8"), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"pf1.{raw}.{sig}"


def verify_local_token(token: str, s: Settings) -> User | None:
    try:
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "pf1":
            return None
        _, raw, sig = parts
        expected = hmac.new(_signing_secret(s).encode("utf-8"), raw.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return None
        pad = "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(raw + pad).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return User(id=str(payload["sub"]), email=payload.get("email"), role=payload.get("role") or "buyer")
    except Exception:  # noqa: BLE001
        return None


async def get_current_user(authorization: str | None = Header(None), x_dev_user: str | None = Header(None),
                           s: Settings = Depends(get_settings)) -> User:
    if s.auth_mode == "disabled":
        if s.app_env == "prod":
            raise AppError("misconfigured", "Auth is disabled in production.", 500)
        return User(id=x_dev_user or DEV_USER_ID, role="admin")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError("unauthenticated", "Missing bearer token.", 401)
    token = authorization.split(" ", 1)[1].strip()
    if s.auth_mode == "local":
        u = verify_local_token(token, s)
        if not u:
            raise AppError("unauthenticated", "Invalid or expired token.", 401)
        return u
    hit = _cache.get(token)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(f"{s.supabase_url}/auth/v1/user",
                            headers={"Authorization": f"Bearer {token}", "apikey": s.supabase_service_key})
    except httpx.TransportError as exc:
        raise AppError("auth_unavailable", "Authentication service unreachable.", 503) from exc
    if r.status_code != 200:
        raise AppError("unauthenticated", "Invalid or expired token.", 401)
    j = r.json()
    role = (j.get("user_metadata") or {}).get("role") or "buyer"
    user = User(id=j["id"], email=j.get("email"), role=role)
    _cache[token] = (time.time() + 60, user)
    if len(_cache) > 2000:
        _cache.clear()
    return user


def require_roles(*allowed: str):
    async def _dep(user: User = Depends(get_current_user), x_admin_key: str | None = Header(None),
                   s: Settings = Depends(get_settings)) -> User:
        if s.auth_mode == "disabled" or user.role == "admin":
            return user
        if x_admin_key and s.admin_api_key and hmac.compare_digest(x_admin_key, s.admin_api_key):
            return user
        if user.role not in allowed:
            raise AppError("forbidden", f"This endpoint requires role: {', '.join(allowed)}.", 403)
        return user
    return _dep


async def require_admin(x_admin_key: str | None = Header(None), s: Settings = Depends(get_settings)) -> str:
    if not s.admin_api_key or not x_admin_key or not hmac.compare_digest(x_admin_key, s.admin_api_key):
        raise AppError("forbidden", "Admin key required.", 403)
    return "admin"


_EXEMPT_PREFIXES = ("/api/v1/webhooks", "/api/v1/twilio/webhook")
_EXEMPT_PATHS = ("/health", "/docs", "/openapi.json")

class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-client sliding window (in-memory: use Redis/gateway limits when running >1 instance)."""

    def __init__(self, app, per_min: int):
        super().__init__(app)
        self.per_min, self.hits = per_min, defaultdict(deque)


    async def dispatch(self, request: Request, call_next):
        p = request.url.path
        if self.per_min <= 0 or p.startswith(_EXEMPT_PREFIXES) or p in _EXEMPT_PATHS:
            return await call_next(request)

        ip = request.client.host if request.client else "anon"
        key = f"{ip}:{request.headers.get('authorization', '')[-24:]}"
        now = time.time()

        # Evict stale keys so memory cannot grow forever
        if len(self.hits) > 5000:
            for k in [k for k, dq in self.hits.items() if not dq or dq[-1] < now - 60]:
                del self.hits[k]

        q = self.hits[key]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= self.per_min:
            return JSONResponse(status_code=429, headers={"Retry-After": "30"},
                                content={"status": "error",
                                         "error": {"code": "rate_limited", "message": "Too many requests."}})
        q.append(now)
        return await call_next(request)


_REDACT = re.compile(r"(?i)(bearer\s+|api[_-]?key[=:]\s*|token[=:]\s*|secret[=:]\s*)[A-Za-z0-9._\-]{8,}")


class RedactFilter(logging.Filter):
    def filter(self, record):
        record.msg = _REDACT.sub(r"\1[REDACTED]", str(record.getMessage()))
        record.args = ()
        return True


def setup_logging():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for h in logging.getLogger().handlers:
        h.addFilter(RedactFilter())
    logging.getLogger("httpx").setLevel(logging.WARNING)   # httpx logs full URLs


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        resp = await call_next(request)
        resp.headers["X-Request-ID"] = rid
        return resp
