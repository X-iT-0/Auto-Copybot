"""Local sign-in: one account, sessions in a cookie, auto-lock after inactivity, every API route gated."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.server import auth as A
from wallet_tracker.server.app import create_app
from wallet_tracker.tracker.store import Store

ADDR = "0x" + "ab" * 20


@pytest.fixture
def client(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    return TestClient(create_app(db))


def signup(c, **kw):
    body = {"email": "me@example.com", "name": "Me", "password": "correct horse", "settings": {"lock_minutes": 30}, **kw}
    return c.post("/api/auth/signup", json=body)


def test_password_hash_round_trip():
    h = A.hash_password("s3cret-pass")
    assert h.startswith("scrypt$") and "s3cret" not in h
    assert A.check_password("s3cret-pass", h) and not A.check_password("wrong", h) and not A.check_password("x", "garbage")


def test_every_api_route_needs_a_session(client):
    assert client.get("/api/status").status_code == 401
    st = client.get("/api/auth/state").json()
    assert st["state"] == "none" and not st["has_account"]
    r = signup(client)
    assert r.status_code == 200 and r.json()["state"] == "active" and r.json()["user"]["name"] == "Me"
    assert "pw" not in r.json()["user"]
    assert client.get("/api/status").status_code == 200  # the cookie is now set


def test_signup_validates_and_is_closed_after_the_first_account(client):
    assert signup(client, email="nope").status_code == 400
    assert signup(client, password="short").status_code == 400
    assert signup(client, settings={"polymarket_address": "0x12"}).status_code == 400
    assert signup(client, settings={"lock_minutes": 1}).status_code == 400
    assert signup(client).status_code == 200
    other = TestClient(client.app)
    assert other.get("/api/auth/state").json()["state"] == "signed_out"
    r = signup(other, email="two@example.com")
    assert r.status_code == 400 and "already exists" in r.json()["detail"]


def test_login_logout_and_wrong_passwords_are_throttled(client):
    signup(client)
    client.post("/api/auth/logout")
    assert client.get("/api/status").status_code == 401
    assert client.post("/api/auth/login", json={"email": "me@example.com", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "ME@example.com ", "password": "correct horse"}).json()["state"] == "active"
    client.post("/api/auth/logout")
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "me@example.com", "password": "bad"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "me@example.com", "password": "correct horse"}).status_code == 429


def test_locks_after_inactivity_and_unlocks_with_the_password(client, monkeypatch):
    signup(client)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 29 * 60)
    assert client.get("/api/status").status_code == 200  # polling doesn't count as activity...
    monkeypatch.setattr(time, "time", lambda: now + 31 * 60)
    r = client.get("/api/status")
    assert r.status_code == 401 and r.json()["auth"] == "locked"  # ...so 30 idle minutes lock it
    assert client.get("/api/auth/state").json()["state"] == "locked"
    assert client.post("/api/auth/ping").json()["state"] == "locked"  # activity can't unlock
    assert client.post("/api/auth/unlock", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/auth/unlock", json={"password": "correct horse"}).json()["state"] == "active"
    assert client.get("/api/status").status_code == 200


def test_ping_keeps_it_open_and_lock_now(client, monkeypatch):
    signup(client)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 20 * 60)
    client.post("/api/auth/ping")
    monkeypatch.setattr(time, "time", lambda: now + 45 * 60)
    assert client.get("/api/status").status_code == 200  # 25 min since the last activity
    client.post("/api/auth/lock")
    assert client.get("/api/status").status_code == 401


def test_account_settings_and_password_change(client):
    signup(client)
    a = client.get("/api/account").json()
    assert a["user"]["settings"] == {"lock_minutes": 30, "polymarket_address": None} and a["polymarket"] is None
    u = client.put("/api/account", json={"name": "Trader", "settings": {"lock_minutes": 15, "polymarket_address": ADDR.upper().replace("0X", "0x")}}).json()["user"]
    assert u["name"] == "Trader" and u["settings"] == {"lock_minutes": 15, "polymarket_address": ADDR}
    assert client.put("/api/account", json={"settings": {"lock_minutes": 999}}).status_code == 400
    other = TestClient(client.app)
    other.post("/api/auth/login", json={"email": "me@example.com", "password": "correct horse"})
    assert client.put("/api/account/password", json={"old": "wrong", "new": "another one"}).status_code == 400
    assert client.put("/api/account/password", json={"old": "correct horse", "new": "another one"}).status_code == 200
    assert client.get("/api/status").status_code == 200  # this session stays
    assert other.get("/api/status").status_code == 401  # the others are signed out
    assert other.post("/api/auth/login", json={"email": "me@example.com", "password": "another one"}).status_code == 200


def test_reset_from_the_command_line(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    c = TestClient(create_app(db))
    signup(c)
    from wallet_tracker.__main__ import main

    assert main(["account", "--db", str(db), "--reset"]) == 0
    assert c.get("/api/status").status_code == 401
    assert c.get("/api/auth/state").json()["state"] == "none"
