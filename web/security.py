from __future__ import annotations

import hashlib
import hmac
import time
from collections import deque
from typing import Any
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from bot.config import settings

PLAYER_COOKIE = "dr_player_session"
PLAYER_CSRF_COOKIE = "dr_csrf"
PLAYER_SESSION_TTL_SEC = 86400  # 24h rolling cap (cuts off multi-day Electron bots)
CSRF_HEADER = "x-csrf-token"

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_FETCH_SITES = {"same-origin", "same-site"}

_player_serializer = URLSafeTimedSerializer(settings.web_admin_secret, salt="dragon-realm-player")


def make_player_csrf_token(user_id: int, session_ts: int) -> str:
    """Derive a session-bound HMAC CSRF token tied to (user_id, session_ts)."""
    msg = f"dr-csrf:{int(user_id)}:{int(session_ts)}".encode("utf-8")
    key = settings.web_admin_secret.encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:32]


def dumps_player_session(user_id: int, ts: int | None = None) -> tuple[str, str, int]:
    """Return (signed_session_cookie, csrf_token, issued_ts)."""
    issued_ts = int(ts if ts is not None else time.time())
    session_val = _player_serializer.dumps({"uid": int(user_id), "ts": issued_ts})
    csrf_val = make_player_csrf_token(int(user_id), issued_ts)
    return session_val, csrf_val, issued_ts


def parse_player_session(request: Request, *, max_age: int = PLAYER_SESSION_TTL_SEC) -> tuple[int, int] | None:
    """Validate dr_player_session cookie (both serializer max_age & payload ts) and return (user_id, session_ts)."""
    token = request.cookies.get(PLAYER_COOKIE)
    if not token:
        return None
    try:
        data = _player_serializer.loads(token, max_age=max_age)
        uid = data.get("uid")
        ts = int(data.get("ts") or 0)
        if uid is None:
            return None
        if ts > 0 and (int(time.time()) - ts) > max_age:
            return None
        return int(uid), ts
    except (BadSignature, ValueError, TypeError):
        return None


def verify_player_csrf(request: Request, user_id: int, session_ts: int) -> bool:
    """Verify X-CSRF-Token header matches the session-bound HMAC token."""
    provided = (request.headers.get(CSRF_HEADER) or "").strip()
    if not provided:
        return False
    expected = make_player_csrf_token(user_id, session_ts)
    return hmac.compare_digest(provided, expected)


def _normalize_host(raw: str) -> str:
    host = (raw or "").split(",")[0].strip().lower()
    if host.endswith(":80"):
        return host[:-3]
    if host.endswith(":443"):
        return host[:-4]
    return host


def _expected_request_host(request: Request) -> str:
    fwd_host = request.headers.get("x-forwarded-host")
    if fwd_host:
        return _normalize_host(fwd_host)
    return _normalize_host(request.headers.get("host") or request.url.netloc)


