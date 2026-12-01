"""COPY-M0112 v2, stage 0: the universe of wallets, i.e. every address that has ever traded on Polymarket.

The tracker only sees wallets that trade while it runs. Polymarket's all-time leaderboard, sorted by volume, can be
paged to its end (cursor pages of 1,000), and it lists every trader with its all-time PnL and volume. Walking it
fills data/universe.db. The walk saves its cursor after every page, so it resumes where it stopped.

Stored per wallet: address, all-time PnL, all-time volume, rank on the board, and when it was seen. Display names
and profile images are not stored.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from ..polymarket.client import Client

SCHEMA = """
CREATE TABLE IF NOT EXISTS board (
    wallet     TEXT NOT NULL,
    board      TEXT NOT NULL,      -- e.g. all:VOLUME
    rank       INTEGER,
    pnl        REAL,
    volume     REAL,
    seen_at    INTEGER NOT NULL,
    PRIMARY KEY (wallet, board)
);
CREATE INDEX IF NOT EXISTS board_rank ON board (board, rank);
CREATE TABLE IF NOT EXISTS walks (
    board      TEXT PRIMARY KEY,
    cursor     TEXT,               -- next page; NULL once the walk reached the end
    pages      INTEGER NOT NULL DEFAULT 0,
    rows       INTEGER NOT NULL DEFAULT 0,
    started_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0
);
"""


class Universe:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=60)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def walk_state(self, board: str) -> dict | None:
        r = self.db.execute("SELECT cursor, pages, rows, done FROM walks WHERE board=?", (board,)).fetchone()
        return {"cursor": r[0], "pages": r[1], "rows": r[2], "done": bool(r[3])} if r else None

    def save_page(self, board: str, rows: list[dict], cursor: str | None, now: int) -> None:
        data = [(str(r["user_id"]).lower(), board, r.get("rank"), r.get("pnl"), r.get("volume"), now) for r in rows if r.get("user_id")]
        with self.lock, self.db:
            self.db.executemany(
                "INSERT INTO board (wallet, board, rank, pnl, volume, seen_at) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(wallet, board) DO UPDATE SET rank=excluded.rank, pnl=excluded.pnl, volume=excluded.volume, seen_at=excluded.seen_at",
                data)
            self.db.execute(
                "INSERT INTO walks (board, cursor, pages, rows, started_at, updated_at, done) VALUES (?,?,1,?,?,?,?) "
                "ON CONFLICT(board) DO UPDATE SET cursor=excluded.cursor, pages=pages+1, rows=rows+excluded.rows, updated_at=excluded.updated_at, done=excluded.done",
                (board, cursor, len(data), now, now, int(cursor is None)))

    def restart(self, board: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM walks WHERE board=?", (board,))

    def counts(self) -> dict:
        out = {b: n for b, n in self.db.execute("SELECT board, COUNT(*) FROM board GROUP BY board")}
        out["wallets"] = self.db.execute("SELECT COUNT(DISTINCT wallet) FROM board").fetchone()[0]
        return out


def walk(uni: Universe, client: Client, period: str = "all", sort_by: str = "VOLUME", restart: bool = False,
         max_pages: int | None = None, report: float = 30.0, stop: threading.Event | None = None) -> dict:
    """Page through one leaderboard to its end (or `max_pages`), saving each page and the cursor after it."""
    board = f"{period}:{sort_by}"
    if restart:
        uni.restart(board)
    st = uni.walk_state(board)
    if st and st["done"]:
        return {"board": board, "status": "already complete", **st}
    cursor = st["cursor"] if st else None
    pages, t0, last = 0, time.time(), time.time()
    while not (stop and stop.is_set()):
        params = {"time_period": period, "sort_by": sort_by, "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        d = client.get("leaderboard", **params)
        rows = d.get("data") or []
        cursor = (d.get("pagination") or {}).get("next_cursor") or None
        if not rows:
            cursor = None
        uni.save_page(board, rows, cursor, int(time.time()))
        pages += 1
        if time.time() - last >= report:
            last = time.time()
            s = uni.walk_state(board)
            print(f"universe | {board}: {s['rows']:,} rows in {s['pages']:,} pages, last rank {rows[-1].get('rank') if rows else '-'}, "
                  f"{pages / (time.time() - t0) * 60:.0f} pages/min", flush=True)
        if cursor is None or (max_pages and pages >= max_pages):
            break
    return {"board": board, "status": "complete" if cursor is None else "paused", **(uni.walk_state(board) or {})}


# ---------------------------------------------------------------- full history (stage 0, second part)

HIST_SCHEMA = """
CREATE TABLE IF NOT EXISTS hist (
    wallet     TEXT PRIMARY KEY,
    fetched_at INTEGER NOT NULL,
    first_ts   INTEGER,            -- the wallet's first activity row (NULL: none)
    last_ts    INTEGER,
    rows       INTEGER NOT NULL,
    capped     INTEGER NOT NULL,   -- 1: stopped at MAX_PAGES, the oldest rows are missing
    counts     TEXT NOT NULL,      -- JSON rows per activity type
    data       BLOB NOT NULL,      -- zlib JSON {"cids": [...], "r": [[ts, type, side, price, size, usdc, cid#, outcome_index], ...]}
    error      TEXT,
    skipped    TEXT                -- why the history was not loaded, e.g. "rebate earner (42% of PnL)"
);
CREATE TABLE IF NOT EXISTS market_meta (
    condition_id TEXT PRIMARY KEY,
    title        TEXT,
    slug         TEXT,
    event_slug   TEXT
);
"""
TYPES = ["TRADE", "REDEEM", "MERGE", "SPLIT", "CONVERSION", "REWARD", "YIELD", "MAKER_REBATE", "TAKER_REBATE"]
MAX_PAGES = 500  # 500,000 rows; beyond that it is a bot or market maker, kept with capped=1
REBATE_CHECK_PAGES = 5  # a wallet with more pages than this gets its rebate share checked (one extra call)
REBATE_MAX = 0.05  # rule R: rebate earners are ignored entirely (decision of 29 Nov 2026)
KEEP_FIELDS = ("timestamp", "type", "side", "price", "size", "usdc_size", "condition_id", "outcome_index", "title", "slug", "event_slug")


def rebate_share(client: Client, wallet: str) -> float:
    """Share of the wallet's PnL that came from maker/taker rebates (the same measure as rule R)."""
    pnl = (client.user_stats(wallet) or {}).get("all_time_pnl") or {}
    reb = float(pnl.get("maker_rebate") or 0) + float(pnl.get("taker_rebate") or 0)
    real = abs(float(pnl.get("realized_pnl") or 0))
    return reb / (real + reb) if real + reb > 0 else 0.0


def encode_rows(rows: list[dict]) -> tuple[bytes, dict]:
    """Activity rows, oldest first, in a compact form; market titles go to market_meta instead of every row."""
    import json
    import zlib

    cids: dict[str, int] = {}
    meta: dict[str, tuple] = {}
    out = []
    for r in sorted(rows, key=lambda r: int(r.get("timestamp") or 0)):
        t = r.get("type") or ""
        cid = r.get("condition_id") or ""
        if cid and cid not in meta:
            meta[cid] = (r.get("title") or "", r.get("slug") or "", r.get("event_slug") or "")
        out.append([int(r.get("timestamp") or 0), TYPES.index(t) if t in TYPES else t, {"BUY": 1, "SELL": 0}.get(r.get("side") or "", -1),
                    round(float(r.get("price") or 0), 4), round(float(r.get("size") or 0), 4), round(float(r.get("usdc_size") or 0), 4),
                    cids.setdefault(cid, len(cids)) if cid else -1, r.get("outcome_index")])
    blob = zlib.compress(json.dumps({"cids": list(cids), "r": out}, separators=(",", ":")).encode(), 6)
    return blob, meta


def decode_rows(blob: bytes) -> list[dict]:
    import json
    import zlib

    d = json.loads(zlib.decompress(blob))
    cids = d["cids"]
    return [{"ts": ts, "type": TYPES[t] if isinstance(t, int) else t, "side": {1: "BUY", 0: "SELL"}.get(s, ""), "price": p, "size": sz,
             "usdc": u, "condition_id": cids[c] if c >= 0 else "", "outcome_index": o} for ts, t, s, p, sz, u, c, o in d["r"]]


class History:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(Path(path), check_same_thread=False, timeout=60)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(HIST_SCHEMA)
        self.lock = threading.Lock()

    def done(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT wallet FROM hist WHERE error IS NULL")}

    def skip(self, wallet: str, why: str, now: int) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO hist (wallet, fetched_at, rows, capped, counts, data, skipped) VALUES (?,?,0,0,'{}',x'',?)",
                            (wallet, now, why))

    def save(self, wallet: str, rows: list[dict], capped: bool, now: int) -> None:
        import collections
        import json

        blob, meta = encode_rows(rows)
        ts = [int(r.get("timestamp") or 0) for r in rows]
        counts = dict(collections.Counter(r.get("type") or "" for r in rows))
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO hist VALUES (?,?,?,?,?,?,?,?,NULL,NULL)",
                            (wallet, now, min(ts) if ts else None, max(ts) if ts else None, len(rows), int(capped), json.dumps(counts), blob))
            self.db.executemany("INSERT OR IGNORE INTO market_meta VALUES (?,?,?,?)", [(c, *m) for c, m in meta.items()])

    def fail(self, wallet: str, err: str, now: int) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO hist (wallet, fetched_at, rows, capped, counts, data, error) VALUES (?,?,0,0,'{}',x'',?)",
                            (wallet, now, err[:300]))

    def counts(self) -> dict:
        r = self.db.execute("SELECT COUNT(*), COALESCE(SUM(rows),0), COALESCE(SUM(capped),0), COALESCE(SUM(error IS NOT NULL),0), "
                            "COALESCE(SUM(skipped IS NOT NULL),0), COALESCE(SUM(LENGTH(data)),0) FROM hist").fetchone()
        return {"wallets": r[0], "rows": r[1], "capped": r[2], "errors": r[3], "skipped": r[4], "mb": round(r[5] / 1e6, 1)}


def queue(uni: Universe, extra: list[str], done: set[str], min_volume: float = 0.0) -> list[str]:
    """Wallets to load, biggest all-time volume first, then wallets the tracker knows that the board doesn't list yet."""
    order = [w for (w,) in uni.db.execute("SELECT wallet FROM board WHERE board='all:VOLUME' AND volume>=? ORDER BY volume DESC", (min_volume,)) if w not in done]
    seen = set(order) | done
    return order + [w for w in extra if w not in seen]


def load_histories(hist: History, client: Client, wallets: list[str], threads: int = 8, report: float = 60.0,
                   stop: threading.Event | None = None) -> dict:
    """Fetch each wallet's whole activity history (from its first row) and store it. Resumable: done wallets are skipped."""
    from concurrent.futures import ThreadPoolExecutor

    stats = {"done": 0, "rows": 0, "errors": 0, "skipped": 0}
    t0 = last = time.time()
    it = iter(wallets)
    lock = threading.Lock()

    def one() -> None:
        nonlocal last
        while not (stop and stop.is_set()):
            with lock:
                w = next(it, None)
            if w is None:
                return
            try:
                rows, pages, capped, skipped = [], 0, False, None
                for page in client.pages("activity", user=w, start=1):
                    rows += [{k: r.get(k) for k in KEEP_FIELDS} for r in page]
                    pages += 1
                    if pages == REBATE_CHECK_PAGES:
                        share = rebate_share(client, w)
                        if share > REBATE_MAX:
                            skipped = f"rebate earner ({share:.0%} of PnL)"
                            break
                    if pages >= MAX_PAGES:
                        capped = True
                        break
                if skipped:
                    hist.skip(w, skipped, int(time.time()))
                else:
                    hist.save(w, rows, capped, int(time.time()))
                with lock:
                    stats["skipped" if skipped else "done"] += 1
                    stats["rows"] += 0 if skipped else len(rows)
            except Exception as e:  # noqa: BLE001  (one wallet's failure must not stop the load; it is retried next run)
                hist.fail(w, str(e), int(time.time()))
                with lock:
                    stats["errors"] += 1
            with lock:
                if time.time() - last >= report:
                    last = time.time()
                    el = time.time() - t0
                    handled = stats["done"] + stats["errors"] + stats["skipped"]
                    left = len(wallets) - handled
                    rate = handled / el
                    print(f"history | {stats['done']:,} loaded, {stats['skipped']:,} rebate earners skipped, {stats['errors']:,} errors, {stats['rows']:,} rows, {rate * 60:,.0f} wallets/min, "
                          f"{left:,} left (~{left / rate / 3600 if rate else 0:,.1f} h), last {w[:10]}", flush=True)

    with ThreadPoolExecutor(threads) as ex:
        futures = [ex.submit(one) for _ in range(threads)]
    for f in futures:
        f.result()  # surface a crash in a worker instead of losing it
    return stats
