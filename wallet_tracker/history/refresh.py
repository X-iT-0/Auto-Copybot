"""Recalculate only what changed (step 4 of docs/WALLET-TRACKER-DOCS.md, Part 5). Run: python -m wallet_tracker refresh

The sync process stores each wallet's new rows in history_delta.db and stamps `sync.changed_at` when a pull added rows.
Every ROUND seconds this process takes the wallets changed since its last round and, from one read of each history
(snapshot plus new rows, HistoryReader), writes all three per-wallet tables the site reads:

- brackets.db   the bet size x price grid (Copy wallets drawer, Bands page)
- timeline.db   the timeline and current phase
- candidates.db the copy decision: copy / observe, or off the lists (the row is removed)

Each row keeps the history version it was built from (hist_at = HistoryReader.version), the same stamp the full
`brackets` and `timeline` runs compare, so a full run afterwards skips what refresh already built.

Less often, because they read every wallet:
- every RANKS_EVERY (1 h): the brackets totals and rankings (brackets.overall, ~5 min) and verdicts.db (~7 min), and
  the market resolutions are read again (a new worker pool), so new results count from then on
- once a day, beside the rounds: the data checks of step 6 (checks.py), shown on the Status page
- every NIGHTLY_EVERY (24 h): the copy lists in full (walkforward.candidates, ~9 min), so the rolling windows (30 days,
  last buy) move for wallets that did not trade
Markets resolving for a wallet that holds them but does not trade (step 5, positions.py): each round takes the
results added to the markets tables since the previous round, recalculates every wallet positions.db lists as holding
one of those markets (with a new worker pool, so the results count), and queues pulls of those wallets 1 hour, 1 day and
7 days later for their redeems. Results read from the redeem rows of the wallets a round recalculates are added to
resolutions.db, and act the round after.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .delta import DELTA_FILE, Delta, HistoryReader
from .positions import Positions, fold, learn_resolutions, market_marks, new_markets, open_markets, unknown_redeems

ROUND = 900
RANKS_EVERY = 3600
NIGHTLY_EVERY = 86400
MARGIN = 60  # a round re-reads changes this far before the previous round started (a pull committing meanwhile)
STATE_FILE = "refresh_state.json"
BATCH = 500
QUEUE_PER_ROUND = 20_000  # wallets taken from positions.db recalc_queue per round

_MK: dict = {}
_R = None
_MODEL: dict = {}


def _init(market_paths: list, hist_path, model: dict) -> None:
    global _MK, _R, _MODEL
    from .delta import HistoryReader
    from .timeline import load_markets

    _MK = load_markets(market_paths)
    _R = HistoryReader(hist_path)
    _MODEL = model


def _one(args: tuple) -> tuple:
    """One wallet: (wallet, hist_at, (brackets report, timeline report, list judgement, open markets, redeems of
    markets without a result) or None, error)."""
    from ..copycheck.walkforward import DAY, SCAN_DAYS, judge_now
    from .brackets import compute
    from .timeline import build, positions

    w, at, now, created = args
    try:
        rows = _R.rows(w)
        if not rows:
            return w, at, None, None
        b = compute(rows, _MK)
        t = build(w, rows, _MK, created_ts=created)
        # the lists hold wallets active in the last SCAN_DAYS (as the nightly build)
        c = judge_now(rows, now, _MK, _MODEL) if rows[-1]["ts"] >= now - SCAN_DAYS * DAY else None
        return w, at, (b, t, c, open_markets(positions(rows, _MK)[0]), unknown_redeems(rows, _MK)), None
    except Exception as e:  # noqa: BLE001  (one wallet must not stop the round)
        return w, at, None, f"{type(e).__name__}: {e}"[:300]


class Refresher:
    def __init__(self, data_dir: Path, procs: int = 8, log=print):
        self.data_dir = Path(data_dir)
        self.procs, self.log = procs, log
        self.state_path = self.data_dir / STATE_FILE
        self.pool = None
        self.pool_at = 0.0
        self.stop = threading.Event()
        self.checks_thread: threading.Thread | None = None

    # ------------------------------------------------ state

    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, st: dict) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st), encoding="utf-8")
        tmp.replace(self.state_path)

    # ------------------------------------------------ the worker pool (each worker holds every market result: ~25 s to load)

    def _pool(self, now: float):
        from multiprocessing import Pool

        from ..copycheck.weights import load_model

        if self.pool is not None and now - self.pool_at < RANKS_EVERY:
            return self.pool
        self.close()
        model = load_model(self.data_dir)
        if model is None:
            raise SystemExit("no copy weights yet: run `python -m wallet_tracker weights` (after `walkforward`)")
        d = self.data_dir
        self.pool = Pool(self.procs, initializer=_init, initargs=([d / "m0112.db", d / "tracker.db", d / "resolutions.db"], d / "history_full.db", model))
        self.pool_at = now
        return self.pool

    def close(self) -> None:
        if self.pool is not None:
            self.pool.terminate()
            self.pool.join()
            self.pool = None

    # ------------------------------------------------ one round

    def changed(self, since: int) -> list[tuple[str, int]] | None:
        p = self.data_dir / DELTA_FILE
        if not p.exists():
            return []
        d = Delta(p, readonly=True)
        try:
            return d.changed_since(since)
        except sqlite3.OperationalError as e:  # a file the sync process has not upgraded yet (no changed_at): next round
            self.log(f"refresh | history_delta.db not ready: {e}", flush=True)
            return None
        finally:
            d.db.close()

    def unbuilt(self, wallets: list[tuple[str, int]]) -> list[tuple[str, int]]:
        """Leave out the wallets already built from this version (seen by the previous round, inside the margin)."""
        p = self.data_dir / "brackets.db"
        if not wallets or not p.exists():
            return wallets
        built: dict = {}
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            for i in range(0, len(wallets), 900):
                part = [w for w, _ in wallets[i:i + 900]]
                built.update(con.execute(f"SELECT wallet, hist_at FROM brackets WHERE wallet IN ({','.join('?' * len(part))})", part))
        finally:
            con.close()
        return [(w, at) for w, at in wallets if built.get(w) != at]

    def recalc(self, wallets: list[tuple[str, int]], now: int, px: Positions | None = None) -> dict:
        """Brackets, timeline, the copy decision and the open markets (px) of these (wallet, hist_at), written as they
        come. stats["redeems"] holds the redeems of markets without a result (positions.fold)."""
        from ..copycheck.walkforward import CAND_INSERT, CANDIDATES_SCHEMA, candidate_row
        from .brackets import SCHEMA as B_SCHEMA
        from .brackets import brackets_row
        from .timeline import SCHEMA as T_SCHEMA
        from .timeline import created_times, timeline_row

        stats = {"wallets": len(wallets), "built": 0, "copy": 0, "observe": 0, "off_list": 0, "empty": 0, "errors": 0, "redeems": {}}
        if not wallets:
            return stats
        pool = self._pool(time.time())
        created = created_times(self.data_dir)
        cons = {}
        for name, schema in (("brackets", B_SCHEMA), ("timeline", T_SCHEMA), ("candidates", CANDIDATES_SCHEMA)):
            con = sqlite3.connect(self.data_dir / f"{name}.db", timeout=120)
            con.executescript(schema)
            cons[name] = con
        _add_columns(cons["candidates"])
        _bands(cons["brackets"])
        bb, tt, cc, gone, pp = [], [], [], [], []

        def flush():
            with cons["brackets"]:
                cons["brackets"].executemany("INSERT OR REPLACE INTO brackets VALUES (?,?,?,?,?,?)", bb)
            with cons["timeline"]:
                cons["timeline"].executemany("INSERT OR REPLACE INTO timeline VALUES (?,?,?,?,?,?,?,?,?,?)", tt)
            with cons["candidates"]:
                cons["candidates"].executemany(CAND_INSERT, cc)
                cons["candidates"].executemany("DELETE FROM candidates WHERE wallet=?", [(w,) for w in gone])
            if px is not None:
                px.put(pp)
            for x in (bb, tt, cc, gone, pp):
                x.clear()

        try:
            jobs = [(w, at, now, created.get(w)) for w, at in wallets]
            for w, at, res, err in pool.imap_unordered(_one, jobs, chunksize=16):
                if err:
                    stats["errors"] += 1
                    self.log(f"refresh | {w}: {err}", flush=True)
                    continue
                if res is None:
                    stats["empty"] += 1
                    pp.append((w, at, []))
                    continue
                b, t, c, held, red = res
                pp.append((w, at, held))
                fold(stats["redeems"], red)
                bb.append(brackets_row(w, at, b))
                tt.append(timeline_row(w, at, t))
                if c is not None and c[0] in ("copy", "observe"):
                    cc.append(candidate_row(w, c, now, at))
                    stats[c[0]] += 1
                else:
                    gone.append(w)
                    stats["off_list"] += 1
                stats["built"] += 1
                if len(bb) >= BATCH:
                    flush()
            flush()
            with cons["candidates"]:
                cons["candidates"].execute("INSERT OR REPLACE INTO meta VALUES ('refreshed_at', ?)", (str(now),))
        finally:
            for con in cons.values():
                con.close()
        return stats

    def round(self, now: int | None = None) -> dict:
        now = int(now or time.time())
        st = self.state()
        since = st.get("watermark", 0)
        t0 = time.time()
        changed = self.changed(max(0, since - MARGIN))
        if changed is None:  # the watermark stays: nothing is skipped
            return {}
        todo = self.unbuilt(changed)
        px = Positions(self.data_dir)
        try:
            marks = market_marks(self.data_dir)  # read before a new pool loads the markets: every result up to here is in it
            prev = px.get_meta("marks")
            if prev is None:  # first round: results from now on
                px.set_meta("marks", marks)
                prev = marks
            resolved = new_markets(self.data_dir, prev, marks)
            held = px.holders(resolved) if resolved else set()
            queued = px.queued(QUEUE_PER_ROUND)
            if held:
                self.close()  # a new pool, so the new results count
            extra = (held | set(queued)) - {w for w, _ in todo}
            if extra:
                rd = HistoryReader(self.data_dir / "history_full.db")
                try:
                    todo += [(w, v) for w in sorted(extra) if (v := rd.version(w)) is not None]
                finally:
                    rd.close()
            stats = self.recalc(todo, now, px)
            per = stats.pop("redeems")
            stats.update(resolved=len(resolved), holders=len(held), followups=px.add_followups(held, now) if held else 0,
                         learned=learn_resolutions(self.data_dir, per), queued=len(queued))
            px.dequeue(queued)
            cur = px.get_meta("marks") or prev  # lowered meanwhile (a `positions --build` ending): keep the lower mark
            px.set_meta("marks", {f: min(v, cur.get(f, v)) if cur != prev else v for f, v in marks.items()})
        finally:
            px.close()
        st.update(watermark=now, last_round=now, last=stats, rounds=st.get("rounds", 0) + 1)
        self.save(st)
        self.log(f"refresh | {stats}, {time.time() - t0:.0f} s", flush=True)
        if now - st.get("ranks_at", 0) >= RANKS_EVERY and not self.stop.is_set():
            self.hourly(now)
        if now - st.get("nightly_at", 0) >= NIGHTLY_EVERY and not self.stop.is_set():
            self.nightly(now)
        return stats

    def hourly(self, now: int) -> None:
        from .brackets import SCHEMA as B_SCHEMA
        from .brackets import overall
        from .verdicts import run as verdicts

        self.close()  # its own pools load every market result too: never both at once
        t0 = time.time()
        con = sqlite3.connect(self.data_dir / "brackets.db", timeout=120)
        try:
            con.executescript(B_SCHEMA)
            overall(con)
        finally:
            con.close()
        verdicts(self.data_dir, procs=max(2, self.procs // 2))
        st = self.state()
        st["ranks_at"] = now
        self.save(st)  # the next round starts a new pool, with the market results as they are now
        self.log(f"refresh | rankings and band verdicts rebuilt, {time.time() - t0:.0f} s", flush=True)

    def nightly(self, now: int) -> None:
        from ..copycheck.walkforward import candidates

        self.close()
        t0 = time.time()
        candidates(self.data_dir, procs=self.procs)
        with sqlite3.connect(self.data_dir / "candidates.db", timeout=120) as con:
            con.execute("INSERT OR REPLACE INTO meta VALUES ('refreshed_at', ?)", (str(now),))
        con.close()
        st = self.state()
        st["nightly_at"] = now
        self.save(st)
        self.log(f"refresh | copy lists rebuilt in full, {time.time() - t0:.0f} s", flush=True)

    def checks_due(self, now: float) -> bool:
        """The daily checks (step 6) are due: never run, or the last complete set finished a day ago."""
        from .checks import EVERY, Checks

        if self.checks_thread is not None and self.checks_thread.is_alive():
            return False
        ck = Checks(self.data_dir)
        try:
            return now - ck.last_at() >= EVERY
        finally:
            ck.close()

    def start_checks(self) -> None:
        """Run the daily checks beside the rounds (they mostly wait on the data API)."""
        from .checks import run_all

        def go():
            try:
                run_all(self.data_dir, log=self.log)
            except Exception as e:  # noqa: BLE001
                self.log(f"checks | failed: {type(e).__name__}: {e}", flush=True)

        self.checks_thread = threading.Thread(target=go, name="checks", daemon=True)
        self.checks_thread.start()

    def run(self, every: float = ROUND, once: bool = False, checks: bool = True) -> None:
        try:
            while not self.stop.is_set():
                t = time.time()
                self.round(int(t))
                if once:
                    return
                if checks and self.checks_due(time.time()):
                    self.start_checks()
                self.stop.wait(max(5.0, every - (time.time() - t)))
        finally:
            self.close()


def _add_columns(con: sqlite3.Connection) -> None:
    """candidates.db files built before step 4 lack calc_at and hist_at; before step 7, combo_share."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(candidates)")}
    with con:
        for c in ("calc_at", "hist_at", "combo_share"):
            if c not in cols:
                con.execute(f"ALTER TABLE candidates ADD COLUMN {c} {'REAL' if c == 'combo_share' else 'INTEGER'}")


