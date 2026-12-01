"""SQLite store: wallets and their latest metrics, Gamma event categories, run status.

The rules-only version also kept `trades` and `events` tables and rule columns; they stay in the
schema so older databases open unchanged, but nothing writes them any more.

The `wallets` table doubles as the work queue: a row is due when `next_check_at <= now`.
One connection, guarded by a lock; WAL mode so the API/UI process can read while the tracker writes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .metrics import WalletMetrics

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (
    wallet          TEXT PRIMARY KEY,
    source          TEXT NOT NULL,              -- feed | leaderboard | manual
    first_seen      INTEGER NOT NULL,
    last_trade_ts   INTEGER,                    -- latest trade seen in the live feed
    status          TEXT NOT NULL,              -- pending | qualified | rejected | error
    permanent       INTEGER NOT NULL DEFAULT 0, -- 1 = failed a rule that can never pass again
    priority        INTEGER NOT NULL DEFAULT 2, -- 0 qualified re-check, 1 new from feed, 2 seed/scheduled
    next_check_at   INTEGER,                    -- NULL = not scheduled
    evaluated_at    INTEGER,
    complete        INTEGER,
    failed          TEXT,                       -- comma list of failed rule ids
    grp             TEXT,                       -- Fresh | Middle | Old when qualified
    created_ts      INTEGER,
    age_days        REAL,
    closed_count    INTEGER,
    total_pnl       REAL,
    win_rate        REAL,
    max_drawdown    REAL,
    pnl_per_volume  REAL,
    volume_usdc     REAL,
    max_buy         REAL,
    losing_streak   INTEGER,
    day_run         INTEGER,                    -- longest run of consecutive trading days (C9)
    days_30         INTEGER,                    -- trading days in the last 30 days (C9, Old)
    results_json    TEXT,
    positions_json  TEXT,                       -- closed positions, kept only for qualified wallets
    qualified_since INTEGER,
    errors          INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT
);
CREATE INDEX IF NOT EXISTS wallets_due ON wallets(next_check_at, priority);
CREATE INDEX IF NOT EXISTS wallets_status ON wallets(status, grp);

CREATE TABLE IF NOT EXISTS trades (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    wallet        TEXT NOT NULL,
    ts            INTEGER NOT NULL,
    side          TEXT, price REAL, size REAL, usdc REAL,
    title         TEXT, slug TEXT, event_slug TEXT, outcome TEXT,
    condition_id  TEXT, token_id TEXT, tx_hash TEXT
);
CREATE INDEX IF NOT EXISTS trades_wallet_ts ON trades(wallet, ts);
CREATE INDEX IF NOT EXISTS trades_ts ON trades(ts);

CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      INTEGER NOT NULL,
    kind    TEXT NOT NULL,    -- qualified | dropped | trade
    wallet  TEXT NOT NULL,
    payload TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS markets (      -- resolved markets from Gamma (copycheck/replay.py); they never change
    condition_id TEXT PRIMARY KEY,
    closed_ts    INTEGER,
    prices       TEXT NOT NULL,             -- JSON payout per share of each outcome
    neg_risk_id  TEXT
);

CREATE TABLE IF NOT EXISTS copy_checks (   -- latest copy-trading check of each candidate wallet
    wallet       TEXT PRIMARY KEY,
    checked_at   INTEGER NOT NULL,
    next_at      INTEGER NOT NULL,
    settings_key TEXT NOT NULL,             -- settings the check ran with; a change re-queues it
    failed       INTEGER,                   -- checks failed (NULL when the check itself errored)
    na           INTEGER,
    score        REAL,                      -- copy PnL 30d / copy max drawdown
    copy_pnl     REAL,
    copy_mdd     REAL,
    win_rate     REAL,
    edge         REAL,
    avg_entry    REAL,
    max_entry    REAL,
    streak       INTEGER,
    active_days  INTEGER,
    positions    INTEGER,
    report       TEXT,
    error        TEXT
);
CREATE INDEX IF NOT EXISTS copy_failed ON copy_checks(settings_key, failed);

CREATE TABLE IF NOT EXISTS event_categories (
    event_id TEXT PRIMARY KEY,
    cats     TEXT NOT NULL      -- comma list of category tag slugs, '' for none
);
"""

