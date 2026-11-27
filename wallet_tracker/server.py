"""HTTP API for the web UI, reading the tracker's SQLite store (read-only).

Runs beside the tracker; SQLite WAL lets it read while the tracker writes.

    GET  /api/status       tracker status line, feed state, counts
    GET  /api/wallets      wallets with metrics, filtered, sorted and paged (see `wallets` below)
    GET  /api/copy         copy-trading checks under the current settings, filtered by checks failed
    GET  /api/copy/{w}     one wallet's full check report (every check, its value and rule)
    GET  /api/copy-settings, PUT /api/copy-settings   ratio, minimum order, slippage, bankroll
    GET  /api/m0112        COPY-M0112 scores (data/m0112.db, written by `python -m wallet_tracker m0112`)
    GET  /api/m0112/{w}    one wallet's exclusions, ratio, indicators and what moved its safety factor
    GET  /api/m0112-model  the current model: weights, walk-forward test, calibration; job progress
    GET  /api/live, WS /ws/live, PUT /api/live/pins   live view of the target wallets (only with a Live engine: `python -m wallet_tracker live`)
    GET  /api/bot, PUT /api/bot/settings, POST /api/bot/kill|resume|reset   the paper copy bot (stage 3), in the same process
"""

from __future__ import annotations

import bisect
import json
import math
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .copytrade import DEFAULT_SETTINGS, SETTING_LIMITS, settings_key
from .m0112 import SAFE_THRESHOLD as M0112_THRESHOLD
from .metrics import CATEGORIES
from .store import Store

WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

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
}
M0112_SHOW = {
    "targets": "status = 'target'",
    "passing": "status NOT IN ('excluded')",
    "all": "1",
}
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


def create_app(db_path: str | Path, live=None) -> FastAPI:
    db_path = Path(db_path)
    app = FastAPI(title="Wallet Tracker", version="0.2.0")
    Store(db_path).close()  # create or migrate the schema if the tracker has not run yet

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
                if show == "targets":
                    show_sql, show_args = "status IN ('target', 'watch') AND safety >= ?", [cutoff]
            where = f"{base} AND {show_sql}"
            args += show_args
            counts = {k: v for k, v in counts.items() if v}
            total = con.execute(f"SELECT COUNT(*) {where}", args).fetchone()[0]
            col = M0112_SORTS[sort]
            rows = con.execute(
                f"SELECT wallet, scored_at, model_version, status, safety, n, n_min, n_max, excluded, copy_pnl30, copy_mdd30, own_pnl30, slope30, r2_30, "
                f"trades_day, active_days, max_streak, positions30, last_buy {where} ORDER BY {col} IS NULL, {col} {'DESC' if desc else 'ASC'}, wallet LIMIT ? OFFSET ?",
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

    @app.get("/api/live")
    def live_state() -> dict:
        if live is None:
            raise HTTPException(503, "The live view runs in its own process: python -m wallet_tracker live")
        return live.snapshot()

    @app.put("/api/live/pins")
    def live_pin(body: dict = Body(...)) -> dict:
        if live is None:
            raise HTTPException(503, "The live view runs in its own process: python -m wallet_tracker live")
        w = str(body.get("wallet") or "").lower()
        if not (w.startswith("0x") and len(w) == 42):
            raise HTTPException(400, "wallet must be a 0x address")
        return {"pins": live.set_pin(w, bool(body.get("pinned", True)))}

    def bot_or_503():
        if live is None or getattr(live, "bot", None) is None:
            raise HTTPException(503, "The paper bot runs in the live process: python -m wallet_tracker live")
        return live.bot

    @app.get("/api/bot")
    def bot_state() -> dict:
        return bot_or_503().snapshot()

    @app.put("/api/bot/settings")
    def bot_settings(body: dict = Body(...)) -> dict:
        try:
            return {"settings": bot_or_503().set_settings(body)}
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/bot/kill")
    def bot_kill(body: dict = Body(...)) -> dict:
        b = bot_or_503()
        b.kill(bool(body.get("on", True)))
        return {"killed": b.killed()}

    @app.post("/api/bot/resume")
    def bot_resume(body: dict = Body(...)) -> dict:
        b = bot_or_503()
        b.resume(str(body.get("wallet", "")).lower())
        return {"paused": b.paused()}

    @app.post("/api/bot/reset")
    def bot_reset(body: dict = Body(...)) -> dict:
        if body.get("confirm") != "reset":
            raise HTTPException(400, 'send {"confirm": "reset"} to wipe the paper account')
        b = bot_or_503()
        b.reset()
        return {"account": b.account()}

    @app.websocket("/ws/live")
    async def live_ws(ws: WebSocket) -> None:
        """Pushes new target fills to every viewer, and the order book and tape of the token the viewer focuses
        (the browser sends {"token": "<id>"}). Up to 4 updates a second."""
        import asyncio

        await ws.accept()
        if live is None:
            await ws.send_json({"type": "error", "detail": "The live view runs in its own process: python -m wallet_tracker live"})
            await ws.close()
            return
        cid = id(ws)
        seq, ver, token = live.seq, -1, None
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(ws.receive_json(), 0.25)
                    if isinstance(msg, dict) and "token" in msg:
                        token = str(msg["token"]) if msg["token"] else None
                        ver = -1
                        with live.lock:
                            if token:
                                live.focus[cid] = token
                            else:
                                live.focus.pop(cid, None)
                except asyncio.TimeoutError:
                    pass
                if live.seq != seq:
                    with live.lock:
                        new = [f for f in live.fills if f.get("seq", 0) > seq]
                        seq = live.seq
                    await ws.send_json({"type": "fills", "fills": new, "delays": live.delays()})
                if token and live.book_ver.get(token, 0) != ver:
                    v = live.token_view(token)
                    ver = v["ver"]
                    await ws.send_json({"type": "token", **v})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            with live.lock:
                live.focus.pop(cid, None)

    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            f = WEB_DIST / path
            if path and f.is_file() and WEB_DIST in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(WEB_DIST / "index.html")

    return app
