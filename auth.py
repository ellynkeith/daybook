import base64
import hashlib
import hmac
import os
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from fastapi.responses import HTMLResponse

# Shared household login. Set APP_PASSWORD in the environment to turn this on;
# APP_USERNAME defaults to "family" if not set. This is deliberately simple
# (one shared login, browser's native basic-auth prompt) -- it's meant to keep
# the app off of casual/accidental access, not to withstand a targeted attack.
APP_USERNAME = os.environ.get("APP_USERNAME", "family")
APP_PASSWORD = os.environ.get("APP_PASSWORD")

# Optional second login for letting someone click around without seeing real
# data. Demo requests never touch Postgres -- they're served entirely out of
# the in-memory DemoStore below, which resets on every server restart. If
# DEMO_PASSWORD isn't set, the demo login is simply disabled.
DEMO_USERNAME = os.environ.get("DEMO_USERNAME", "demo")
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD")

# Optional read-only login: sees the real data but can't change it (for a
# co-parent, grandparent, clinician...). Enforced here in the middleware --
# every non-GET request from this login is refused -- rather than per route,
# so a route added later can't forget the check. Disabled unless
# VIEWER_PASSWORD is set.
VIEWER_USERNAME = os.environ.get("VIEWER_USERNAME", "viewer")
VIEWER_PASSWORD = os.environ.get("VIEWER_PASSWORD")
READ_METHODS = {"GET", "HEAD", "OPTIONS"}

# Paths that should stay reachable without logging in, e.g. so Render's own
# health checks don't get blocked by auth and mark the service unhealthy.
PUBLIC_PATHS = {"/api/health"}

# Icons browsers fetch on their own, outside the page. Behind the login they
# get a 401 with a login challenge, and some mobile browsers show that as a
# second login prompt. Nothing is served at these paths (the page declares
# an empty icon), so leaving them open just turns the 401 into a 404.
PUBLIC_ICON_PATHS = {
    "/favicon.ico",
    "/apple-touch-icon.png",
    "/apple-touch-icon-precomposed.png",
}


# "Remember me": after a successful login the browser gets a signed cookie
# good for SESSION_DAYS, so phones (which forget basic-auth logins whenever
# the browser is closed) don't ask every time. The cookie names the login
# (family / demo / viewer) and an expiry, signed with a key derived from that
# login's username + password: changing a password in Render signs out every
# browser using that login. No server-side session table needed.
SESSION_COOKIE = "daybook_session"
SESSION_DAYS = 30
LOGOUT_PATH = "/logout"


def _logins():
    """role -> (username, password) for every login that's switched on."""
    logins = {"family": (APP_USERNAME, APP_PASSWORD)}
    if DEMO_PASSWORD:
        logins["demo"] = (DEMO_USERNAME, DEMO_PASSWORD)
    if VIEWER_PASSWORD:
        logins["viewer"] = (VIEWER_USERNAME, VIEWER_PASSWORD)
    return logins


def _role_key(role):
    username, password = _logins()[role]
    return hmac.new(
        f"{username}:{password}".encode(), b"daybook-session-v1", hashlib.sha256
    ).digest()


def make_session_cookie(role, now=None):
    expires = int((now or time.time()) + SESSION_DAYS * 86400)
    payload = f"{role}.{expires}"
    sig = hmac.new(_role_key(role), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def role_from_session_cookie(value, now=None):
    """The login a cookie vouches for, or None if it's missing, expired,
    tampered with, or signed under a password that has since changed."""
    try:
        role, expires, sig = (value or "").split(".")
        if role not in _logins() or int(expires) < (now or time.time()):
            return None
        expected = hmac.new(
            _role_key(role), f"{role}.{expires}".encode(), hashlib.sha256
        ).hexdigest()
        return role if hmac.compare_digest(sig, expected) else None
    except (ValueError, KeyError):
        return None


def role_from_basic_auth(header):
    if not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:]).decode("utf-8")
        username, _, password = decoded.partition(":")
    except Exception:
        return None
    for role, (u, p) in _logins().items():
        if hmac.compare_digest(username, u) and hmac.compare_digest(password, p):
            return role
    return None


def _login_challenge():
    return Response(
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Behavior Tracker"'},
    )


LOGGED_OUT_PAGE = """<!doctype html><meta name="viewport" content="width=device-width">
<title>Logged out</title>
<p style="font-family:sans-serif;padding:24px">Logged out on this browser.
<a href="/">Log in again</a></p>"""


class BasicAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path in PUBLIC_PATHS or request.url.path in PUBLIC_ICON_PATHS:
            return await call_next(request)

        if not APP_PASSWORD:
            # Fail closed with a clear message rather than silently running
            # the app wide open if someone forgets to set the password.
            return Response(
                "Server misconfigured: APP_PASSWORD is not set.",
                status_code=500,
            )

        if request.url.path == LOGOUT_PATH:
            # Public on purpose: it only ever removes this browser's cookie.
            # Browsers may still hold the typed-in login until they close.
            response = HTMLResponse(LOGGED_OUT_PAGE)
            response.delete_cookie(SESSION_COOKIE, path="/")
            return response

        # A typed-in login wins over the cookie, so logging in as someone
        # else (say, demo -> family) switches the remembered login too.
        header_role = role_from_basic_auth(request.headers.get("Authorization", ""))
        cookie_value = request.cookies.get(SESSION_COOKIE)
        cookie_role = role_from_session_cookie(cookie_value)
        role = header_role or cookie_role
        if role is None:
            return _login_challenge()

        if role == "viewer" and request.method not in READ_METHODS:
            return Response(
                '{"detail":"This login is read-only."}',
                status_code=403,
                media_type="application/json",
            )
        request.state.demo = role == "demo"
        request.state.read_only = role == "viewer"

        response = await call_next(request)

        # Issue the cookie on a fresh login, not on every request: the 30 days
        # count from when you last typed the password, not from last use.
        if header_role and header_role != cookie_role:
            secure = (
                request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
            )
            response.set_cookie(
                SESSION_COOKIE,
                make_session_cookie(header_role),
                max_age=SESSION_DAYS * 86400,
                path="/",
                httponly=True,
                samesite="lax",
                secure=secure,
            )
        return response


def is_demo(request: Request) -> bool:
    return getattr(request.state, "demo", False)


def is_read_only(request: Request) -> bool:
    return getattr(request.state, "read_only", False)
