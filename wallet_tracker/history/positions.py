"""Open positions and the resolution trigger (step 5 of docs/WALLET-TRACKER-DOCS.md, Part 5).

A wallet that holds a market but does not trade gains no rows when the market resolves, so `refresh` (step 4) had no
reason to recalculate it: its grid, timeline and copy decision kept the position open until the nightly rebuild.
This file, data/positions.db, holds what is needed to act on a resolution:

- open_positions  (market, wallet) for every position the history leaves unsettled (timeline.positions: no market
                  result, no redeem, not sold). Kept current by `refresh` for every wallet it recalculates; filled once
                  in full by `python -m wallet_tracker positions --build` (~15 min).
- pos_wallets     the history version (HistoryReader.version) each wallet's rows were built from.
- followups       pulls the sync process queues (reason "resolved"): a holder of a resolved market 1 hour, 1 day and
                  7 days after `refresh` saw the result, for its redeem rows.
- meta            "marks": per markets file, the highest rowid already acted on. New results are the rows above it.
- recalc_queue    wallets to recalculate although their history did not change (a calculation changed), QUEUE_PER_ROUND
                  a round: `python -m wallet_tracker refresh --requeue-type REFERRAL_REWARD`.

Where results come from: the markets tables of tracker.db and m0112.db (looked up by copy checks and the model) and
resolutions.db (results read from redeem rows). `refresh` adds to resolutions.db the results it reads from the redeem
rows the sync process stores, so a market is caught once anyone redeems it (about 29,600 markets had redeems in one
day, against about 8,000 new rows in the other two tables).
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

FILE = "positions.db"
MARKET_FILES = ("tracker.db", "m0112.db", "resolutions.db")
FOLLOWUPS = (3600, 86400, 7 * 86400)  # after the result is seen
KEEP_FOLLOWUPS = 3 * 86400  # rows due longer ago than this are removed (the sync process has read them)

SCHEMA = """
CREATE TABLE IF NOT EXISTS open_positions (
    cid    TEXT NOT NULL,
    wallet TEXT NOT NULL,
    PRIMARY KEY (cid, wallet)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS open_positions_wallet ON open_positions (wallet);
CREATE TABLE IF NOT EXISTS pos_wallets (
    wallet  TEXT PRIMARY KEY,
    hist_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS followups (
    due    INTEGER NOT NULL,
    wallet TEXT NOT NULL,
    PRIMARY KEY (due, wallet)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS recalc_queue (   -- wallets `refresh` recalculates although their history did not change
    wallet   TEXT PRIMARY KEY,               -- (a calculation changed, e.g. referral rewards counted from 2 Dec 2026)
    reason   TEXT NOT NULL,
    added_at INTEGER NOT NULL
) WITHOUT ROWID;
"""


def open_markets(pos: list[dict]) -> list[str]:
    """The markets of the positions timeline.positions() left unsettled."""
    return sorted({p["cid"] for p in pos if p["settled"] is None})


def unknown_redeems(rows: list[dict], markets: dict) -> list[tuple]:
    """(cid, outcome, payout per share, ts) of the redeem rows of markets without a known result."""
    out = []
    for r in rows:
        if r["type"] != "REDEEM":
            continue
        c, o, size = r["condition_id"], r["outcome_index"], r["size"]
        if c and c not in markets and o in (0, 1) and size and size > 0:
            out.append((c, o, (r["usdc"] or 0) / size, r["ts"]))
    return out


# ---------------------------------------------------------------- the markets files


def market_marks(data_dir: Path) -> dict[str, int]:
    """The highest rowid of each markets table (rows are only added or replaced, so a new result gets a higher one)."""
    out = {}
    for f in MARKET_FILES:
        p = Path(data_dir) / f
        try:
            c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
            try:
                out[f] = c.execute("SELECT COALESCE(MAX(rowid), 0) FROM markets").fetchone()[0]
            finally:
                c.close()
        except sqlite3.Error:
            out[f] = 0
    return out


def new_markets(data_dir: Path, since: dict[str, int], upto: dict[str, int]) -> set[str]:
    """Markets whose row was added after `since` (and at or before `upto`)."""
    out: set[str] = set()
    for f in MARKET_FILES:
        a, b = since.get(f, 0), upto.get(f, 0)
        if b <= a:
            continue
        p = Path(data_dir) / f
        c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            out.update(r[0] for r in c.execute("SELECT condition_id FROM markets WHERE rowid > ? AND rowid <= ?", (a, b)))
        finally:
            c.close()
    return out


def fold(per: dict, redeems: list[tuple]) -> dict:
    """cid -> {outcome: [best payout per share, earliest ts, count]}, the layout resolutions.decide reads."""
    for c, o, ratio, ts in redeems:
        e = per.setdefault(c, {}).setdefault(o, [0.0, ts, 0])
        e[0] = max(e[0], ratio)
        e[1] = min(e[1], ts)
        e[2] += 1
    return per


def learn_resolutions(data_dir: Path, per: dict) -> int:
    """Add to resolutions.db the results these redeems name (resolutions.decide; per as fold() makes it), for markets
    it lacks. Returns the number of markets added."""
    from .resolutions import SCHEMA as R_SCHEMA
    from .resolutions import decide

    if not per:
        return 0
    per = dict(per)
    for f in MARKET_FILES[:2]:  # a result the tracker or the model already has: nothing to learn (and no second trigger)
        try:
            c = sqlite3.connect(f"file:{(Path(data_dir) / f).as_posix()}?mode=ro", uri=True, timeout=60)
            try:
                cids = list(per)
                for i in range(0, len(cids), 900):
                    part = cids[i:i + 900]
                    for (k,) in c.execute(f"SELECT condition_id FROM markets WHERE condition_id IN ({','.join('?' * len(part))})", part):
                        per.pop(k, None)
            finally:
                c.close()
        except sqlite3.Error:
            pass
    if not per:
        return 0
    con = sqlite3.connect(Path(data_dir) / "resolutions.db", timeout=120)
    try:
        con.executescript(R_SCHEMA)
        rows = []
        for c, outs in per.items():
            prices = decide(outs)
            if prices is not None:
                rows.append((c, min(e[1] for e in outs.values()), json.dumps(prices), sum(e[2] for e in outs.values())))
        cols = ["condition_id", "closed_ts", "prices", "redeems"]
        if "redeems" not in {r[1] for r in con.execute("PRAGMA table_info(markets)")}:
            cols, rows = cols[:3], [r[:3] for r in rows]
        with con:
            return sum(con.execute(f"INSERT OR IGNORE INTO markets ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", r).rowcount
                       for r in rows)
    finally:
        con.close()


# ---------------------------------------------------------------- the index


class Positions:
    def __init__(self, data_dir: Path, readonly: bool = False):
        p = Path(data_dir) / FILE
        if readonly:
            self.db = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=120)
        else:
            self.db = sqlite3.connect(p, timeout=120)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def get_meta(self, key: str, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, key: str, value) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))

    def put(self, items: list[tuple], only_newer: bool = False) -> int:
        """Replace the open markets of each (wallet, hist_at, [cid, ...]). only_newer (the full build): leave a wallet
        that already has rows from the same or a later version (refresh wrote it meanwhile)."""
        n = 0
        with self.db:
            for w, at, cids in items:
                if only_newer:
                    r = self.db.execute("SELECT hist_at FROM pos_wallets WHERE wallet=?", (w,)).fetchone()
                    if r is not None and r[0] >= at:
                        continue
                self.db.execute("DELETE FROM open_positions WHERE wallet=?", (w,))
                self.db.executemany("INSERT OR IGNORE INTO open_positions VALUES (?,?)", [(c, w) for c in cids])
                self.db.execute("INSERT OR REPLACE INTO pos_wallets VALUES (?,?)", (w, at))
                n += 1
        return n

    def queue(self, wallets, reason: str, now: int | None = None) -> int:
        with self.db:
            return self.db.executemany("INSERT OR IGNORE INTO recalc_queue VALUES (?,?,?)",
                                       [(w, reason, int(now or time.time())) for w in wallets]).rowcount

    def queued(self, limit: int) -> list[str]:
        return [w for (w,) in self.db.execute("SELECT wallet FROM recalc_queue ORDER BY added_at LIMIT ?", (limit,))]

    def dequeue(self, wallets) -> None:
        with self.db:
            self.db.executemany("DELETE FROM recalc_queue WHERE wallet=?", [(w,) for w in wallets])

    def holders(self, cids) -> set[str]:
        cids = list(cids)
        out: set[str] = set()
        for i in range(0, len(cids), 900):
            part = cids[i:i + 900]
            out.update(r[0] for r in self.db.execute(f"SELECT wallet FROM open_positions WHERE cid IN ({','.join('?' * len(part))})", part))
        return out

    def add_followups(self, wallets, seen_at: int) -> int:
        rows = [(seen_at + d, w) for w in wallets for d in FOLLOWUPS]
        with self.db:
            n = self.db.executemany("INSERT OR IGNORE INTO followups VALUES (?,?)", rows).rowcount
            self.db.execute("DELETE FROM followups WHERE due < ?", (seen_at - KEEP_FOLLOWUPS,))
        return n

    def due_followups(self, after: int, upto: int) -> list[tuple[int, str]]:
        return self.db.execute("SELECT due, wallet FROM followups WHERE due > ? AND due <= ? ORDER BY due", (after, upto)).fetchall()

    def status(self) -> dict:
        q = lambda s: self.db.execute(s).fetchone()[0]  # noqa: E731
        return {"wallets": q("SELECT COUNT(*) FROM pos_wallets"), "open_positions": q("SELECT COUNT(*) FROM open_positions"),
                "followups_waiting": self.db.execute("SELECT COUNT(*) FROM followups WHERE due > ?", (int(time.time()),)).fetchone()[0],
                "built": self.get_meta("built"), "marks": self.get_meta("marks")}


# ---------------------------------------------------------------- the full build (once)

_MK: dict = {}
_R = None


def _init(market_paths: list, hist_path) -> None:
    global _MK, _R
    from .delta import HistoryReader
    from .timeline import load_markets

    _MK = load_markets(market_paths)
    _R = HistoryReader(hist_path)


def _scan(args: tuple) -> tuple:
    from .timeline import positions

    w, at = args
    try:
        rows = _R.rows(w) or []
        return w, at, open_markets(positions(rows, _MK)[0]), unknown_redeems(rows, _MK), None
    except Exception as e:  # noqa: BLE001
        return w, at, [], [], f"{type(e).__name__}: {e}"[:300]


def build(data_dir: Path, procs: int = 12, limit: int | None = None, log=print) -> dict:
    """Every wallet's open markets, from its whole history. Wallets refresh writes meanwhile are kept (only_newer).
    Results that arrive while it runs are acted on by refresh afterwards: the marks go back to where the build loaded
    the markets."""
    from multiprocessing import Pool

    from .delta import stamps

    data_dir = Path(data_dir)
    px = Positions(data_dir)
    start_marks = market_marks(data_dir)  # before the workers load the markets: every row up to here is in them
    todo = sorted(stamps(data_dir).items())
    if limit:
        todo = todo[:limit]
    stats = {"wallets": len(todo), "written": 0, "open_positions": 0, "errors": 0, "learned": 0}
    log(f"positions | building the index of {len(todo):,} wallets, {procs} processes", flush=True)
    t0 = last = time.time()
    batch, per = [], {}
    paths = [data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"]
    with Pool(procs, initializer=_init, initargs=(paths, data_dir / "history_full.db")) as pool:
        for i, (w, at, cids, red, err) in enumerate(pool.imap_unordered(_scan, todo, chunksize=64), 1):
            if err:
                stats["errors"] += 1
                log(f"positions | {w}: {err}", flush=True)
                continue
            batch.append((w, at, cids))
            fold(per, red)
            stats["open_positions"] += len(cids)
            if len(batch) >= 2000:
                stats["written"] += px.put(batch, only_newer=True)
                batch.clear()
            if time.time() - last >= 60:
                last = time.time()
                log(f"positions | {i:,} of {len(todo):,} wallets, {stats['open_positions']:,} open positions, "
                    f"{(time.time() - t0) / 60:.1f} min", flush=True)
    stats["written"] += px.put(batch, only_newer=True)
    stats["learned"] = learn_resolutions(data_dir, per)  # above the start marks: refresh acts on them next round
    cur = px.get_meta("marks")
    px.set_meta("marks", {f: min(v, (cur or start_marks).get(f, v)) for f, v in start_marks.items()})
    px.set_meta("built", {"at": int(t0), "seconds": int(time.time() - t0), **stats})
    px.close()
    log(f"positions | done: {stats}, {(time.time() - t0) / 60:.1f} min", flush=True)
    return stats
