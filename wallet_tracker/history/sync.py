"""Keep every wallet's history up to date (step 2 of docs/WALLET-TRACKER-DOCS.md, Part 5). Run: python -m wallet_tracker sync

Where the work comes from:
- trades     The live tracker (`up`) writes each wallet's latest trade time to tracker.db (wallets.last_trade_ts, on
             every trade in the global feed). Sync reads that table, so the tracker needs no change or restart.
             A wallet that traded after its history was last complete is pulled DELAY_TRADE seconds later; trades in
             the meantime join the same pull, so a bot that trades every second is pulled about once per DELAY_TRADE.
- new        A wallet with no stored history at all (it first traded after the leaderboard walk of 30 Nov 2026):
             its whole history is downloaded right away. This is what moves a wallet from "unknown" onto the lists.
- retry      The 90 wallets whose download failed: downloaded again in full (once, seeded at the first start).
- empty      The 537 wallets whose download held no rows: downloaded again in full (once).
- catchup    Step 3: every other stored wallet, brought up to date from its download time. It is fed in order of last
             activity (most recent first), and only when the queue above is nearly empty, so it uses the budget the
             trades leave over and never delays them. Wallets already brought up to date by a trade are left out.
- sweep      After the catch-up, the same pass repeats every SWEEP_EVERY (14 days) at SWEEP_RATE pulls a second,
             catching yield, rewards and redeems of wallets that no longer trade.
- resolved   Step 5: a wallet holding a market when its result came in, pulled 1 hour, 1 day and 7 days later for its
             redeem rows. `refresh` writes these times to positions.db (followups); sync reads the due ones every scan.

A pull asks /activity for `start = synced_to - OVERLAP` (or from the first row when nothing is stored) and stores the
rows with Delta.append, which skips repeats and moves synced_to forward in the same transaction. Rule R (decision of
29 Nov 2026) applies to full downloads too: a wallet earning over 5% of its PnL from rebates is marked skipped.
history_full.db is only read.
"""

from __future__ import annotations

import collections
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .delta import DELTA_FILE, Delta

DELAY_TRADE = 600  # seconds between a trade and the pull that fetches it; trades meanwhile join it (120 s used ~90% of the budget: ~9,400 wallets trade an hour)
SCAN_OVERLAP = 300  # trade times are re-read this far back on every scan (feed rows can arrive late)
PRI_NEW, PRI_TRADE, PRI_RETRY, PRI_SWEEP = 0, 1, 2, 3
SWEEP_EVERY = 14 * 86400  # a new sweep pass starts this long after the previous one started (once it is fed in full)
SWEEP_RATE = 3.0  # pulls a second for the passes after the first (about 20% of the /activity budget)
FRESH = 86400  # a pass leaves out wallets brought up to date since this long before it started
FEED_BATCH = 500  # wallets added to the queue at a time, when fewer than threads * 4 pulls are due
MAX_BACKOFF = 3600
LEASE = 900  # a claimed pull is due again after this long if it never finished (the process stopped mid-pull)


def single_instance(data_dir: Path, wait: float = 30.0, log=print, stop: threading.Event | None = None, name: str = "history_delta.lock"):
    """Hold an exclusive lock on data/history_delta.lock for the life of the process, so two sync processes never run
    together (one started by hand and one by `start`). A second one waits until the first stops. Returns the open file."""
    f = open(Path(data_dir) / name, "a+b")
    said = False
    while True:
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if not said:
                log(f"{name.split('.')[0]} | another process holds {name}; waiting until it stops", flush=True)
                said = True
            if stop is not None and stop.wait(wait):
                f.close()
                return None
            if stop is None:
                time.sleep(wait)


