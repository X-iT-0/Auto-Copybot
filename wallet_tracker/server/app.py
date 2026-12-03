"""HTTP API for the web UI, reading the tracker's SQLite store (read-only).

Runs beside the tracker; SQLite WAL lets it read while the tracker writes.

    GET  /api/status       tracker status line, feed state, counts
    GET  /api/health       Status page: daily data checks, sync / refresh / positions state
    GET  /api/wallets      wallets with metrics, filtered, sorted and paged (see `wallets` below)
    GET  /api/copy         copy-trading checks under the current settings, filtered by checks failed
    GET  /api/copy/{w}     one wallet's full check report (every check, its value and rule)
    GET  /api/copy-settings, PUT /api/copy-settings   ratio, minimum order, slippage, bankroll
    GET  /api/m0112        COPY-M0112 scores (data/m0112.db, written by `python -m wallet_tracker m0112`)
    GET  /api/m0112/{w}    one wallet's exclusions, ratio, indicators and what moved its safety factor
    GET  /api/m0112-model  the current model: weights, walk-forward test, calibration; job progress
    GET  /api/bots                                     the three paper bots (a, b, c): names and labels, kill switch
    GET  /api/bot/{name}, PUT /api/bot/{name}/settings, POST /api/bot/{name}/list|resume|reset   one paper bot (stage 3)
    POST /api/bot/kill                                 the kill switch, for every bot
    GET  /api/bot/{name}/recommended                   every wallet the model recommends for that bot, best first
    /api/auth/state|signup|login|logout|lock|unlock|ping, /api/account, /api/account/password   local sign-in (server/auth.py)

Every /api route except /api/auth/* needs a signed-in, unlocked session (cookie), unless create_app(auth=False).
"""

from __future__ import annotations

import bisect
import json
import math
import sqlite3
import time
import zlib
from contextlib import closing
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..copycheck.replay import DEFAULT_SETTINGS, SETTING_LIMITS, settings_key
from ..model.m0112 import SAFE_THRESHOLD as M0112_THRESHOLD
from ..paths import WEB_DIST
from ..tracker.metrics import CATEGORIES
from ..tracker.store import Store
from .auth import SESSION_DAYS, AuthError, AuthStore
from .wallet_page import ADDRESS, CLOSED_PERIODS, WalletPage

# filter name -> column; each takes <name>_min and <name>_max. Win rate is sent in percent.
RANGES = {
    "age": "age_days",
    "cash": "cash",
    "volume": "volume_usdc",
    "markets": "market_count",
    "avg_bet": "avg_bet",
    "pnl": "total_pnl",
    "win_rate": "win_rate",
    "drawdown": "max_drawdown",
}
SORTS = {
    "age": "age_days", "cash": "cash", "volume": "volume_usdc", "markets": "market_count", "avg_bet": "avg_bet", "pnl": "total_pnl",
    "win_rate": "win_rate", "drawdown": "max_drawdown", "last_trade": "last_trade_ts", "open_value": "open_value", "closed": "closed_count",
}
FIELDS = (
    "wallet, age_days, created_ts, last_trade_ts, cash, open_value, volume_usdc, trade_count, market_count, closed_count, open_count, "
    "avg_bet, total_pnl, win_rate, max_drawdown, cat_json, truncated, metrics_at"
)

COPY_SORTS = {
    "score": "c.score", "copy_pnl": "c.copy_pnl", "copy_mdd": "c.copy_mdd", "win_rate": "c.win_rate", "edge": "c.edge",
    "avg_entry": "c.avg_entry", "max_entry": "c.max_entry", "streak": "c.streak", "active_days": "c.active_days",
    "positions": "c.positions", "failed": "c.failed", "pnl": "w.total_pnl", "last_trade": "w.last_trade_ts",
}
M0112_SORTS = {
    "safety": "safety", "n": "n", "copy_pnl": "copy_pnl30", "copy_mdd": "copy_mdd30", "own_pnl": "own_pnl30", "slope": "slope30",
    "r2": "r2_30", "trades_day": "trades_day", "active_days": "active_days", "streak": "max_streak", "positions": "positions30", "last_buy": "last_buy",
    "rank": "json_extract(report, '$.rank')", "exp_ret": "json_extract(report, '$.exp_ret')", "usd14": "json_extract(report, '$.usd14')",
}
M0112_SHOW = {
    # the three lists of plan v2 (stage 6), from today's statuses
    "copy": "status = 'target'",
    "observation": "status IN ('watch', 'thin', 'unscored')",
    "excluded": "status IN ('excluded', 'too_big')",
    "targets": "status = 'target'",
    "passing": "status NOT IN ('excluded')",
    "all": "1",
}
COOKIE = "wt_session"
COPY_FRESH = 2 * 86_400  # a check older than this belongs to a wallet that left stage 1 (stopped trading, say)


