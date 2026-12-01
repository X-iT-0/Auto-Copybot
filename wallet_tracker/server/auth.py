"""Local sign-in for the web UI (data/auth.db): one account, password sessions, auto-lock after inactivity.

The account is local to this app: an email, a display name and a password (scrypt, never stored in clear), plus
settings (auto-lock minutes, the Polymarket address to show, read-only). No private key is stored here: real orders
are stage 4 and still gated.

A session is a random token in an HttpOnly cookie; only its SHA-256 is stored. It is

- active   while the user did something in the last `lock_minutes` (the browser reports activity; background
           polling does not count, so an idle tab still locks),
- locked   after that: every API call answers 401 until the password is entered again,
- gone     after SESSION_DAYS, on sign-out, or when the password changes (other sessions).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

LOCK_DEFAULT = 30  # minutes of inactivity before the app locks
LOCK_LIMITS = (5, 240)
SESSION_DAYS = 7
MIN_PASSWORD = 8
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
SCRYPT = {"n": 2**14, "r": 8, "p": 1}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pw TEXT NOT NULL,
    created_at REAL NOT NULL, settings TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL, last_active REAL NOT NULL, locked INTEGER NOT NULL DEFAULT 0
);
"""


class AuthError(ValueError):
    """A request the user can fix (bad email, short password, wrong password)."""


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"], dklen=32)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, want = stored.split("$")
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(want) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(h.hex(), want)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_settings(body: dict, current: dict | None = None) -> dict:
    """Validated account settings; unknown keys are dropped."""
    out = {"lock_minutes": LOCK_DEFAULT, "polymarket_address": None, **(current or {})}
    if "lock_minutes" in body:
        try:
            m = int(body["lock_minutes"])
        except (TypeError, ValueError):
            raise AuthError("auto-lock must be a whole number of minutes") from None
        if not LOCK_LIMITS[0] <= m <= LOCK_LIMITS[1]:
            raise AuthError(f"auto-lock must be from {LOCK_LIMITS[0]} to {LOCK_LIMITS[1]} minutes")
        out["lock_minutes"] = m
    if "polymarket_address" in body:
        a = (body["polymarket_address"] or "").strip()
        if a and not ADDRESS_RE.fullmatch(a):
            raise AuthError("the Polymarket address must be 0x followed by 40 hex characters")
        out["polymarket_address"] = a.lower() or None
    return out


class AuthStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.fails: dict[str, list[float]] = {}  # throttle: recent failed password attempts per key

    def close(self) -> None:
        self.db.close()

    # ---- users

    def has_users(self) -> bool:
        return self.db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def _user(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        return {"id": row["id"], "email": row["email"], "name": row["name"], "created_at": row["created_at"],
                "settings": clean_settings({}, json.loads(row["settings"] or "{}"))}

    def user(self, user_id: int) -> dict | None:
        return self._user(self.db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def create_user(self, email: str, name: str, password: str, settings: dict | None = None) -> dict:
        """The first account only: once one exists, sign-up is closed (the bots and settings are shared)."""
        email, name = (email or "").strip().lower(), (name or "").strip()
        if not EMAIL_RE.fullmatch(email):
            raise AuthError("enter a valid email address")
        if not 1 <= len(name) <= 40:
            raise AuthError("the display name must be 1 to 40 characters")
        if len(password or "") < MIN_PASSWORD:
            raise AuthError(f"the password must be at least {MIN_PASSWORD} characters")
        s = clean_settings(settings or {})
        with self.lock:
            if self.has_users():
                raise AuthError("an account already exists on this tracker: sign in instead")
            cur = self.db.execute("INSERT INTO users (email, name, pw, created_at, settings) VALUES (?, ?, ?, ?, ?)",
                                  (email, name, hash_password(password), time.time(), json.dumps(s)))
            self.db.commit()
        return self.user(cur.lastrowid)

    def update_user(self, user_id: int, body: dict) -> dict:
        u = self.user(user_id)
        if u is None:
            raise AuthError("no such account")
        email = (body.get("email") if "email" in body else u["email"]).strip().lower()
        name = (body.get("name") if "name" in body else u["name"]).strip()
        if not EMAIL_RE.fullmatch(email):
            raise AuthError("enter a valid email address")
        if not 1 <= len(name) <= 40:
            raise AuthError("the display name must be 1 to 40 characters")
        s = clean_settings(body.get("settings") or {}, u["settings"])
        with self.lock:
            self.db.execute("UPDATE users SET email=?, name=?, settings=? WHERE id=?", (email, name, json.dumps(s), user_id))
            self.db.commit()
        return self.user(user_id)

    def change_password(self, user_id: int, old: str, new: str, keep_token: str | None) -> None:
        row = self.db.execute("SELECT pw FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None or not check_password(old or "", row["pw"]):
            raise AuthError("the current password is wrong")
        if len(new or "") < MIN_PASSWORD:
            raise AuthError(f"the new password must be at least {MIN_PASSWORD} characters")
        keep = _token_hash(keep_token) if keep_token else ""
        with self.lock:
            self.db.execute("UPDATE users SET pw=? WHERE id=?", (hash_password(new), user_id))
            self.db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash != ?", (user_id, keep))  # sign out everywhere else
            self.db.commit()

    def verify(self, email: str, password: str) -> dict | None:
        row = self.db.execute("SELECT * FROM users WHERE email=?", ((email or "").strip().lower(),)).fetchone()
        if row is None:
            check_password(password or "", hash_password("timing"))  # same work whether or not the email exists
            return None
        return self._user(row) if check_password(password or "", row["pw"]) else None

    # ---- throttle

    def throttled(self, key: str, now: float | None = None) -> float:
        """Seconds to wait before another password attempt: 5 failures in 5 minutes block for a minute."""
        now = now or time.time()
        recent = [t for t in self.fails.get(key, []) if now - t < 300]
        self.fails[key] = recent
        return max(0.0, recent[-1] + 60 - now) if len(recent) >= 5 else 0.0

    def failed(self, key: str) -> None:
        self.fails.setdefault(key, []).append(time.time())

    def succeeded(self, key: str) -> None:
        self.fails.pop(key, None)

    # ---- sessions

    def new_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self.lock:
            self.db.execute("DELETE FROM sessions WHERE created_at < ?", (now - SESSION_DAYS * 86400,))
            self.db.execute("INSERT INTO sessions (token_hash, user_id, created_at, last_active) VALUES (?, ?, ?, ?)", (_token_hash(token), user_id, now, now))
            self.db.commit()
        return token

    def session(self, token: str | None, now: float | None = None) -> dict | None:
        """{user, state: active|locked, idle_s, lock_s} for a valid token, else None."""
        if not token:
            return None
        now = now or time.time()
        r = self.db.execute("SELECT * FROM sessions WHERE token_hash=?", (_token_hash(token),)).fetchone()
        if r is None or now - r["created_at"] > SESSION_DAYS * 86400:
            return None
        u = self.user(r["user_id"])
        if u is None:
            return None
        lock_s = u["settings"]["lock_minutes"] * 60
        idle = now - r["last_active"]
        state = "locked" if r["locked"] or idle >= lock_s else "active"
        return {"user": u, "state": state, "idle_s": idle, "lock_s": lock_s}

    def touch(self, token: str) -> None:
        """Activity on an active session (never unlocks a locked one)."""
        with self.lock:
            self.db.execute("UPDATE sessions SET last_active=? WHERE token_hash=? AND locked=0", (time.time(), _token_hash(token)))
            self.db.commit()

    def set_locked(self, token: str, locked: bool) -> None:
        with self.lock:
            self.db.execute("UPDATE sessions SET locked=?, last_active=? WHERE token_hash=?", (int(locked), time.time(), _token_hash(token)))
            self.db.commit()

    def end_session(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.db.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
                self.db.commit()

    def check_user_password(self, user_id: int, password: str) -> bool:
        row = self.db.execute("SELECT pw FROM users WHERE id=?", (user_id,)).fetchone()
        return row is not None and check_password(password or "", row["pw"])

    def delete_all(self) -> int:
        """Forgotten password: `python -m wallet_tracker account --reset` removes the account and its sessions."""
        with self.lock:
            n = self.db.execute("DELETE FROM users").rowcount
            self.db.execute("DELETE FROM sessions")
            self.db.commit()
        return n
