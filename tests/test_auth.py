"""Login + remembered-session tests. Run from the repo root: pytest tests/"""
import base64
import importlib
import time

import pytest
from fastapi.testclient import TestClient


def basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


@pytest.fixture
def app_env(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "famPW")
    monkeypatch.setenv("DEMO_PASSWORD", "demo")
    monkeypatch.setenv("VIEWER_PASSWORD", "viewPW")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import auth
    import main
    importlib.reload(auth)
    importlib.reload(main)
    return auth, main


def client(main):
    return TestClient(main.app)


def test_no_login_is_challenged(app_env):
    auth, main = app_env
    r = client(main).get("/api/whoami")
    assert r.status_code == 401 and "WWW-Authenticate" in r.headers


def test_icons_and_health_are_public(app_env):
    auth, main = app_env
    c = client(main)
    assert c.get("/api/health").status_code == 200
    for path in auth.PUBLIC_ICON_PATHS:
        assert c.get(path).status_code == 404


def test_typed_login_sets_30_day_cookie_and_cookie_alone_works(app_env):
    auth, main = app_env
    c = client(main)
    r = c.get("/api/whoami", headers=basic("demo", "demo"))
    assert r.status_code == 200
    set_cookie = r.headers["set-cookie"]
    assert auth.SESSION_COOKIE in set_cookie and "Max-Age=2592000" in set_cookie
    assert "HttpOnly" in set_cookie and "samesite=lax" in set_cookie.lower()
    # Browser closed: no typed login any more, only the cookie.
    r = c.get("/api/whoami")
    assert r.status_code == 200 and r.json()["demo"] is True
    # Not re-issued on every request.
    assert "set-cookie" not in r.headers


def test_secure_flag_behind_https_proxy(app_env):
    auth, main = app_env
    r = client(main).get("/api/whoami", headers={**basic("demo", "demo"), "x-forwarded-proto": "https"})
    assert "Secure" in r.headers["set-cookie"]


def test_bad_cookies_are_rejected(app_env):
    auth, main = app_env
    good = auth.make_session_cookie("demo")
    role, exp, sig = good.split(".")
    bad = [
        f"family.{exp}.{sig}",                                   # role swapped
        good[:-1] + ("0" if good[-1] != "0" else "1"),           # signature edited
        auth.make_session_cookie("demo", now=time.time() - 31 * 86400),  # expired
        "garbage",
        "",
    ]
    for value in bad:
        c = client(main)
        c.cookies.set(auth.SESSION_COOKIE, value)
        assert c.get("/api/whoami").status_code == 401, value


def test_changing_password_signs_out_cookies(app_env, monkeypatch):
    auth, main = app_env
    old = auth.make_session_cookie("family")
    monkeypatch.setattr(auth, "APP_PASSWORD", "newPW")
    assert auth.role_from_session_cookie(old) is None
    assert auth.role_from_session_cookie(auth.make_session_cookie("family")) == "family"


def test_viewer_cookie_stays_read_only(app_env):
    auth, main = app_env
    c = client(main)
    c.cookies.set(auth.SESSION_COOKIE, auth.make_session_cookie("viewer"))
    r = c.get("/api/whoami")
    assert r.status_code == 200 and r.json()["read_only"] is True
    assert c.post("/api/entries", json={}).status_code == 403


def test_typed_login_switches_remembered_login(app_env):
    auth, main = app_env
    c = client(main)
    c.cookies.set(auth.SESSION_COOKIE, auth.make_session_cookie("demo"))
    r = c.get("/api/whoami", headers=basic("viewer", "viewPW"))
    assert r.json()["read_only"] is True and r.json()["demo"] is False
    assert auth.role_from_session_cookie(r.cookies.get(auth.SESSION_COOKIE)) == "viewer"


def test_logout_clears_cookie(app_env):
    auth, main = app_env
    c = client(main)
    c.get("/api/whoami", headers=basic("demo", "demo"))
    r = c.get("/logout")
    assert r.status_code == 200 and "Logged out" in r.text
    assert c.get("/api/whoami").status_code == 401