def _bands(con: sqlite3.Connection) -> None:
    """brackets.db keeps the band layout its rows were built with; a new file gets the current one. Refresh never writes
    rows of one layout into a file of another: after a layout change, `brackets` rebuilds everything first."""
    from .brackets import PRICE_EDGES, SIZE_EDGES, WIDTH

    bands = json.dumps([SIZE_EDGES, PRICE_EDGES, WIDTH])
    old = con.execute("SELECT value FROM meta WHERE key='bands'").fetchone()
    if old is None and con.execute("SELECT COUNT(*) FROM brackets").fetchone()[0] == 0:
        with con:
            con.execute("INSERT INTO meta VALUES ('bands', ?)", (bands,))
    elif old is None or old[0] != bands:
        raise SystemExit("brackets.db was built with other bands: run `python -m wallet_tracker brackets --full` first")


def wallets_with_type(data_dir: Path, typ: str) -> list[str]:
    """Every stored wallet with at least one row of this activity type, in its snapshot (the per-type counts) or in the
    rows sync added."""
    data_dir = Path(data_dir)
    out: set[str] = set()
    h = sqlite3.connect(f"file:{(data_dir / 'history_full.db').as_posix()}?mode=ro", uri=True, timeout=60)
    try:
        out.update(w for (w,) in h.execute("SELECT wallet FROM hist WHERE error IS NULL AND skipped IS NULL AND counts LIKE ?", (f'%"{typ}"%',)))
    finally:
        h.close()
    p = data_dir / DELTA_FILE
    if p.exists():
        d = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            out.update(w for (w,) in d.execute("SELECT DISTINCT wallet FROM delta WHERE type = ?", (typ,)))
            out -= {w for (w,) in d.execute("SELECT wallet FROM sync WHERE skipped IS NOT NULL")}
        finally:
            d.close()
    return sorted(out)