def row_out(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["pnl"] = d.pop("total_pnl")
    d["categories"] = json.loads(d.pop("cat_json") or "{}")
    d["truncated"] = bool(d["truncated"])
    return d


def build_query(params: dict[str, float | None], categories: list[str]) -> tuple[str, list]:
    """WHERE clause for the filters. A wallet matches a category filter when it has a market in any chosen category."""
    where, args = ["metrics_at IS NOT NULL"], []
    for name, col in RANGES.items():
        scale = 0.01 if name == "win_rate" else 1
        for end, op in (("min", ">="), ("max", "<=")):
            v = params.get(f"{name}_{end}")
            if v is not None:
                where.append(f"{col} {op} ?")
                args.append(v * scale)
    if categories:
        where.append("(" + " OR ".join("categories LIKE ?" for _ in categories) + ")")
        args += [f"%,{c},%" for c in categories]
    return " AND ".join(where), args


def create_app(db_path: str | Path, live=None, auth: bool = True, auth_path: str | Path | None = None) -> FastAPI:
    db_path = Path(db_path)
    app = FastAPI(title="Wallet Tracker", version="0.3.0")
    Store(db_path).close()  # create or migrate the schema if the tracker has not run yet
    users = AuthStore(auth_path or db_path.parent / "auth.db")  # accounts and sessions; data/auth.db by default

    def state_of(token: str | None) -> dict:
        s = users.session(token)
        out = {"has_account": users.has_users(), "state": "none", "user": None, "lock_s": None, "idle_s": None}
        if s:
            out.update(state=s["state"], user=s["user"], lock_s=s["lock_s"], idle_s=s["idle_s"])
        elif out["has_account"]:
            out["state"] = "signed_out"
        return out

    @app.middleware("http")
    async def gate(request: Request, call_next):
        p = request.url.path
        if auth and p.startswith("/api/") and not p.startswith("/api/auth/"):
            token = request.cookies.get(COOKIE)
            s = users.session(token)
            if s is None:
                return JSONResponse({"detail": "sign in first", "auth": "signed_out"}, status_code=401)
            if s["state"] == "locked":
                return JSONResponse({"detail": "locked after inactivity: enter your password", "auth": "locked"}, status_code=401)
            if request.method not in ("GET", "HEAD"):
                users.touch(token)  # a change made by the user counts as activity; background polling doesn't
        return await call_next(request)

    def with_cookie(resp: Response, token: str) -> None:
        resp.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict", path="/")

    def throttle(key: str) -> None:
        wait = users.throttled(key)
        if wait:
            raise HTTPException(429, f"too many wrong passwords: try again in {wait:.0f} s")

    def session_or_401(request: Request) -> tuple[str, dict]:
        token = request.cookies.get(COOKIE)
        s = users.session(token)
        if s is None:
            raise HTTPException(401, "sign in first")
        return token, s

    @app.get("/api/auth/state")
    def auth_state(request: Request) -> dict:
        return state_of(request.cookies.get(COOKIE))

    @app.post("/api/auth/signup")
    def auth_signup(response: Response, body: dict = Body(...)) -> dict:
        try:
            u = users.create_user(body.get("email", ""), body.get("name", ""), body.get("password", ""), body.get("settings") or {})
        except AuthError as e:
            raise HTTPException(400, str(e)) from e
        token = users.new_session(u["id"])
        with_cookie(response, token)
        if live is not None and hasattr(live, "set_my_address") and u["settings"]["polymarket_address"]:
            live.set_my_address(u["settings"]["polymarket_address"])
        return state_of(token)

    @app.post("/api/auth/login")
    def auth_login(request: Request, response: Response, body: dict = Body(...)) -> dict:
        key = f"login:{request.client.host if request.client else ''}"
        throttle(key)
        u = users.verify(body.get("email", ""), body.get("password", ""))
        if u is None:
            users.failed(key)
            raise HTTPException(401, "wrong email or password")
        users.succeeded(key)
        users.end_session(request.cookies.get(COOKIE))
        token = users.new_session(u["id"])
        with_cookie(response, token)
        return state_of(token)

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict:
        users.end_session(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return state_of(None)

    @app.post("/api/auth/lock")
    def auth_lock(request: Request) -> dict:
        token, _ = session_or_401(request)
        users.set_locked(token, True)
        return state_of(token)

    @app.post("/api/auth/unlock")
    def auth_unlock(request: Request, body: dict = Body(...)) -> dict:
        token, s = session_or_401(request)
        key = f"unlock:{s['user']['id']}"
        throttle(key)
        if not users.check_user_password(s["user"]["id"], body.get("password", "")):
            users.failed(key)
            raise HTTPException(401, "wrong password")
        users.succeeded(key)
        users.set_locked(token, False)
        return state_of(token)

    @app.post("/api/auth/ping")
    def auth_ping(request: Request) -> dict:
        """The browser saw the user do something: keeps an active session from locking."""
        token = request.cookies.get(COOKIE)
        s = users.session(token)
        if s and s["state"] == "active":
            users.touch(token)
        return state_of(token)

    @app.get("/api/account")
    def account_get(request: Request) -> dict:
        _, s = session_or_401(request)
        mine = dict(getattr(live, "my_account", None) or {}) if live is not None else None
        return {"user": s["user"], "polymarket": mine}

    @app.put("/api/account")
    def account_put(request: Request, body: dict = Body(...)) -> dict:
        _, s = session_or_401(request)
        try:
            u = users.update_user(s["user"]["id"], body)
        except AuthError as e:
            raise HTTPException(400, str(e)) from e
        if live is not None and hasattr(live, "set_my_address"):
            live.set_my_address(u["settings"]["polymarket_address"])
        return {"user": u}

    @app.put("/api/account/password")
    def account_password(request: Request, body: dict = Body(...)) -> dict:
        token, s = session_or_401(request)
        try:
            users.change_password(s["user"]["id"], body.get("old", ""), body.get("new", ""), keep_token=token)
        except AuthError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True}

    def connect() -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def meta(con: sqlite3.Connection, key: str):
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @app.get("/api/status")
    def status() -> dict:
        with closing(connect()) as con:
            known, with_metrics = con.execute("SELECT COUNT(*), COUNT(metrics_at) FROM wallets").fetchone()
            tracker = meta(con, "status") or {}
            feed = meta(con, "feed") or {}
        now = int(time.time())
        polled = feed.get("polled_at")
        return {
            "now": now,
            "tracker": tracker,
            "tracker_running": bool(polled and now - polled < 60),
            "feed_lag_s": (now - feed["watermark"]) if feed.get("watermark") else None,
            "wallets_known": known,
            "wallets_with_metrics": with_metrics,
            "categories": CATEGORIES,
        }

    @app.get("/api/health")
    def health() -> dict:
        """The Status page: the daily data checks (step 6) and how the history services are doing now."""
        from ..history.checks import FILE as CHECKS_FILE
        from ..history.checks import Checks
        from ..history.positions import FILE as POS_FILE

        d = db_path.parent
        out: dict = {"now": int(time.time()), "checks": {}, "sync": None, "refresh": None, "positions": None}
        if (d / CHECKS_FILE).exists():
            ck = Checks(d, readonly=True)
            try:
                out["checks"] = ck.latest()
            finally:
                ck.close()
        dp = d / "history_delta.db"
        if dp.exists():
            try:
                with closing(sqlite3.connect(f"file:{dp.as_posix()}?mode=ro", uri=True, timeout=5)) as con:
                    out["sync"] = meta(con, "status")
            except sqlite3.Error:
                pass
        try:
            out["refresh"] = json.loads((d / "refresh_state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        pp = d / POS_FILE
        if pp.exists():
            try:
                with closing(sqlite3.connect(f"file:{pp.as_posix()}?mode=ro", uri=True, timeout=5)) as con:
                    out["positions"] = {"marks": meta(con, "marks"), "built": meta(con, "built"),
                                        "followups_waiting": con.execute("SELECT COUNT(*) FROM followups WHERE due > ?", (out["now"],)).fetchone()[0]}
            except sqlite3.Error:
                pass
        return out

    @app.get("/api/wallets")
    def wallets(
        category: str = Query("", description="comma list of category slugs"),
        age_min: float | None = None, age_max: float | None = None,
        cash_min: float | None = None, cash_max: float | None = None,
        volume_min: float | None = None, volume_max: float | None = None,
        markets_min: float | None = None, markets_max: float | None = None,
        avg_bet_min: float | None = None, avg_bet_max: float | None = None,
        pnl_min: float | None = None, pnl_max: float | None = None,
        win_rate_min: float | None = None, win_rate_max: float | None = None,
        drawdown_min: float | None = None, drawdown_max: float | None = None,
        sort: str = Query("pnl"), desc: bool = True,
        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    ) -> dict:
        given = dict(locals())
        cats = [c for c in category.split(",") if c]
        bad = [c for c in cats if c not in CATEGORIES]
        if bad:
            raise HTTPException(400, f"unknown category: {', '.join(bad)}")
        if sort not in SORTS:
            raise HTTPException(400, f"unknown sort: {sort}")
        params = {k: v for k, v in given.items() if k.endswith(("_min", "_max"))}
        where, args = build_query(params, cats)
        # NULLs (unknown cash, no closed positions) sort last either way
        order = f"{SORTS[sort]} IS NULL, {SORTS[sort]} {'DESC' if desc else 'ASC'}, wallet"
        with closing(connect()) as con:
            total = con.execute(f"SELECT COUNT(*) FROM wallets WHERE {where}", args).fetchone()[0]
            rows = con.execute(f"SELECT {FIELDS} FROM wallets WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
        return {"total": total, "rows": [row_out(r) for r in rows]}

    def current_settings(con: sqlite3.Connection) -> dict:
        return {**DEFAULT_SETTINGS, **(meta(con, "copy_settings") or {})}

    @app.get("/api/copy-settings")
    def get_copy_settings() -> dict:
        with closing(connect()) as con:
            return {"settings": current_settings(con), "defaults": DEFAULT_SETTINGS, "limits": SETTING_LIMITS}

    @app.put("/api/copy-settings")
    def put_copy_settings(body: dict = Body(...)) -> dict:
        new = {}
        for k, (lo, hi) in SETTING_LIMITS.items():
            v = body.get(k, None)
            try:
                v = float(v) if v is not None else None
            except (TypeError, ValueError):
                v = None
            if v is None or not lo <= v <= hi:
                raise HTTPException(400, f"{k} must be a number from {lo:g} to {hi:g}")
            new[k] = v
        s = Store(db_path)
        try:
            s.set_meta("copy_settings", new)  # the tracker sees the new settings key and re-checks every candidate
        finally:
            s.close()
        return {"settings": new}

    @app.get("/api/copy")
    def copy_list(
        max_failed: int | None = Query(0, ge=0, description="omit for every checked wallet"),
        sort: str = Query("score"), desc: bool = True,
        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    ) -> dict:
        if sort not in COPY_SORTS:
            raise HTTPException(400, f"unknown sort: {sort}")
        now = int(time.time())
        with closing(connect()) as con:
            s = current_settings(con)
            key = settings_key(s)
            stage1, stage1_args = Store.stage1_sql(now, s)
            # only wallets that still pass stage 1: one that stopped trading drops out as soon as its metrics say so
            base = f"FROM copy_checks c JOIN wallets w ON w.wallet = c.wallet WHERE c.settings_key = ? AND c.failed IS NOT NULL AND c.checked_at >= ? AND {stage1}"
            args: list = [key, now - COPY_FRESH, *stage1_args]
            checked = con.execute(f"SELECT COUNT(*), COALESCE(SUM(c.failed = 0), 0) {base}", args).fetchone()
            candidates = con.execute(f"SELECT COUNT(*) FROM wallets w WHERE {stage1}", stage1_args).fetchone()[0]
            where = base
            if max_failed is not None:
                where += " AND c.failed <= ?"
                args.append(max_failed)
            total = con.execute(f"SELECT COUNT(*) {where}", args).fetchone()[0]
            col = COPY_SORTS[sort]
            order = f"{col} IS NULL, {col} {'DESC' if desc else 'ASC'}, c.failed, c.wallet"
            rows = con.execute(
                f"SELECT c.wallet, c.checked_at, c.failed, c.na, c.score, c.copy_pnl, c.copy_mdd, c.win_rate, c.edge, c.avg_entry, c.max_entry, "
                f"c.streak, c.active_days, c.positions, c.report, w.total_pnl, w.last_trade_ts {where} ORDER BY {order} LIMIT ? OFFSET ?",
                (*args, limit, offset),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            rep = json.loads(d.pop("report") or "{}")
            d["pnl"] = d.pop("total_pnl")
            d["checks_total"] = (rep.get("summary") or {}).get("total")
            d["win_rate_10"] = (rep.get("summary") or {}).get("win_rate_10")
            d["failed_checks"] = [c["label"] for c in rep.get("checks", []) if c["passed"] is False]
            out.append(d)
        return {"total": total, "checked": checked[0], "passing": checked[1], "candidates": candidates, "settings": s, "rows": out}

    @app.get("/api/copy/{wallet}")
    def copy_report(wallet: str) -> dict:
        with closing(connect()) as con:
            row = con.execute("SELECT report, error, settings_key FROM copy_checks WHERE wallet = ?", (wallet.lower(),)).fetchone()
            key = settings_key(current_settings(con))
        if row is None or row["report"] is None:
            raise HTTPException(404, "no copy check for this wallet yet")
        rep = json.loads(row["report"])
        rep["stale_settings"] = row["settings_key"] != key
        return rep

    m0112_path = db_path.parent / "m0112.db"

    def m0112_connect() -> sqlite3.Connection:
        if not m0112_path.exists():
            raise HTTPException(503, "COPY-M0112 has not run yet. Start it with: python -m wallet_tracker m0112")
        con = sqlite3.connect(f"file:{m0112_path.as_posix()}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    @app.get("/api/m0112")
    def m0112_list(
        show: str = Query("targets"), sort: str = Query("safety"), desc: bool = True,
        top: float | None = Query(None, gt=0, le=100, description="rank mode: copy the wallets in the top `top`% of safety factors"),
        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    ) -> dict:
        """Two ways to decide "copy" among wallets that pass every exclusion, are copyable and have enough data:
        threshold (safety factor >= M0112_THRESHOLD, the default) or rank (`top`: within the top `top`% of every
        scored wallet's safety factor). Each row carries its rank either way."""
        if sort not in M0112_SORTS or show not in M0112_SHOW:
            raise HTTPException(400, "unknown sort or show")
        now = int(time.time())
        with closing(m0112_connect()) as con:
            base = "FROM scores WHERE active = 1 AND scored_at >= ?"
            args: list = [now - COPY_FRESH]
            ranked = [r[0] for r in con.execute(f"SELECT safety {base} AND safety IS NOT NULL ORDER BY safety", args)]
            cutoff = None
            if top is not None and ranked:
                cutoff = ranked[min(len(ranked) - 1, math.ceil(len(ranked) * (1 - top / 100)))]  # lowest safety inside the top `top`%
            counts = {r[0]: r[1] for r in con.execute(f"SELECT status, COUNT(*) {base} GROUP BY status", args)}
            show_sql, show_args = M0112_SHOW[show], []
            if cutoff is not None:
                # rank mode: "copy" = passes everything (target or watch) and ranks inside the top
                n_copy = con.execute(f"SELECT COUNT(*) {base} AND status IN ('target', 'watch') AND safety >= ?", (*args, cutoff)).fetchone()[0]
                n_watch = counts.get("target", 0) + counts.get("watch", 0) - n_copy
                counts = {**{k: v for k, v in counts.items() if k not in ("target", "watch")}, "target": n_copy, "watch": n_watch}
                if show in ("targets", "copy"):
                    show_sql, show_args = "status IN ('target', 'watch') AND safety >= ?", [cutoff]
                elif show == "observation":
                    show_sql, show_args = "(status IN ('target', 'watch') AND (safety IS NULL OR safety < ?)) OR status IN ('thin', 'unscored')", [cutoff]
            where = f"{base} AND ({show_sql})"
            args += show_args
            counts = {k: v for k, v in counts.items() if v}
            total = con.execute(f"SELECT COUNT(*) {where}", args).fetchone()[0]
            col = M0112_SORTS[sort]
            rows = con.execute(
                f"SELECT wallet, scored_at, model_version, status, safety, n, n_min, n_max, excluded, copy_pnl30, copy_mdd30, own_pnl30, slope30, r2_30, "
                f"trades_day, active_days, max_streak, positions30, last_buy, json_extract(report, '$.p_safe') AS p_safe, json_extract(report, '$.score_pct') AS score_pct, "
                f"json_extract(report, '$.style') AS style, json_extract(report, '$.features.pnl_per_volume') AS pnl_per_volume, "
                f"json_extract(report, '$.features.own_ret90') AS own_ret90, json_extract(report, '$.features.win_rate90') AS win_rate90, "
                f"json_extract(report, '$.exp_ret') AS exp_ret, json_extract(report, '$.usd14') AS usd14, json_extract(report, '$.rank') AS rank, "
                f"json_extract(report, '$.features.pnl_30') AS pnl_30, json_extract(report, '$.features.pnl_7') AS pnl_7, json_extract(report, '$.features.win_30') AS win_30, "
                f"json_extract(report, '$.features.active_30') AS active_30, json_extract(report, '$.features.pos_weeks_4') AS pos_weeks_4 {where} ORDER BY {col} IS NULL, {col} {'DESC' if desc else 'ASC'}, wallet LIMIT ? OFFSET ?",
                (*args, limit, offset)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["excluded"] = json.loads(d["excluded"])
            # rank: share of scored wallets with a higher safety factor, as "top x%"
            d["top_pct"] = round(100 * (len(ranked) - bisect.bisect_right(ranked, d["safety"]) + 1) / len(ranked), 2) if d["safety"] is not None and ranked else None
            if cutoff is not None and d["status"] in ("target", "watch"):
                d["status"] = "target" if d["safety"] is not None and d["safety"] >= cutoff else "watch"
            out.append(d)
        return {"total": total, "counts": counts, "threshold": M0112_THRESHOLD, "top": top, "cutoff": cutoff, "scored": len(ranked), "rows": out}

    @app.get("/api/m0112-model")
    def m0112_model() -> dict:
        with closing(m0112_connect()) as con:
            r = con.execute("SELECT version, model FROM models ORDER BY version DESC LIMIT 1").fetchone()
            st = con.execute("SELECT value FROM meta WHERE key='status'").fetchone()
        model = None
        if r:
            model = json.loads(r["model"])
            model["version"] = r["version"]
            if model.get("gbm"):  # the trees and per-indicator tables stay server-side (megabytes)
                g = model["gbm"]
                model["gbm"] = {k: v for k, v in g.items() if k not in ("blob", "pct", "median")}
        status = json.loads(st[0]) if st else None
        return {"model": model, "job": status, "job_running": bool(status and time.time() - status["at"] < 180), "threshold": M0112_THRESHOLD}

    @app.get("/api/m0112/{wallet}")
    def m0112_wallet(wallet: str) -> dict:
        with closing(m0112_connect()) as con:
            r = con.execute("SELECT wallet, scored_at, model_version, status, safety, report FROM scores WHERE wallet = ?", (wallet.lower(),)).fetchone()
        if r is None:
            raise HTTPException(404, "this wallet has no COPY-M0112 score yet")
        d = dict(r)
        d.update(json.loads(d.pop("report")))
        return d

    brackets_path = db_path.parent / "brackets.db"
    verdicts_path = db_path.parent / "verdicts.db"

    def brackets_connect() -> sqlite3.Connection:
        if not brackets_path.exists():
            raise HTTPException(503, "Bet-size and price statistics have not been built yet. Run: python -m wallet_tracker brackets")
        return sqlite3.connect(f"file:{brackets_path.as_posix()}?mode=ro", uri=True, timeout=10)

    def brackets_bands() -> dict:
        from ..history.brackets import PRICE_LABELS, SIZE_LABELS, WINDOWS, wkey

        return {"size_bands": SIZE_LABELS, "price_bands": PRICE_LABELS, "periods": [wkey(d) for d in WINDOWS],
                "cell": ["orders", "usd", "pnl", "won", "lost", "open", "usd_settled", "shares"]}

    @app.get("/api/brackets/{wallet}")
    def brackets_wallet(wallet: str) -> dict:
        """One wallet's buy orders by bet size x price band, per period: [orders, $ in, realized PnL, won, lost, open, $ in settled orders, shares]."""
        from ..history.brackets import load

        from ..history.verdicts import judge_window

        with closing(brackets_connect()) as con:
            d = load(con, wallet)
        if d is None:
            raise HTTPException(404, "no statistics for this wallet: its history is not loaded yet, or it has no trades")
        # copy / reduce / skip per band and period, judged on the fly so every period has one
        verdicts = {w: judge_window(cells) for w, cells in d["windows"].items()}
        w = wallet.lower()
        return {"wallet": w, **brackets_bands(), **d, "verdicts": verdicts, "ranks": wallet_ranks(d["windows"]), "as_of": history_as_of([w]).get(w)}

    _rankings: dict = {"at": 0.0, "data": None}

    def rankings() -> dict:
        """Every band's ranking of all wallets (brackets.db ranks), read once per 10 minutes: {(win, scope, measure): (top, grid, n)}."""
        from array import array

        if _rankings["data"] is None or time.time() - _rankings["at"] > 600:
            data: dict = {}
            with closing(brackets_connect()) as con:
                if con.execute("SELECT 1 FROM sqlite_master WHERE name='ranks'").fetchone():
                    for w, k, m, n, top, grid in con.execute("SELECT win, scope, measure, n, top, grid FROM ranks"):
                        data[(w, k, m)] = (array("d", zlib.decompress(top)), array("d", zlib.decompress(grid)), n)
            _rankings.update(at=time.time(), data=data)
        return _rankings["data"]

    def wallet_ranks(windows: dict) -> dict:
        """This wallet's rank among all wallets in every band (cell, bet-size row, price column) where it has 20+ settled
        orders: {period: {scope: {measure: [rank, of, exact]}}}."""
        from ..history.brackets import RANK_MEASURES, rank_of, rank_values, scopes

        table = rankings()
        out: dict = {}
        for win, cells in windows.items():
            for k, c in scopes(cells).items():
                rv = rank_values(c)
                if not rv:
                    continue
                for m in RANK_MEASURES:
                    r = table.get((win, k, m))
                    if r is None or rv[m] is None:
                        continue
                    rank, exact = rank_of(r[0], r[1], r[2], rv[m])
                    out.setdefault(win, {}).setdefault(k, {})[m] = [rank, r[2], exact]
        return out

    @app.get("/api/brackets-overall")
    def brackets_overall() -> dict:
        """All wallets summed per cell, and per cell how many wallets lose money there."""
        with closing(brackets_connect()) as con:
            rows = con.execute("SELECT win, cell, cell_sum, wallets, leaking FROM overall").fetchall()
            n = con.execute("SELECT COUNT(*) FROM brackets").fetchone()[0]
        windows: dict = {}
        for win, cell, s, w, leak in rows:
            windows.setdefault(win, {})[cell] = {"sum": json.loads(s), "wallets": w, "leaking": leak}
        verdicts: dict = {}
        if verdicts_path.exists():  # wallets per verdict and band, for the periods verdicts.db stores
            with closing(sqlite3.connect(f"file:{verdicts_path.as_posix()}?mode=ro", uri=True, timeout=10)) as con:
                for win, cell, c, r, sk, f, cp, sp in con.execute("SELECT win, cell, copy, reduce, skip, few, copy_pnl, skip_pnl FROM overall"):
                    verdicts.setdefault(win, {})[cell] = {"copy": c, "reduce": r, "skip": sk, "few": f, "copy_pnl": cp, "skip_pnl": sp}
        return {"wallets": n, **brackets_bands(), "windows": windows, "verdicts": verdicts}

    VERDICT_SORTS = {"kept_pnl": "kept_pnl", "gain": "gain", "pnl": "pnl", "copy": "n_copy", "skip": "n_skip", "orders": "orders", "usd": "usd",
                     "gap": "gap_days"}

    @app.get("/api/band-verdicts")
    def band_verdicts(win: str = "all", scope: str = "shortlist", sort: str = "kept_pnl", desc: bool = True,
                      q: str = "", limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict:
        """Wallets with their copy verdicts per band: PnL, PnL with the skip bands left out, cells per verdict.
        scope: shortlist (the stage-2 shortlist) or all (every wallet with 10+ buy orders)."""
        if not verdicts_path.exists():
            raise HTTPException(503, "Copy verdicts have not been built yet. Run: python -m wallet_tracker verdicts")
        if sort not in VERDICT_SORTS:
            raise HTTPException(400, f"sort must be one of {sorted(VERDICT_SORTS)}")
        where, args = ["win = ?"], [win]
        if scope == "shortlist":
            where.append("shortlist = 1")
        if q:
            where.append("wallet LIKE ?")
            args.append(q.lower().strip() + "%")
        w = " AND ".join(where)
        cols = "wallet, shortlist, type, orders, usd, pnl, kept_pnl, gain, skip_usd, n_copy, n_reduce, n_skip, n_few, n_suspect, best, worst"
        with closing(sqlite3.connect(f"file:{verdicts_path.as_posix()}?mode=ro", uri=True, timeout=30)) as con:
            con.row_factory = sqlite3.Row
            have = {r[1] for r in con.execute("PRAGMA table_info(verdicts)")}
            if "size" in have:  # pause status from the candidate lists (older verdicts.db files lack it)
                cols += ", list, size, gap_days, pause_days, note"
            elif sort == "gap":
                raise HTTPException(400, "rebuild verdicts.db to sort by pause: python -m wallet_tracker verdicts")
            tot = dict(con.execute(f"SELECT COUNT(*) AS wallets, COALESCE(SUM(pnl), 0) AS pnl, COALESCE(SUM(kept_pnl), 0) AS kept_pnl, "
                                   f"SUM(n_skip > 0) AS with_skip, SUM(n_copy > 0) AS with_copy, SUM(n_suspect > 0) AS with_suspect FROM verdicts WHERE {w}", args).fetchone())
            rows = [dict(r) for r in con.execute(f"SELECT {cols} FROM verdicts WHERE {w} ORDER BY {VERDICT_SORTS[sort]} {'DESC' if desc else 'ASC'}, wallet "
                                                 f"LIMIT ? OFFSET ?", [*args, limit, offset])]
            built = con.execute("SELECT value FROM meta WHERE key = 'built_at'").fetchone()
        return {"win": win, "scope": scope, "sort": sort, "total": tot, "rows": rows, "built_at": int(built[0]) if built else None, **brackets_bands()}

    candidates_path = db_path.parent / "candidates.db"
    # The weighted copy score (copycheck/weights.py) ranks every list; strength = the stronger kind of evidence.
    CAND_SELECT = "SELECT *, MAX(COALESCE(z, -99), COALESCE(money_z, -99)) AS strength FROM candidates"
    CAND_LISTS = {"copy": "status = 'copy'", "observe": "status = 'observe'"}
    CAND_SORTS = {"score": "score", "pnl": "pnl", "pnl_30": "pnl_30", "roi": "roi", "strength": "strength", "active_30": "active_30",
                  "gap": "last_buy_gap_days", "finished": "finished", "held": "held", "edge": "edge", "combo": "combo_share"}
    _weights: dict = {"mtime": None, "model": None}

    def copy_model() -> dict:
        """data/copy_weights.json, re-read when it changes."""
        from ..copycheck.weights import load_model

        path = db_path.parent / "copy_weights.json"
        mt = path.stat().st_mtime if path.exists() else None
        if _weights["model"] is None or mt != _weights["mtime"]:
            _weights.update(mtime=mt, model=load_model(db_path.parent) or {"weights": {}, "base": 0.0})
        return _weights["model"]

    def candidates_connect() -> sqlite3.Connection:
        if not candidates_path.exists():
            raise HTTPException(503, "The copy lists have not been built yet. Run: python -m wallet_tracker candidates")
        con = sqlite3.connect(f"file:{candidates_path.as_posix()}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def m0112_opinion(wallets: list[str]) -> dict:
        """The M0112 model's view of these wallets (second opinion): status and chance of profit."""
        if not wallets or not m0112_path.exists():
            return {}
        with closing(sqlite3.connect(f"file:{m0112_path.as_posix()}?mode=ro", uri=True, timeout=10)) as con:
            q = f"SELECT wallet, status, safety, json_extract(report, '$.exp_ret') FROM scores WHERE wallet IN ({','.join('?' * len(wallets))})"
            return {w: {"status": s, "chance": p, "exp_ret": r} for w, s, p, r in con.execute(q, wallets)}

    hist_path, delta_path = db_path.parent / "history_full.db", db_path.parent / "history_delta.db"

    def history_as_of(wallets: list[str]) -> dict:
        """wallet -> the time its stored history is complete to: the later of its download and its last sync pull."""
        out: dict = {}
        if not wallets:
            return out
        q = ",".join("?" * len(wallets))
        for path, sql in ((hist_path, f"SELECT wallet, fetched_at FROM hist WHERE wallet IN ({q})"),
                          (delta_path, f"SELECT wallet, synced_to FROM sync WHERE wallet IN ({q})")):
            if not path.exists():
                continue
            try:
                with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)) as con:
                    for w, t in con.execute(sql, wallets):
                        if t is not None:
                            out[w] = max(out.get(w, 0), t)
            except sqlite3.Error:
                continue
        return out

    def candidate_out(d: dict, built: int, as_of: int | None = None) -> dict:
        from ..copycheck.walkforward import checks

        cls = json.loads(d.pop("classes"))
        d["profile"] = json.loads(d.pop("prof"))
        d.update(checks(d, cls, copy_model()))
        d["missing"] = [g["id"] for g in d["gates"] if not g["passed"]]
        d["calc_at"] = d.get("calc_at") or built  # rows judged by `refresh` carry their own time; the nightly build its build time
        d["as_of"] = as_of
        d["last_buy"] = d["calc_at"] - d["last_buy_gap_days"] * 86400 if d.get("last_buy_gap_days") is not None else None
        d["list"] = d["status"]
        return d

    @app.get("/api/candidates")
    def candidates_list(show: str = "copy", sort: str = "score", desc: bool = True, q: str = "",
                        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict:
        """The copy lists (copy, observe), ranked by the weighted copy score, with each wallet's gates and measures,
        counts per list and why the other scanned wallets are on no list."""
        if show not in CAND_LISTS or sort not in CAND_SORTS:
            raise HTTPException(400, "unknown list or sort")
        with closing(candidates_connect()) as con:
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
            built = int(meta.get("built_at", 0))
            counts = {k: con.execute(f"SELECT COUNT(*) FROM candidates WHERE {w}").fetchone()[0] for k, w in CAND_LISTS.items()}
            where, args = CAND_LISTS[show], []
            if q:
                where += " AND wallet LIKE ?"
                args.append(q.lower().strip() + "%")
            total = con.execute(f"SELECT COUNT(*) FROM candidates WHERE {where}", args).fetchone()[0]
            col = CAND_SORTS[sort]
            rows = [dict(r) for r in con.execute(f"SELECT * FROM ({CAND_SELECT}) WHERE {where} ORDER BY {col} IS NULL, {col} {'DESC' if desc else 'ASC'}, wallet "
                                                 f"LIMIT ? OFFSET ?", [*args, limit, offset])]
        # observed wallets: which gate each fails, or a score under the copy line
        missing: dict = {}
        if show == "observe":
            from ..copycheck.walkforward import COPY_MIN, MAX_SHARE_95

            with closing(candidates_connect()) as con:
                missing = dict(zip(("recent", "price95", "score"), con.execute(
                    "SELECT SUM(pnl_30 < 0), SUM(COALESCE(share_95, 0) >= ?), SUM(score < ?) FROM candidates WHERE status = 'observe'",
                    (MAX_SHARE_95, COPY_MIN)).fetchone()))
        op = m0112_opinion([r["wallet"] for r in rows])
        asof = history_as_of([r["wallet"] for r in rows])
        out = [{**candidate_out(r, built, asof.get(r["wallet"])), "m0112": op.get(r["wallet"])} for r in rows]
        return {"list": show, "sort": sort, "total": total, "counts": counts, "built_at": built, "refreshed_at": int(meta["refreshed_at"]) if meta.get("refreshed_at") else None,
                "rows": out, "missing": missing,
                "excluded": json.loads(meta["excluded"]) if "excluded" in meta else None, "rule": json.loads(meta.get("rule", "null"))}

    @app.get("/api/candidates/{wallet}")
    def candidate_one(wallet: str) -> dict:
        with closing(candidates_connect()) as con:
            built = int((con.execute("SELECT value FROM meta WHERE key = 'built_at'").fetchone() or [0])[0])
            r = con.execute(f"SELECT * FROM ({CAND_SELECT}) WHERE wallet = ?", (wallet.lower(),)).fetchone()
        if r is None:
            raise HTTPException(404, "this wallet is on no copy list: too little evidence, no profit, or a low copy score")
        w = wallet.lower()
        return {**candidate_out(dict(r), built, history_as_of([w]).get(w)), "m0112": m0112_opinion([w]).get(w)}

    wallet_page = WalletPage()

    def live_call(fn, *args):
        """A wallet-page answer read live from Polymarket: a bad address is a 400, an API failure a 502."""
        from ..polymarket.client import ApiError

        if not ADDRESS.match(args[0]):
            raise HTTPException(400, "not a wallet address")
        try:
            return fn(args[0].lower(), *args[1:])
        except ApiError as e:
            raise HTTPException(502, f"Polymarket did not answer: {str(e)[:200]}") from e

    @app.get("/api/wallet/{wallet}/summary")
    def wallet_summary(wallet: str) -> dict:
        """The wallet's stats and its daily profit/loss curve, live from Polymarket."""
        return live_call(wallet_page.summary, wallet)

    @app.get("/api/wallet/{wallet}/positions")
    def wallet_positions(wallet: str) -> dict:
        """The positions the wallet holds now (markets not yet resolved), largest current value first."""
        return live_call(wallet_page.open_positions, wallet)

    @app.get("/api/wallet/{wallet}/closed")
    def wallet_closed(wallet: str, period: str = "7d") -> dict:
        """The positions the wallet closed (sold out or resolved) in the period: 1d, 7d, 30d or 1y; newest first."""
        if period not in CLOSED_PERIODS:
            raise HTTPException(400, f"period must be one of {', '.join(CLOSED_PERIODS)}")
        return live_call(wallet_page.closed_positions, wallet, period)

    @app.get("/api/copy-weights")
    def copy_weights() -> dict:
        """The weighted copy score: every measure's classes and points, the list lines and the out-of-sample check."""
        from ..copycheck.walkforward import COPY_MIN, MAX_SHARE_95, OBSERVE_MIN
        from ..copycheck.weights import CLASSES

        m = copy_model()
        if not m.get("weights"):
            raise HTTPException(503, "The copy weights have not been fitted yet. Run: python -m wallet_tracker weights")
        measures = [{"id": k, "label": w["label"], "classes": [{"class": c, "points": w["points"][c], "picks": w["n"].get(c, 0)}
                                                                for c in CLASSES[k][2] if w["n"].get(c)]} for k, w in m["weights"].items()]
        return {"fitted_at": m["fitted_at"], "picks": m["picks"], "base": m["base"], "copy_min": COPY_MIN, "observe_min": OBSERVE_MIN,
                "max_share_95": MAX_SHARE_95, "measures": measures, "check": m.get("check")}

    def bots_or_503() -> dict:
        if live is None or not getattr(live, "bots", None):
            raise HTTPException(503, "The paper bots run in the live process: python -m wallet_tracker live")
        return live.bots

    def bot_or_404(name: str):
        b = bots_or_503().get(name)
        if b is None:
            raise HTTPException(404, f"no bot {name!r}")
        return b

    @app.get("/api/bots")
    def bots_list() -> dict:
        bs = bots_or_503()
        from ..bots.live import KINDS

        out = []
        for k, b in bs.items():
            a = b.account()
            eq = b.equity()
            out.append({"name": k, "label": KINDS[k][0], "description": KINDS[k][1], "equity": eq, "pnl": eq - a["bankroll"], "listed": len(b.copy_list())})
        return {"bots": out, "killed": next(iter(bs.values())).killed(), "my_account": dict(getattr(live, "my_account", None) or {})}

    @app.post("/api/bot/kill")
    def bot_kill(body: dict = Body(...)) -> dict:
        bs = bots_or_503()
        on = bool(body.get("on", True))
        for b in bs.values():
            b.kill(on)
        return {"killed": on}

    @app.get("/api/bot/{name}")
    def bot_state(name: str) -> dict:
        return bot_or_404(name).snapshot()

    @app.get("/api/bot/{name}/recommended")
    def bot_recommended(name: str, limit: int = Query(500, ge=1, le=2000)) -> dict:
        """Every wallet the model recommends for this bot, in priority order (the bot watches only the first `suggest`)."""
        b = bot_or_404(name)
        lst = set(b.copy_list())
        rows = (getattr(live, "recommended", None) or {}).get(name) or live.suggestions.get(name, [])
        out = [{**r, "listed": r["wallet"] in lst, "cash": (live.cash.get(r["wallet"]) or {}).get("usd"), "priority": i + 1} for i, r in enumerate(rows[:limit])]
        return {"total": len(rows), "rows": out}

    @app.put("/api/bot/{name}/settings")
    def bot_settings(name: str, body: dict = Body(...)) -> dict:
        try:
            return {"settings": bot_or_404(name).set_settings(body)}
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/bot/{name}/list")
    def bot_list(name: str, body: dict = Body(...)) -> dict:
        """{"wallets": [...], "on": true} adds them to the bot's copy list (false removes)."""
        b = bot_or_404(name)
        ws = body.get("wallets")
        if not isinstance(ws, list) or not ws:
            raise HTTPException(400, 'send {"wallets": ["0x..."], "on": true}')
        try:
            lst = b.set_list([str(w) for w in ws], bool(body.get("on", True)))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        live.refresh_targets()  # watch the new wallets now, not in a minute
        return {"list": lst}

    @app.post("/api/bot/{name}/resume")
    def bot_resume(name: str, body: dict = Body(...)) -> dict:
        b = bot_or_404(name)
        b.resume(str(body.get("wallet", "")).lower())
        return {"paused": b.paused()}

    @app.post("/api/bot/{name}/reset")
    def bot_reset(name: str, body: dict = Body(...)) -> dict:
        if body.get("confirm") != "reset":
            raise HTTPException(400, 'send {"confirm": "reset"} to wipe the paper account')
        b = bot_or_404(name)
        b.reset()
        return {"account": b.account()}

    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            f = WEB_DIST / path
            if path and f.is_file() and WEB_DIST in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(WEB_DIST / "index.html")

    return app
