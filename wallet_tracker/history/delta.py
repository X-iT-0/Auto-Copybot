"""Wallet histories after the snapshot: new activity rows kept beside history_full.db (step 1 of docs/WALLET-TRACKER-DOCS.md, Part 5).

history_full.db holds one downloaded snapshot per wallet, complete up to its `fetched_at` (audit of 2 Dec 2026: 497,884
rows downloaded again, 0 missing, 0 extra). This file, data/history_delta.db, holds what came after, so the 24 GB snapshot
file is never rewritten:

- sync        per wallet, `synced_to`: the history is complete up to this time. It only ever moves forward, and only
              in the same transaction that stored the rows of a pull. No row yet means: complete up to the snapshot.
- delta       activity rows pulled after the snapshot. A pull asks for `start = synced_to - OVERLAP`, so pulls overlap
              on purpose (rows can show up in the API a little after their timestamp); the primary key drops the repeats.
              One transaction can hold identical fills, so repeats are counted, not just looked up: `seq` numbers the
              identical rows of one pull. A transaction's rows share one timestamp, so every pull that reaches that
              timestamp returns all of them and numbers them the same way.
- market_ids  one integer id per market, shared by every wallet, with a combo (parlay) flag.
- tokens      token id -> market and outcome. The live trade stream gives only a token id (its outcome_index is 999),
              so this is how a stream row is placed.

Readers use HistoryReader.rows(wallet): the snapshot rows and the delta rows, merged, oldest first, each row once.
"""

from __future__ import annotations

import collections
import sqlite3
import threading
import time
from pathlib import Path