# Dashboard metrics (tracker/metrics.py), added after the rules-only version; older databases lack them.
METRIC_COLUMNS = {
    "metrics_at": "INTEGER",      # when the metrics below were loaded; NULL = never
    "cash": "REAL",
    "open_value": "REAL",
    "trade_count": "INTEGER",
    "market_count": "INTEGER",
    "open_count": "INTEGER",
    "avg_bet": "REAL",
    "categories": "TEXT",         # ',sports,politics,' so a category filter is one LIKE
    "cat_json": "TEXT",           # {"sports": 12, ...} markets per category
    "truncated": "INTEGER",
}


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.executescript(SCHEMA)
            have = {r[1] for r in self.db.execute("PRAGMA table_info(wallets)")}
            for col, kind in {"day_run": "INTEGER", "days_30": "INTEGER", **METRIC_COLUMNS}.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE wallets ADD COLUMN {col} {kind}")
            self.db.execute("CREATE INDEX IF NOT EXISTS wallets_metrics ON wallets(metrics_at)")
            self.db.execute("CREATE INDEX IF NOT EXISTS wallets_last_trade ON wallets(last_trade_ts)")

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------ queue

    def see_wallet(self, wallet: str, source: str, trade_ts: int | None, now: int) -> sqlite3.Row | None:
        """Record a sighting. Inserts unknown wallets as due; returns the existing row (before update) or None if new."""
        with self.lock:
            row = self.db.execute("SELECT * FROM wallets WHERE wallet=?", (wallet,)).fetchone()
            if row is None:
                self.db.execute(
                    "INSERT INTO wallets(wallet, source, first_seen, last_trade_ts, status, priority, next_check_at) VALUES (?,?,?,?, 'pending', ?, ?)",
                    (wallet, source, now, trade_ts, 1 if source == "feed" else 2, now),
                )
                return None
            if trade_ts and (row["last_trade_ts"] or 0) < trade_ts:
                self.db.execute("UPDATE wallets SET last_trade_ts=? WHERE wallet=?", (trade_ts, wallet))
            return row

    def schedule(self, wallet: str, at: int, priority: int) -> None:
        """Move a check earlier (never later) and raise its priority."""
        with self.lock:
            self.db.execute(
                "UPDATE wallets SET next_check_at = CASE WHEN next_check_at IS NULL OR next_check_at > ? THEN ? ELSE next_check_at END,"
                " priority = MIN(priority, ?) WHERE wallet=?",
                (at, at, priority, wallet),
            )

    def due(self, now: int, limit: int, exclude: set[str]) -> list[sqlite3.Row]:
        with self.lock:
            rows = self.db.execute(
                "SELECT wallet, last_trade_ts, status, metrics_at FROM wallets WHERE next_check_at <= ? ORDER BY priority, next_check_at LIMIT ?",
                (now, limit + len(exclude)),
            ).fetchall()
        return [r for r in rows if r["wallet"] not in exclude][:limit]

    def backlog(self, now: int) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM wallets WHERE next_check_at <= ?", (now,)).fetchone()[0]

    # ------------------------------------------------ results

    def save_metrics(self, m: WalletMetrics, next_check_at: int | None) -> None:
        with self.lock:
            if self.db.execute("SELECT 1 FROM wallets WHERE wallet=?", (m.wallet,)).fetchone() is None:
                self.db.execute("INSERT INTO wallets(wallet, source, first_seen, status) VALUES (?, 'manual', ?, 'pending')", (m.wallet, m.evaluated_at))
            self.db.execute(
                """UPDATE wallets SET status='scored', priority=2, next_check_at=?, metrics_at=?, evaluated_at=?, created_ts=?, age_days=?,
                   last_trade_ts = MAX(COALESCE(last_trade_ts, 0), COALESCE(?, 0)), cash=?, open_value=?, volume_usdc=?, trade_count=?,
                   market_count=?, closed_count=?, open_count=?, avg_bet=?, total_pnl=?, win_rate=?, max_drawdown=?, categories=?, cat_json=?,
                   truncated=?, errors=0, last_error=NULL WHERE wallet=?""",
                (next_check_at, m.evaluated_at, m.evaluated_at, m.created_ts, m.age_days, m.last_trade_ts, m.cash, m.open_value, m.volume_usdc,
                 m.trade_count, m.market_count, m.closed_count, m.open_count, m.avg_bet, m.pnl, m.win_rate, m.max_drawdown,
                 "," + ",".join(m.categories) + "," if m.categories else "", json.dumps(m.categories), int(m.truncated), m.wallet),
            )

    def schedule_unscored(self, now: int) -> int:
        """Queue every wallet that has no metrics yet (all of them, on a database from the rules-only version)."""
        with self.lock:
            return self.db.execute(
                "UPDATE wallets SET next_check_at=? WHERE metrics_at IS NULL AND (next_check_at IS NULL OR next_check_at > ?)", (now, now)
            ).rowcount

    def schedule_stale_metrics(self, now: int, version: int) -> int:
        """Once per metrics version: queue every wallet with stored metrics, so all numbers use the current definitions."""
        if self.get_meta("metrics_version", 1) >= version:
            return 0
        with self.lock:
            n = self.db.execute("UPDATE wallets SET next_check_at=? WHERE metrics_at IS NOT NULL", (now,)).rowcount
        self.set_meta("metrics_version", version)
        return n

    def event_categories(self, ids: list[str]) -> dict[str, tuple[str, ...]]:
        out: dict[str, tuple[str, ...]] = {}
        with self.lock:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                for r in self.db.execute(f"SELECT event_id, cats FROM event_categories WHERE event_id IN ({','.join('?' * len(chunk))})", chunk):
                    out[r[0]] = tuple(c for c in r[1].split(",") if c)
        return out

    def save_event_categories(self, cats: dict[str, tuple[str, ...]]) -> None:
        with self.lock:
            self.db.executemany("INSERT OR REPLACE INTO event_categories(event_id, cats) VALUES (?,?)", [(k, ",".join(v)) for k, v in cats.items()])

    def save_error(self, wallet: str, error: str, retry_at: int) -> None:
        with self.lock:
            self.db.execute(
                "UPDATE wallets SET status = CASE WHEN status IN ('qualified', 'scored') THEN status ELSE 'error' END, errors=errors+1, last_error=?, next_check_at=? WHERE wallet=?",
                (error[:500], retry_at, wallet),
            )

    # ------------------------------------------------ meta

    # ------------------------------------------------ copy-trading checks (copycheck/replay.py)

    def copy_settings(self) -> dict:
        from ..copycheck.replay import DEFAULT_SETTINGS

        return {**DEFAULT_SETTINGS, **(self.get_meta("copy_settings") or {})}

    @staticmethod
    def stage1_sql(now: int, s: dict, alias: str = "w") -> tuple[str, list]:
        """Stage 1 of the copy check, as a WHERE fragment on the wallets table (shared with the API)."""
        a = alias
        return (
            f"{a}.metrics_at IS NOT NULL AND {a}.last_trade_ts >= ? AND {a}.total_pnl > 0 AND {a}.avg_bet >= ? "
            f"AND COALESCE({a}.trade_count, 0) <= 200 * MAX(COALESCE({a}.age_days, 1), 1)",
            [now - 2 * 86_400, s["ratio"] * s["min_order"]],
        )

    def copy_due(self, now: int, limit: int, exclude: set[str], s: dict, key: str) -> list[str]:
        """Stage 1: wallets worth a deep check (traded in 2 days, PnL above 0, average bet copyable at the ratio,
        not an obvious bot), whose check is missing, a day old, or ran with other settings. Never-checked first."""
        stage1, stage1_args = self.stage1_sql(now, s)
        with self.lock:
            rows = self.db.execute(
                f"""SELECT w.wallet FROM wallets w LEFT JOIN copy_checks c ON c.wallet = w.wallet
                   WHERE {stage1} AND (c.wallet IS NULL OR c.next_at <= ? OR c.settings_key != ?)
                   ORDER BY c.wallet IS NOT NULL, w.total_pnl DESC LIMIT ?""",
                (*stage1_args, now, key, limit + len(exclude)),
            ).fetchall()
        return [r[0] for r in rows if r[0] not in exclude][:limit]

    def save_copy(self, report: dict, key: str, next_at: int) -> None:
        s = report["summary"]
        with self.lock:
            self.db.execute(
                """INSERT OR REPLACE INTO copy_checks(wallet, checked_at, next_at, settings_key, failed, na, score, copy_pnl, copy_mdd,
                   win_rate, edge, avg_entry, max_entry, streak, active_days, positions, report, error)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
                (report["wallet"], report["checked_at"], next_at, key, s["failed"], s["na"], s["score"], s["copy_pnl"], s["copy_mdd"],
                 s["win_rate"], s["edge"], s["avg_entry"], s["max_entry"], s["streak"], s["active_days"], s["positions"], json.dumps(report)),
            )

    def save_copy_error(self, wallet: str, error: str, now: int, key: str, retry_at: int) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO copy_checks(wallet, checked_at, next_at, settings_key, error) VALUES (?,?,?,?,?)
                   ON CONFLICT(wallet) DO UPDATE SET next_at=excluded.next_at, error=excluded.error,
                     -- a result from other settings is no longer valid; the new key stops an immediate retry loop
                     failed=CASE WHEN settings_key=excluded.settings_key THEN failed END,
                     report=CASE WHEN settings_key=excluded.settings_key THEN report END,
                     settings_key=excluded.settings_key""",
                (wallet, now, retry_at, key, error[:500]),
            )

    def markets(self, cids: list[str]):
        from ..copycheck.replay import Market

        out = {}
        with self.lock:
            for i in range(0, len(cids), 500):
                chunk = cids[i : i + 500]
                for r in self.db.execute(f"SELECT * FROM markets WHERE condition_id IN ({','.join('?' * len(chunk))})", chunk):
                    out[r["condition_id"]] = Market(r["condition_id"], True, r["closed_ts"], json.loads(r["prices"]), r["neg_risk_id"])
        return out

    def save_markets(self, ms) -> None:
        with self.lock:
            self.db.executemany("INSERT OR REPLACE INTO markets VALUES (?,?,?,?)", [(m.cid, m.closed_ts, json.dumps(m.prices), m.neg_risk_id) for m in ms])

    def set_meta(self, key: str, value) -> None:
        with self.lock:
            self.db.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def get_meta(self, key: str, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def counts(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT status, COUNT(*) n FROM wallets GROUP BY status").fetchall()
        out: dict = {"total": 0}
        for r in rows:
            out["total"] += r["n"]
            out[r["status"]] = out.get(r["status"], 0) + r["n"]
        return out