def verify_same_origin(request: Request, *, require_present: bool = True) -> tuple[bool, str]:
    """
    Validate Origin / Referer / Sec-Fetch-Site against the server host.
    Blocks file://, app://, null, chrome-extension://, cross-site origins, and direct script calls.
    """
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ALLOWED_FETCH_SITES:
        return False, f"FORBIDDEN_FETCH_SITE:{sec_fetch_site}"

    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    source_url = origin or referer

    if not source_url:
        if require_present:
            return False, "MISSING_ORIGIN_REFERER"
        return True, "OK"

    if source_url.lower() == "null":
        return False, "NULL_ORIGIN"

    parsed = urlparse(source_url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return False, f"INVALID_SCHEME:{parsed.scheme or 'none'}"

    source_host = _normalize_host(parsed.netloc)
    expected_host = _expected_request_host(request)
    if not source_host or not expected_host or source_host != expected_host:
        return False, f"HOST_MISMATCH:{source_host}!={expected_host}"

    return True, "OK"


def detect_web_source(request: Request) -> str:
    """Classify Web Portal client UA for Harvest Audit telemetry."""
    ua = (request.headers.get("user-agent") or "").lower()
    if "electron/" in ua:
        return "web_electron"
    if any(tok in ua for tok in ("headlesschrome", "puppeteer", "phantomjs")):
        return "web_headless"
    return "web"


def _client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    return request.client.host if request.client else "unknown"


class SlidingWindowRateLimiter:
    """Lightweight in-memory per-key sliding-window rate limiter (burst + sustained)."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, *, limit: int, window_sec: float, now: float | None = None) -> tuple[bool, int]:
        ts = float(now if now is not None else time.monotonic())
        q = self._buckets.get(key)
        if q is None:
            q = deque()
            self._buckets[key] = q
        cutoff = ts - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(window_sec - (ts - q[0]) + 1))
            return False, retry_after
        q.append(ts)
        return True, 0

    def reset(self) -> None:
        self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def reset_rate_limits() -> None:
    rate_limiter.reset()


async def portal_security_middleware(request: Request, call_next: Any) -> Any:
    """
    Global HTTP security layer for Dragon Realm Web Portal & Admin API:
      1. Origin / Referer / Sec-Fetch-Site enforcement (blocks Electron file://, cross-origin, script calls)
      2. Session-bound HMAC X-CSRF-Token verification on authenticated portal mutations
      3. Per-user & per-IP sliding-window rate limiting (anti-spam / anti-snipe / anti-polling)
    """
    path = request.url.path
    method = request.method.upper()

    is_portal_page = path == "/portal"
    is_portal_api = path.startswith("/api/portal/")
    is_admin_api = path.startswith("/admin/api/")
    is_admin_post = path.startswith("/admin/") and method in MUTATING_METHODS

    if is_portal_page and method == "GET":
        resp = await call_next(request)
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self' data: blob:; "
            "script-src 'self' 'unsafe-inline' https://ajax.googleapis.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob: https://cdn.discordapp.com https://media.discordapp.net; "
            "connect-src 'self'; "
            "frame-ancestors 'self';",
        )
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    if not (is_portal_api or is_admin_api or is_admin_post):
        return await call_next(request)

    # 1. Admin mutating endpoints: reject bad Origin/Referer immediately, and require
    #    Origin/Referer unconditionally when an admin session cookie is present.
    if (is_admin_api or is_admin_post) and method in MUTATING_METHODS:
        has_admin_cookie = bool(request.cookies.get("dr_admin_session"))
        ok_origin, reason = verify_same_origin(request, require_present=(is_admin_api and has_admin_cookie))
        if not ok_origin:
            return JSONResponse(
                {"ok": False, "code": "FORBIDDEN_ORIGIN", "error": f"Yêu cầu bị từ chối ({reason})."},
                status_code=403,
            )
        return await call_next(request)

    if not is_portal_api:
        return await call_next(request)

    # 2. Portal API mutating endpoints
    if method in MUTATING_METHODS:
        # Always reject explicitly bad Origin / Referer / Sec-Fetch-Site even before auth check
        ok_present, reason_present = verify_same_origin(request, require_present=False)
        if not ok_present:
            return JSONResponse(
                {"ok": False, "code": "FORBIDDEN_ORIGIN", "error": "Nguồn truy cập không hợp lệ (Origin/Referer bị từ chối)."},
                status_code=403,
            )

        session = parse_player_session(request)
        if session is not None:
            uid, session_ts = session
            # Authenticated mutation: strictly require same-origin AND valid session-bound CSRF token!
            ok_origin, _ = verify_same_origin(request, require_present=True)
            if not ok_origin:
                return JSONResponse(
                    {
                        "ok": False,
                        "code": "FORBIDDEN_ORIGIN",
                        "error": "Thiếu hoặc sai Origin/Referer hợp lệ. Hãy thao tác trực tiếp trên trình duyệt Web Portal!",
                    },
                    status_code=403,
                )

            if not verify_player_csrf(request, uid, session_ts):
                return JSONResponse(
                    {
                        "ok": False,
                        "code": "INVALID_CSRF",
                        "error": "Phiên bảo mật CSRF không khớp hoặc đã hết hạn. Hãy tải lại trang (F5)!",
                    },
                    status_code=403,
                )

            # Per-user burst + sustained rate limits
            ok_burst, retry_b = rate_limiter.check(f"mut_b:{uid}", limit=15, window_sec=3.0)
            if not ok_burst:
                return JSONResponse(
                    {"ok": False, "code": "RATE_LIMITED", "error": f"Thao tác quá nhanh! Vui lòng chờ {retry_b}s."},
                    status_code=429,
                    headers={"Retry-After": str(retry_b)},
                )
            ok_min, retry_m = rate_limiter.check(f"mut_m:{uid}", limit=60, window_sec=60.0)
            if not ok_min:
                return JSONResponse(
                    {"ok": False, "code": "RATE_LIMITED", "error": f"Vượt giới hạn thao tác/phút! Thử lại sau {retry_m}s."},
                    status_code=429,
                    headers={"Retry-After": str(retry_m)},
                )
        else:
            # Unauthenticated mutations (e.g. /api/portal/auth/otp, /demo_gacha): IP rate limit
            ip = _client_ip(request)
            ok_ip, retry_ip = rate_limiter.check(f"pub_mut:{ip}", limit=25, window_sec=60.0)
            if not ok_ip:
                return JSONResponse(
                    {"ok": False, "code": "RATE_LIMITED", "error": f"Quá nhiều yêu cầu từ IP này! Thử lại sau {retry_ip}s."},
                    status_code=429,
                    headers={"Retry-After": str(retry_ip)},
                )
    else:
        # 3. Portal API GET polling protection
        session = parse_player_session(request)
        actor = str(session[0]) if session is not None else _client_ip(request)
        if path in ("/api/portal/me/dragons_full", "/api/portal/me/world"):
            ok_heavy, retry_h = rate_limiter.check(f"get_heavy:{actor}", limit=20, window_sec=60.0)
            if not ok_heavy:
                return JSONResponse(
                    {"ok": False, "code": "RATE_LIMITED", "error": f"Tải dữ liệu quá nhanh! Thử lại sau {retry_h}s."},
                    status_code=429,
                    headers={"Retry-After": str(retry_h)},
                )
        key = f"get:{session[0]}" if session is not None else f"get_ip:{_client_ip(request)}"
        ok_get, retry_g = rate_limiter.check(key, limit=120, window_sec=60.0)
        if not ok_get:
            return JSONResponse(
                {"ok": False, "code": "RATE_LIMITED", "error": f"Tần suất tải dữ liệu quá cao! Thử lại sau {retry_g}s."},
                status_code=429,
                headers={"Retry-After": str(retry_g)},
            )

    return await call_next(request)