DELTA_FILE = "history_delta.db"
OVERLAP = 600  # seconds re-read at the start of every pull

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync (
    wallet     TEXT PRIMARY KEY,
    synced_to  INTEGER NOT NULL,   -- complete up to this time (unix s); never decreases
    pulled_at  INTEGER,            -- when the last successful pull ran
    next_due   INTEGER,            -- when the next pull should run (the sync process, step 2)
    reason     TEXT,               -- why it is due: trade | new | retry | empty | catchup | sweep | resolved
    priority   INTEGER NOT NULL DEFAULT 9,
    tries      INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    skipped    TEXT,               -- not kept up to date, and why (rule R: rebate earner)
    capped     INTEGER NOT NULL DEFAULT 0,  -- 1: its full download stopped at MAX_PAGES (the oldest rows are missing)
    changed_at INTEGER             -- when a pull last stored new rows (wall clock at commit): what `refresh` recalculates
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS backfill (   -- older rows of wallets whose snapshot was capped (opt-in, sync --backfill-capped)
    wallet  TEXT PRIMARY KEY,
    end_ts  INTEGER NOT NULL,           -- rows at or before this time are still to load
    rows    INTEGER NOT NULL DEFAULT 0,
    done    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS sync_due ON sync (next_due, priority);
CREATE INDEX IF NOT EXISTS sync_pulled ON sync (pulled_at);
CREATE INDEX IF NOT EXISTS sync_err ON sync (wallet) WHERE last_error IS NOT NULL;
CREATE INDEX IF NOT EXISTS sync_skip ON sync (wallet) WHERE skipped IS NOT NULL;
CREATE TABLE IF NOT EXISTS sweep (      -- the order of the current catch-up / sweep pass (step 3), most recently active first
    ord        INTEGER PRIMARY KEY,
    wallet     TEXT NOT NULL UNIQUE,
    fetched_at INTEGER NOT NULL          -- complete up to here when it has no sync row yet (its snapshot time)
);
CREATE TABLE IF NOT EXISTS market_ids (
    id           INTEGER PRIMARY KEY,
    condition_id TEXT NOT NULL UNIQUE,
    is_combo     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token_id      TEXT PRIMARY KEY,
    market_id     INTEGER NOT NULL,
    outcome_index INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS delta (
    wallet        TEXT    NOT NULL,
    ts            INTEGER NOT NULL,
    type          TEXT    NOT NULL,
    side          TEXT    NOT NULL,   -- BUY | SELL | '' (not a trade)
    price         REAL    NOT NULL,
    size          REAL    NOT NULL,
    usdc          REAL    NOT NULL,
    market_id     INTEGER NOT NULL,   -- -1: no market (rewards, yield)
    outcome_index INTEGER NOT NULL,   -- -1: none given
    tx_hash       TEXT    NOT NULL,
    token_id      TEXT    NOT NULL,
    seq           INTEGER NOT NULL,   -- 0 for the first of identical rows, 1 for the next, ...
    PRIMARY KEY (wallet, tx_hash, type, side, token_id, outcome_index, price, size, usdc, ts, seq)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS delta_ts ON delta (ts);
"""


def is_combo(condition_id: str) -> bool:
    """Combo (parlay) markets have condition ids that end in a long run of zeros (seen on every combo market, 1 Dec 2026)."""
    return len(condition_id) > 40 and condition_id.endswith("0" * 20)


def _num(x) -> float:
    # The API's exact value, never rounded here: the snapshot rounds once to 4 decimals, and rounding twice
    # (0.1312499992 -> 0.13125 -> 0.1313) would no longer match it (found in the real-data check of 2 Dec 2026).
    return float(x or 0)


def _outcome(x) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return -1


def content_key(r: dict) -> tuple:
    """What a snapshot row and a delta row have in common, at the snapshot's precision (4 decimals)."""
    o = r.get("outcome_index")
    return (int(r["ts"]), r["type"], r["side"] or "", round(float(r["price"]), 4), round(float(r["size"]), 4),
            round(float(r["usdc"]), 4), r["condition_id"] or "", -1 if o is None else int(o))


class Delta:
    def __init__(self, path: Path | str, readonly: bool = False):
        path = Path(path)
        if readonly:
            self.db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False, timeout=60)
        else:
            self.db = sqlite3.connect(path, check_same_thread=False, timeout=60)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
            self._migrate()
        self.lock = threading.Lock()
        self._mid: dict[str, int] = {}

    def _migrate(self) -> None:
        """Files made before step 4 lack sync.changed_at: add it, and mark every wallet that already has new rows."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(sync)")}
        if "changed_at" not in cols:
            with self.db:
                self.db.execute("ALTER TABLE sync ADD COLUMN changed_at INTEGER")
                self.db.execute("UPDATE sync SET changed_at = COALESCE(pulled_at, synced_to) WHERE wallet IN (SELECT DISTINCT wallet FROM delta)")
        self.db.execute("CREATE INDEX IF NOT EXISTS sync_changed ON sync (changed_at)")

    # ------------------------------------------------ where to start

    def synced_to(self, wallet: str) -> int | None:
        with self.lock:  # one connection is shared by the sync threads: every use holds the lock
            r = self.db.execute("SELECT synced_to FROM sync WHERE wallet=?", (wallet,)).fetchone()
        return r[0] if r else None

    def start_for(self, wallet: str, fetched_at: int) -> int:
        """The `start` of the next pull: the time the history is complete to, minus the overlap."""
        return max(self.synced_to(wallet) or 0, int(fetched_at)) - OVERLAP

    # ------------------------------------------------ storing a pull

    def _market_id(self, cid: str) -> int:
        if not cid:
            return -1
        m = self._mid.get(cid)
        if m is None:
            self.db.execute("INSERT OR IGNORE INTO market_ids (condition_id, is_combo) VALUES (?,?)", (cid, int(is_combo(cid))))
            m = self.db.execute("SELECT id FROM market_ids WHERE condition_id=?", (cid,)).fetchone()[0]
            self._mid[cid] = m
        return m

    def append(self, wallet: str, api_rows: list[dict], pulled_to: int, seen: collections.Counter | None = None) -> int:
        """Store the rows of one pull (raw /activity rows) and move `synced_to` forward to `pulled_to`, the time the
        pull started, all in one transaction. Rows already stored are skipped. Returns the number of new rows.
        If anything fails, nothing is stored and `synced_to` stays where it was.
        `seen` carries the numbering of identical rows across the parts of one pull stored in several calls."""
        wallet = wallet.lower()
        rows = []
        for r in api_rows:  # convert everything first: a bad row fails before the transaction starts
            rows.append((int(r["timestamp"]), str(r.get("type") or ""), str(r.get("side") or ""), _num(r.get("price")),
                         _num(r.get("size")), _num(r.get("usdc_size")), str(r.get("condition_id") or ""),
                         _outcome(r.get("outcome_index")), str(r.get("transaction_hash") or ""), str(r.get("token_id") or "")))
        seen = collections.Counter() if seen is None else seen
        with self.lock:
            try:
                return self._store(wallet, rows, seen, int(pulled_to))
            except Exception:
                self._mid.clear()  # market ids made in the rolled-back transaction are gone
                raise

    def _store(self, wallet: str, rows: list[tuple], seen: collections.Counter, pulled_to: int) -> int:
        with self.db:
            added = 0
            for ts, typ, side, price, size, usdc, cid, o, tx, tok in rows:
                mid = self._market_id(cid)
                base = (tx, typ, side, tok, o, price, size, usdc, ts)
                seq = seen[base]
                seen[base] += 1
                added += self.db.execute("INSERT OR IGNORE INTO delta VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                         (wallet, ts, typ, side, price, size, usdc, mid, o, tx, tok, seq)).rowcount
                if tok and mid >= 0 and o >= 0:
                    self.db.execute("INSERT OR IGNORE INTO tokens VALUES (?,?,?)", (tok, mid, o))
            self.db.execute("""INSERT INTO sync (wallet, synced_to, pulled_at) VALUES (?,?,?)
                               ON CONFLICT(wallet) DO UPDATE SET synced_to = MAX(synced_to, excluded.synced_to),
                               pulled_at = excluded.pulled_at, tries = 0, last_error = NULL""", (wallet, pulled_to, pulled_to))
            if added:
                self.db.execute("UPDATE sync SET changed_at = ? WHERE wallet=?", (int(time.time()), wallet))
        return added

    def get_meta(self, key: str, default=None):
        import json

        with self.lock:
            r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, key: str, value) -> None:
        import json

        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))

    def changed_since(self, ts: int) -> list[tuple[str, int]]:
        """(wallet, changed_at) of every wallet that gained rows after `ts`, oldest change first."""
        with self.lock:
            return self.db.execute("SELECT wallet, changed_at FROM sync WHERE changed_at > ? AND skipped IS NULL ORDER BY changed_at",
                                   (ts,)).fetchall()

    def count(self, wallet: str) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM delta WHERE wallet=?", (wallet.lower(),)).fetchone()[0]

    # ------------------------------------------------ reading

    def rows(self, wallet: str) -> list[dict]:
        """This wallet's delta rows in the snapshot's row format (universe.decode_rows), oldest first."""
        q = """SELECT d.ts, d.type, d.side, d.price, d.size, d.usdc, COALESCE(m.condition_id, ''), d.outcome_index, d.tx_hash
               FROM delta d LEFT JOIN market_ids m ON m.id = d.market_id WHERE d.wallet=? ORDER BY d.ts"""
        with self.lock:
            got = self.db.execute(q, (wallet.lower(),)).fetchall()
        return [{"ts": ts, "type": t, "side": s, "price": p, "size": sz, "usdc": u, "condition_id": c,
                 "outcome_index": None if o < 0 else o, "tx_hash": tx}
                for ts, t, s, p, sz, u, c, o, tx in got]

    def token(self, token_id: str) -> tuple[str, int] | None:
        """(condition_id, outcome_index) of a token, once any pull has seen it."""
        with self.lock:
            r = self.db.execute("SELECT m.condition_id, t.outcome_index FROM tokens t JOIN market_ids m ON m.id = t.market_id "
                                "WHERE t.token_id=?", (str(token_id),)).fetchone()
        return (r[0], r[1]) if r else None


def merge(snapshot: list[dict], fetched_at: int | None, delta: list[dict]) -> list[dict]:
    """Snapshot rows plus delta rows, each row once, oldest first.

    A delta row after `fetched_at` is new by definition (the snapshot was saved after its last row). A delta row at or
    before it may already be in the snapshot (the overlap of the first pull); it is dropped only as many times as the
    snapshot holds that same row, so identical fills are never lost and a row the API indexed late is kept."""
    if not delta:
        return snapshot
    early = [r for r in delta if fetched_at is not None and r["ts"] <= fetched_at]
    late = [r for r in delta if fetched_at is None or r["ts"] > fetched_at]
    keep = []
    if early:
        lo = min(r["ts"] for r in early)
        have = collections.Counter(content_key(r) for r in snapshot if r["ts"] >= lo)
        for r in early:
            k = content_key(r)
            if have[k] > 0:
                have[k] -= 1
            else:
                keep.append(r)
    out = snapshot + keep + late
    out.sort(key=lambda r: r["ts"])  # stable: snapshot order is kept inside one second
    return out


class HistoryReader:
    """One wallet's whole history: the history_full.db snapshot plus history_delta.db, merged. Read-only.
    Works without the delta file (snapshot only), so readers can switch to it before the sync process runs."""

    def __init__(self, hist_path: Path | str, delta_path: Path | str | None = None):
        hist_path = Path(hist_path)
        self.hist = sqlite3.connect(f"file:{hist_path.as_posix()}?mode=ro", uri=True, check_same_thread=False, timeout=60)
        delta_path = Path(delta_path) if delta_path else hist_path.parent / DELTA_FILE
        self.delta = Delta(delta_path, readonly=True) if delta_path.exists() else None

    def rows(self, wallet: str) -> list[dict] | None:
        """None when the wallet has no stored history (not loaded, failed or skipped)."""
        from .universe import decode_rows

        wallet = wallet.lower()
        r = self.hist.execute("SELECT fetched_at, data FROM hist WHERE wallet=?", (wallet,)).fetchone()
        snap = decode_rows(r[1]) if r and r[1] else []
        d = self.delta.rows(wallet) if self.delta else []
        if r is None and not d:
            return None
        return merge(snap, r[0] if r else None, d)

    def version(self, wallet: str) -> int | None:
        """Changes whenever the wallet's rows change: the later of its snapshot time and its last pull that stored rows.
        Derived tables keep it per wallet (hist_at) to tell which wallets to recalculate."""
        wallet = wallet.lower()
        r = self.hist.execute("SELECT fetched_at FROM hist WHERE wallet=?", (wallet,)).fetchone()
        c = None
        if self.delta:
            with self.delta.lock:
                x = self.delta.db.execute("SELECT changed_at FROM sync WHERE wallet=?", (wallet,)).fetchone()
            c = x[0] if x else None
        vals = [v for v in ((r[0] if r else None), c) if v is not None]
        return max(vals) if vals else None

    def close(self) -> None:
        self.hist.close()
        if self.delta:
            self.delta.db.close()

    def as_of(self, wallet: str) -> int | None:
        """The time the wallet's history is complete to: the later of its snapshot and its last pull."""
        wallet = wallet.lower()
        r = self.hist.execute("SELECT fetched_at FROM hist WHERE wallet=?", (wallet,)).fetchone()
        s = self.delta.synced_to(wallet) if self.delta else None
        vals = [v for v in ((r[0] if r else None), s) if v is not None]
        return max(vals) if vals else None


def stamps(data_dir: Path | str) -> dict[str, int]:
    """wallet -> version (HistoryReader.version) of every wallet with a usable history: the loaded snapshots (not failed,
    not skipped, with rows), plus every wallet the sync process stored rows for, minus those it skipped (rule R)."""
    data_dir = Path(data_dir)
    h = sqlite3.connect(f"file:{(data_dir / 'history_full.db').as_posix()}?mode=ro", uri=True)
    try:
        out = dict(h.execute("SELECT wallet, fetched_at FROM hist WHERE error IS NULL AND skipped IS NULL AND rows > 0"))
    finally:
        h.close()
    p = data_dir / DELTA_FILE
    if p.exists():
        d = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            for w, c, skipped in d.execute("SELECT wallet, changed_at, skipped FROM sync WHERE changed_at IS NOT NULL OR skipped IS NOT NULL"):
                if skipped:
                    out.pop(w, None)
                elif c is not None:
                    out[w] = max(out.get(w, 0), c)
        finally:
            d.close()
    return out
