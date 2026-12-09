"""Accounts, sign-in cookies and browser hardening.

- Passwords are hashed with scrypt (memory-hard, Python stdlib) and a per-user random salt.
- Signing in issues a random 256-bit token in an HttpOnly, SameSite=Strict cookie. Only its SHA-256
  is stored server-side, so a leaked database does not leak live sign-ins, and signing out (or
  changing the password) revokes the token immediately.
- State-changing requests and the WebSocket must come from this site's own origin (CSRF / CSWSH).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

COOKIE_NAME = "medscribe_session"

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1  # ~16 MB and ~50 ms per hash

# Paths reachable without signing in (the login screen needs the page, its assets and these APIs).
PUBLIC_PATHS = {"/", "/health", "/api/auth", "/api/login", "/api/signup", "/api/logout", "/favicon.ico"}
PUBLIC_PREFIXES = ("/static/",)

# Swagger UI loads its assets from a CDN, so these pages get a looser policy than the app.
DOCS_PATHS = {"/docs", "/redoc", "/docs/oauth2-redirect"}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "connect-src 'self' blob:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
HSTS = "max-age=31536000; includeSubDomains"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


# ---------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# A real hash to verify against when the email is unknown, so response time doesn't reveal accounts.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def secret_matches(given: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


# ---------------------------------------------------------------------- sign-in tokens
def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_token(conn: HTTPConnection) -> str:
    return conn.cookies.get(COOKIE_NAME, "")


# ---------------------------------------------------------------------- request checks
def is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def client_ip(conn: HTTPConnection) -> str:
    # Behind a proxy, uvicorn's --proxy-headers rewrites this from X-Forwarded-For.
    return conn.client.host if conn.client else "unknown"


def origin_allowed(conn: HTTPConnection, extra_origins: set[str]) -> bool:
    """Block cross-site requests riding the user's cookie: a browser's Origin must be this site.

    Non-browser clients (scripts, tests) send no Origin and cannot ride a victim's cookie, so they pass.
    """
    origin = conn.headers.get("origin")
    if not origin:
        return True
    origin = origin.rstrip("/")
    if origin in extra_origins:
        return True
    return urlsplit(origin).netloc == conn.headers.get("host", "")


class RateLimiter:
    """Sliding-window counter per key: login failures per IP/email, summaries per user."""

    def __init__(self, max_events: int = 10, window_s: float = 300.0) -> None:
        self.max_events = max_events
        self.window_s = window_s
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _count(self, key: str, now: float) -> int:
        q = self._events.get(key)
        if q is None:
            return 0
        while q and now - q[0] > self.window_s:
            q.popleft()
        if not q:
            del self._events[key]  # don't grow forever with one entry per address ever seen
        return len(q)

    def blocked(self, key: str) -> bool:
        with self._lock:
            return self._count(key, time.monotonic()) >= self.max_events

    def hit(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._count(key, now)
            self._events[key].append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)