class Syncer:
    def __init__(self, data_dir: Path, client, threads: int = 4, tracker_db: Path | None = None):
        data_dir = Path(data_dir)
        self.delta = Delta(data_dir / DELTA_FILE)
        self.hist_path = data_dir / "history_full.db"
        self.hist = sqlite3.connect(f"file:{self.hist_path.as_posix()}?mode=ro", uri=True, check_same_thread=False, timeout=60)
        self.tracker_path = Path(tracker_db or data_dir / "tracker.db")
        self.client, self.threads = client, threads
        self.hist_lock = threading.Lock()
        self.inflight: set[str] = set()
        self.inflight_lock = threading.Lock()
        self.stats: collections.Counter = collections.Counter()
        self.stop = threading.Event()
        self._building = None  # the thread ordering a new sweep pass, while it runs
        self._delta_rows0: int | None = None

    # ------------------------------------------------ what is stored

    def snapshot(self, wallet: str) -> tuple | None:
        """(fetched_at, rows, skipped, capped, first_ts) of the wallet's history_full.db entry, or None."""
        with self.hist_lock:
            return self.hist.execute("SELECT fetched_at, rows, skipped, capped, first_ts FROM hist WHERE wallet=?", (wallet,)).fetchone()

    def sync_row(self, wallet: str) -> sqlite3.Row | None:
        with self.delta.lock:
            self.delta.db.row_factory = sqlite3.Row
            try:
                return self.delta.db.execute("SELECT * FROM sync WHERE wallet=?", (wallet,)).fetchone()
            finally:
                self.delta.db.row_factory = None

    def schedule(self, wallet: str, at: int, priority: int, reason: str, synced_to: int) -> None:
        self.schedule_many([(wallet, synced_to, at, reason, priority)])

    def schedule_many(self, rows: list[tuple]) -> None:
        """Queue pulls, rows of (wallet, synced_to, at, reason, priority). An earlier time and a more urgent priority win;
        a pull already queued is not pushed back. synced_to is only used for a wallet without a sync row."""
        with self.delta.lock, self.delta.db:
            self.delta.db.executemany(
                """INSERT INTO sync (wallet, synced_to, next_due, reason, priority) VALUES (?,?,?,?,?)
                   ON CONFLICT(wallet) DO UPDATE SET
                     next_due = CASE WHEN next_due IS NULL THEN excluded.next_due ELSE MIN(next_due, excluded.next_due) END,
                     reason   = CASE WHEN excluded.priority < priority OR next_due IS NULL THEN excluded.reason ELSE reason END,
                     priority = CASE WHEN next_due IS NULL THEN excluded.priority ELSE MIN(priority, excluded.priority) END
                   WHERE skipped IS NULL""", rows)

    # ------------------------------------------------ finding work

    def scan_trades(self, now: int) -> dict:
        """Queue every wallet the tracker saw trading since the last scan, if that trade is newer than its history."""
        mark = self.delta.get_meta("trade_watermark", 0)
        tr = sqlite3.connect(f"file:{self.tracker_path.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            seen = tr.execute("SELECT wallet, last_trade_ts FROM wallets WHERE last_trade_ts > ? ORDER BY last_trade_ts",
                              (max(0, mark - SCAN_OVERLAP),)).fetchall()
        finally:
            tr.close()
        out = collections.Counter()
        top = mark
        for w, ts in seen:
            w = w.lower()
            top = max(top, ts)
            s = self.sync_row(w)
            if s is not None and s["skipped"]:
                out["skipped"] += 1
                continue
            snap = self.snapshot(w)
            if snap is not None and snap[2]:  # rule R in the snapshot load
                out["skipped"] += 1
                continue
            known_to = max(s["synced_to"] if s is not None else 0, snap[0] if snap is not None else 0)
            if s is None and (snap is None or snap[1] == 0) and not (snap is not None and snap[0] >= ts):
                self.schedule(w, now, PRI_NEW, "new", 0 if snap is None else snap[0])
                out["new"] += 1
            elif ts > known_to - 60:  # not certainly inside what is stored
                self.schedule(w, now + DELAY_TRADE, PRI_TRADE, "trade", known_to)
                out["trade"] += 1
            else:
                out["current"] += 1
        self.delta.set_meta("trade_watermark", top)
        return dict(out)

    def scan_followups(self, now: int) -> int:
        """Queue the pulls refresh asked for after a market resolved (positions.db followups, step 5): the holders of
        the market, for their redeem rows. Each row is read once (a watermark on its due time)."""
        from .positions import FILE, Positions

        p = self.hist_path.parent / FILE
        if not p.exists():
            return 0
        mark = self.delta.get_meta("followup_watermark", now - 3600)
        px = Positions(p.parent, readonly=True)
        try:
            due = px.due_followups(mark, now)
        finally:
            px.close()
        rows = []
        for at, w in due:
            snap = self.snapshot(w)
            rows.append((w, snap[0] if snap else 0, at, "resolved", PRI_RETRY))
        if rows:
            self.schedule_many(rows)
        self.delta.set_meta("followup_watermark", now)
        return len(rows)

    def seed_retries(self, now: int) -> dict:
        """Once: queue the failed and the empty downloads of the snapshot for a full download."""
        if self.delta.get_meta("seeded_retries"):
            return {}
        with self.hist_lock:
            failed = [w for (w,) in self.hist.execute("SELECT wallet FROM hist WHERE error IS NOT NULL")]
            empty = [w for (w,) in self.hist.execute("SELECT wallet FROM hist WHERE error IS NULL AND skipped IS NULL AND rows = 0")]
        for w in failed:
            self.schedule(w, now, PRI_RETRY, "retry", 0)
        for w in empty:
            self.schedule(w, now, PRI_RETRY, "empty", 0)
        self.delta.set_meta("seeded_retries", {"at": now, "retry": len(failed), "empty": len(empty)})
        return {"retry": len(failed), "empty": len(empty)}

    def claim(self, now: int, limit: int) -> list[sqlite3.Row]:
        """Due pulls, most urgent first. Claiming books next_due = now + LEASE: a pull that never finishes comes back by
        itself, and a trade during the pull moves next_due earlier, so finishing does not clear it (see done())."""
        with self.inflight_lock:
            busy = set(self.inflight)
        with self.delta.lock, self.delta.db:
            self.delta.db.row_factory = sqlite3.Row
            try:
                rows = self.delta.db.execute("SELECT * FROM sync WHERE next_due <= ? AND skipped IS NULL ORDER BY priority, next_due LIMIT ?",
                                             (now, limit + len(busy))).fetchall()
            finally:
                self.delta.db.row_factory = None
            rows = [r for r in rows if r["wallet"] not in busy][:limit]
            self.delta.db.executemany("UPDATE sync SET next_due = ? WHERE wallet=?", [(now + LEASE, r["wallet"]) for r in rows])
        return rows

    def done(self, wallet: str, lease: int) -> None:
        """The pull finished: nothing is due unless a trade queued another pull meanwhile (next_due no longer the lease)."""
        with self.delta.lock, self.delta.db:
            self.delta.db.execute("UPDATE sync SET next_due = NULL WHERE wallet=? AND next_due=?", (wallet, lease))

    # ------------------------------------------------ catch-up and sweep (step 3)

    def build_sweep(self) -> int:
        """Write the order of a new pass: every stored wallet not skipped by rule R, most recently active first, then the
        wallets known only to sync (first seen after the leaderboard walk). Reads history_full.db on its own connection,
        so pulls go on meanwhile."""
        src = sqlite3.connect(f"file:{self.hist_path.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            with self.delta.lock, self.delta.db:
                self.delta.db.execute("DELETE FROM sweep")
            cur = src.execute("SELECT wallet, fetched_at FROM hist WHERE skipped IS NULL ORDER BY last_ts DESC")
            while not self.stop.is_set():
                batch = cur.fetchmany(20000)
                if not batch:
                    break
                with self.delta.lock, self.delta.db:
                    self.delta.db.executemany("INSERT OR IGNORE INTO sweep (wallet, fetched_at) VALUES (?,?)", batch)
        finally:
            src.close()
        with self.delta.lock, self.delta.db:
            self.delta.db.execute("INSERT OR IGNORE INTO sweep (wallet, fetched_at) SELECT wallet, synced_to FROM sync WHERE skipped IS NULL")
            return self.delta.db.execute("SELECT COALESCE(MAX(ord), 0) FROM sweep").fetchone()[0]

    def _start_pass(self, n: int, now: int, log) -> None:
        t0 = int(time.time())
        try:
            total = self.build_sweep()
            if self.stop.is_set():
                return
            self.delta.set_meta("sweep", {"pass": n, "started": now, "total": total, "pos": 0, "fed": 0, "fresh": 0, "done_at": None})
            log(f"sync | {'catch-up' if n == 1 else 'sweep'} pass {n}: {total:,} wallets, ordered in {int(time.time()) - t0} s", flush=True)
        except Exception as e:  # noqa: BLE001  (tried again on the next round)
            log(f"sync | building sweep pass {n} failed: {e}", flush=True)
        finally:
            self._building = None

    def feed_sweep(self, now: int, log=print, background: bool = True) -> int:
        """Add the next wallets of the current pass to the queue when little else is due. Returns how many were queued."""
        if self._building is not None:
            return 0
        st = self.delta.get_meta("sweep")
        if st is None or (st["done_at"] and now >= st["started"] + SWEEP_EVERY):
            n = (st or {}).get("pass", 0) + 1
            if background:
                self._building = threading.Thread(target=self._start_pass, args=(n, now, log), name="sync-sweep", daemon=True)
                self._building.start()
            else:
                self._building = True
                self._start_pass(n, now, log)
            return 0
        if st["done_at"]:
            return 0
        with self.delta.lock:
            due = self.delta.db.execute("SELECT COUNT(*) FROM sync WHERE next_due <= ? AND skipped IS NULL", (now,)).fetchone()[0]
        if due >= self.threads * 4:
            return 0
        limit = FEED_BATCH
        if st["pass"] > 1:  # the first pass (the catch-up) takes whatever the trades leave over; later ones are paced
            limit = min(limit, int(SWEEP_RATE * (now - st["started"])) - st["fed"])
            if limit <= 0:
                return 0
        with self.delta.lock:
            rows = self.delta.db.execute(
                """SELECT w.ord, w.wallet, w.fetched_at, s.synced_to, s.skipped FROM sweep w LEFT JOIN sync s ON s.wallet = w.wallet
                   WHERE w.ord > ? ORDER BY w.ord LIMIT ?""", (st["pos"], limit)).fetchall()
        if not rows:
            st["done_at"] = now
            self.delta.set_meta("sweep", st)
            log(f"sync | pass {st['pass']} fed in full: {st['fed']:,} queued, {st['fresh']:,} already up to date", flush=True)
            return 0
        fresh_from = st["started"] - FRESH
        reason = "catchup" if st["pass"] == 1 else "sweep"
        todo = []
        for _, w, fetched_at, synced_to, skipped in rows:
            if skipped:
                continue
            if synced_to is not None and synced_to >= fresh_from:
                st["fresh"] += 1
                continue
            todo.append((w, fetched_at, now, reason, PRI_SWEEP))
        self.schedule_many(todo)
        st["pos"], st["fed"] = rows[-1][0], st["fed"] + len(todo)
        self.delta.set_meta("sweep", st)
        return len(todo)

    def sweep_status(self, now: int | None = None) -> dict | None:
        st = self.delta.get_meta("sweep")
        if st is None:
            return None
        now = now or int(time.time())
        out = {k: st[k] for k in ("pass", "total", "pos", "fed", "fresh", "done_at")}
        el = now - st["started"]
        if st["pos"] and el > 0 and not st["done_at"]:
            out["eta_h"] = round((st["total"] - st["pos"]) / (st["pos"] / el) / 3600, 1)
        return out

    # ------------------------------------------------ pulling

    def pull(self, row: sqlite3.Row) -> int:
        """One wallet: everything since its history was last complete, or its whole history when nothing is stored."""
        from .universe import MAX_PAGES, REBATE_CHECK_PAGES, REBATE_MAX, rebate_share

        w = row["wallet"]
        snap = self.snapshot(w)
        full = row["pulled_at"] is None and (snap is None or snap[1] == 0)
        start = 1 if full else self.delta.start_for(w, snap[0] if snap else 0)
        t0 = int(time.time())
        rows, pages, capped = [], 0, False
        for page in self.client.pages("activity", user=w, start=start):
            rows += page
            pages += 1
            if full and pages == REBATE_CHECK_PAGES:
                share = rebate_share(self.client, w)
                if share > REBATE_MAX:
                    self._skip(w, f"rebate earner ({share:.0%} of PnL)")
                    return 0
            if pages >= MAX_PAGES:
                capped = True
                break
        added = self.delta.append(w, rows, t0)
        if capped:
            with self.delta.lock, self.delta.db:
                self.delta.db.execute("UPDATE sync SET capped = 1 WHERE wallet=?", (w,))
        self.stats["rows"] += added
        self.stats["full" if full else "pulls"] += 1
        return added

    def _skip(self, wallet: str, why: str) -> None:
        with self.delta.lock, self.delta.db:
            self.delta.db.execute("UPDATE sync SET skipped = ?, next_due = NULL WHERE wallet=?", (why, wallet))
        self.stats["skipped"] += 1

    def _fail(self, wallet: str, err: str, now: int) -> None:
        with self.delta.lock, self.delta.db:
            r = self.delta.db.execute("SELECT tries FROM sync WHERE wallet=?", (wallet,)).fetchone()
            tries = (r[0] if r else 0) + 1
            at = now + min(MAX_BACKOFF, 60 * 2 ** (tries - 1))
            self.delta.db.execute("UPDATE sync SET tries = ?, last_error = ?, next_due = ? WHERE wallet=?", (tries, err[:300], at, wallet))
        self.stats["errors"] += 1

    def work(self, row: sqlite3.Row, lease: int) -> None:
        try:
            self.pull(row)
            self.done(row["wallet"], lease)
        except Exception as e:  # noqa: BLE001  (one wallet's failure must not stop the others; it is retried with backoff)
            self._fail(row["wallet"], f"{type(e).__name__}: {e}", max(int(time.time()), lease - LEASE))
        finally:
            with self.inflight_lock:
                self.inflight.discard(row["wallet"])

    # ------------------------------------------------ the old rows of capped snapshots (opt-in)

    def backfill_capped(self, limit: int | None = None) -> dict:
        """Load the rows older than each capped snapshot's first row, newest first, storing page by page so a wallet with
        millions of rows never sits in memory. Resumable: `backfill.end_ts` is the oldest time stored so far."""
        with self.hist_lock:
            caps = self.hist.execute("SELECT wallet, first_ts, fetched_at FROM hist WHERE capped = 1 ORDER BY rows").fetchall()
        done = 0
        for w, first_ts, fetched_at in caps[:limit]:
            with self.delta.lock:
                r = self.delta.db.execute("SELECT end_ts, rows, done FROM backfill WHERE wallet=?", (w,)).fetchone()
            if r and r[2]:
                continue
            end, total = (r[0], r[1]) if r else (first_ts, 0)
            seen: collections.Counter = collections.Counter()
            for page in self.client.pages("activity", user=w, start=1, end=end):
                if self.stop.is_set():
                    return {"wallets": done, "stopped": True}
                if not page:
                    break
                total += self.delta.append(w, page, fetched_at, seen=seen)  # pulled_to = the snapshot: synced_to is unchanged
                low = min(int(x["timestamp"]) for x in page)
                with self.delta.lock, self.delta.db:
                    self.delta.db.execute("INSERT OR REPLACE INTO backfill VALUES (?,?,?,0)", (w, low, total))
            with self.delta.lock, self.delta.db:
                self.delta.db.execute("INSERT OR REPLACE INTO backfill VALUES (?,?,?,1)", (w, 0, total))
            done += 1
        return {"wallets": done}

    # ------------------------------------------------ the loop

    def status(self) -> dict:
        q = lambda s, *a: self.delta.db.execute(s, a).fetchone()  # noqa: E731
        now = int(time.time())
        with self.delta.lock:
            if self._delta_rows0 is None:  # counted once (a full scan); then kept by adding what each pull stores
                self._delta_rows0 = q("SELECT COUNT(*) FROM delta")[0] - self.stats["rows"]
            out = {
                "wallets": q("SELECT COALESCE(MAX(rowid), 0) FROM sync")[0],
                "due_now": q("SELECT COUNT(*) FROM sync WHERE next_due <= ? AND skipped IS NULL", now)[0],
                "queued": q("SELECT COUNT(*) FROM sync WHERE next_due IS NOT NULL AND skipped IS NULL")[0],
                "pulled_ever": q("SELECT COUNT(*) FROM sync WHERE pulled_at IS NOT NULL")[0],
                "pulled_1h": q("SELECT COUNT(*) FROM sync WHERE pulled_at >= ?", now - 3600)[0],
                "with_errors": q("SELECT COUNT(*) FROM sync WHERE last_error IS NOT NULL")[0],
                "skipped": q("SELECT COUNT(*) FROM sync WHERE skipped IS NOT NULL")[0],
                "delta_rows": self._delta_rows0 + self.stats["rows"],
                "by_reason": dict(self.delta.db.execute("SELECT reason, COUNT(*) FROM sync WHERE next_due IS NOT NULL GROUP BY reason").fetchall()),
            }
        out["sweep"] = self.sweep_status(now)
        return out

    def run(self, duration: float | None = None, scan_every: float = 30.0, report_every: float = 60.0, log=print, sweep: bool = True) -> dict:
        t_end = time.time() + duration if duration else None
        now = int(time.time())
        log(f"sync | seeded {self.seed_retries(now)}", flush=True)
        last_scan = last_report = 0.0
        with ThreadPoolExecutor(self.threads, thread_name_prefix="sync") as pool:
            while not self.stop.is_set() and (t_end is None or time.time() < t_end):
                t = time.time()
                if t - last_scan >= scan_every:
                    try:
                        found = self.scan_trades(int(t))
                        self.stats.update({f"scan_{k}": v for k, v in found.items()})
                        self.stats["scan_resolved"] += self.scan_followups(int(t))
                    except Exception as e:  # noqa: BLE001  (tracker.db busy or missing: try again next round)
                        self.stats["scan_errors"] += 1
                        log(f"sync | scan failed: {e}", flush=True)
                    last_scan = t
                if sweep:
                    try:
                        self.stats["sweep_queued"] += self.feed_sweep(int(t), log)
                    except Exception as e:  # noqa: BLE001
                        self.stats["sweep_errors"] += 1
                        log(f"sync | sweep feed failed: {e}", flush=True)
                with self.inflight_lock:
                    room = self.threads * 2 - len(self.inflight)
                if room > 0:
                    for row in self.claim(int(t), room):
                        with self.inflight_lock:
                            self.inflight.add(row["wallet"])
                        pool.submit(self.work, row, int(t) + LEASE)
                if t - last_report >= report_every:
                    s = {**self.status(), **{k: v for k, v in self.stats.items()}, "inflight": len(self.inflight)}
                    self.delta.set_meta("status", {"at": int(t), **s})
                    log(f"sync | {s}", flush=True)
                    last_report = t
                self.stop.wait(1.0)
            self.stop.set()
        return dict(self.stats)
