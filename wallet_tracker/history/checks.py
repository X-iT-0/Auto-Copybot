"""Checks that run on their own, once a day (step 6 of docs/WALLET-TRACKER-DOCS.md, Part 5; plan S4).

1. rows       Download WALLETS_ROWS wallets in full and compare them row by row with the stored history (snapshot
              plus the rows sync added), up to the time the stored history is complete to. Healthy: 0 missing, 0 extra.
              Half the sample is wallets sync has stored rows for (tests the updates), half any stored wallet.
2. counters   Compare WALLETS_COUNTERS wallets' trade count and dollar volume with Polymarket's own daily counter
              (user-pnl) at the last midnight inside the stored history. A wallet where we hold over 1% fewer trades
              is listed for a new download (Polymarket's counter runs a little behind, so "more" is normal).
3. staleness  How old the history of every copy and observe wallet is ("data as of"). Old alone is normal for a wallet
              that has not traded; it needs a look when the tracker saw a trade the history lacks, or the catch-up /
              sweep pass went past it and it is still old.
4. stream     Every wallet the trade stream saw trading between 24 hours and 30 minutes ago whose stored history does
              not reach that trade yet: sync should have pulled it within 30 minutes (it waits 10).

Results go to data/checks.db (one row per check and run) and to the Status page. Checks 1 and 2 call the data API
with a budget of their own (RATE), small next to sync's, so they never hold sync up. Check 5 of the plan (transaction
hashes against the blockchain) waits for an allnodes token or an Etherscan key.
"""

from __future__ import annotations

import collections
import json
import random
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FILE = "checks.db"
EVERY = 86400
WALLETS_ROWS = 200
WALLETS_COUNTERS = 2000
MAX_ROWS = 50_000  # wallets larger than this are left out of the row check (one download is up to 100 pages)
STREAM_GRACE = 1800
RATE = {"_all": 50, "activity": 30, "user-pnl": 20}  # calls per 10 s
CHECKS = ("rows", "counters", "staleness", "stream")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,      -- rows | counters | staleness | stream
    at      INTEGER NOT NULL,   -- when it finished
    seconds INTEGER NOT NULL,
    ok      INTEGER NOT NULL,   -- 1 healthy, 0 needs a look
    summary TEXT NOT NULL,      -- one line for the Status page
    result  TEXT NOT NULL       -- JSON: the numbers and the wallets behind them
);
CREATE INDEX IF NOT EXISTS runs_name ON runs (name, at);
"""


class _Readers:
    """One HistoryReader per worker thread (a sqlite connection is not shared between threads)."""

    def __init__(self, hist_path: Path):
        self.path, self.local, self.all = hist_path, threading.local(), []
        self.lock = threading.Lock()

    def get(self):
        from .delta import HistoryReader

        r = getattr(self.local, "r", None)
        if r is None:
            r = self.local.r = HistoryReader(self.path)
            with self.lock:
                self.all.append(r)
        return r

    def close(self) -> None:
        for r in self.all:
            r.close()


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=60)


def as_of_many(data_dir: Path, wallets: list[str]) -> dict[str, int]:
    """wallet -> the time its stored history is complete to (the later of its download and its last sync pull)."""
    from .delta import DELTA_FILE

    out: dict[str, int] = {}
    for f, sql in (("history_full.db", "SELECT wallet, fetched_at FROM hist WHERE wallet IN ({})"),
                   (DELTA_FILE, "SELECT wallet, synced_to FROM sync WHERE wallet IN ({})")):
        p = Path(data_dir) / f
        if not p.exists():
            continue
        con = _ro(p)
        try:
            for i in range(0, len(wallets), 900):
                part = wallets[i:i + 900]
                for w, t in con.execute(sql.format(",".join("?" * len(part))), part):
                    if t is not None:
                        out[w] = max(out.get(w, 0), t)
        finally:
            con.close()
    return out


def _skipped(data_dir: Path) -> set[str]:
    """Wallets not kept up to date on purpose (rule R), in the download or in sync."""
    from .delta import DELTA_FILE

    out: set[str] = set()
    for f, sql in (("history_full.db", "SELECT wallet FROM hist WHERE skipped IS NOT NULL"),
                   (DELTA_FILE, "SELECT wallet FROM sync WHERE skipped IS NOT NULL")):
        p = Path(data_dir) / f
        if p.exists():
            con = _ro(p)
            try:
                out.update(w for (w,) in con.execute(sql))
            finally:
                con.close()
    return out


# ---------------------------------------------------------------- 3 and 4: from the stored files only


def check_staleness(data_dir: Path, now: int) -> dict:
    """How old the copy and observe wallets' histories are. Old alone is fine (a wallet that has not traded gains
    nothing new); a wallet needs a look when the tracker saw a trade its history lacks, or when the catch-up / sweep
    pass already went past it and it is still older than the pass allows."""
    from .sync import FRESH

    data_dir = Path(data_dir)
    lists: list[str] = []
    p = data_dir / "candidates.db"
    if p.exists():
        con = _ro(p)
        try:
            lists = [w for (w,) in con.execute("SELECT wallet FROM candidates WHERE status IN ('copy', 'observe')")]
        finally:
            con.close()
    asof = as_of_many(data_dir, lists)
    ages = [now - asof[w] if w in asof else None for w in lists]
    buckets = {"under_1h": sum(a is not None and a < 3600 for a in ages), "1h_to_1d": sum(a is not None and 3600 <= a < 86400 for a in ages),
               "over_1d": sum(a is not None and a >= 86400 for a in ages), "unknown": sum(a is None for a in ages)}
    old = [w for w in lists if w in asof and now - asof[w] >= 86400]
    last_trade: dict = {}
    con = _ro(data_dir / "tracker.db")
    try:
        for i in range(0, len(lists), 900):
            part = lists[i:i + 900]
            last_trade.update(con.execute(f"SELECT wallet, last_trade_ts FROM wallets WHERE wallet IN ({','.join('?' * len(part))})", part))
    finally:
        con.close()
    behind = [w for w in lists if last_trade.get(w) and last_trade[w] > asof.get(w, 0) + 60 and now - last_trade[w] > STREAM_GRACE]
    sweep, order = None, {}
    dp = data_dir / "history_delta.db"
    if dp.exists():
        con = _ro(dp)
        try:
            r = con.execute("SELECT value FROM meta WHERE key='sweep'").fetchone()
            sweep = json.loads(r[0]) if r else None
            for i in range(0, len(old), 900):
                part = old[i:i + 900]
                order.update(con.execute(f"SELECT wallet, ord FROM sweep WHERE wallet IN ({','.join('?' * len(part))})", part))
        finally:
            con.close()
    passed = []
    if sweep and sweep.get("pos") is not None:
        started = sweep.get("started") or now
        passed = [w for w in old if w in order and order[w] < sweep["pos"] and asof[w] < started - FRESH - 3600]
    waiting = len(old) - len(passed)
    catchup = {"pass": sweep.get("pass"), "reached": sweep.get("pos"), "total": sweep.get("total"), "done_at": sweep.get("done_at")} if sweep else None
    problems = sorted(set(behind) | set(passed))
    ok = not problems and buckets["unknown"] == 0
    n = len(lists)
    summary = (f"{n:,} list wallets: {buckets['under_1h']:,} under 1 hour old, {buckets['1h_to_1d']:,} under a day, {buckets['over_1d']:,} older"
               + (f" ({waiting:,} not traded since and still ahead of the catch-up)" if waiting else "")
               + (f" · {len(behind):,} behind a trade the tracker saw" if behind else "")
               + (f" · {len(passed):,} passed by the catch-up but still old" if passed else ""))
    return {"ok": ok, "summary": summary, "list_wallets": n, "ages": buckets, "waiting_for_catchup": waiting,
            "behind_trade": behind[:50], "passed_but_old": passed[:50], "catchup": catchup,
            "oldest": [{"wallet": w, "age_s": now - asof[w]} for w in sorted(old, key=lambda w: asof[w])[:20]]}


def check_stream(data_dir: Path, now: int) -> dict:
    """Wallets the trade stream saw trading 24 h to 30 min ago whose history does not reach that trade."""
    data_dir = Path(data_dir)
    con = _ro(data_dir / "tracker.db")
    try:
        seen = con.execute("SELECT wallet, last_trade_ts FROM wallets WHERE last_trade_ts > ? AND last_trade_ts <= ?",
                           (now - 86400, now - STREAM_GRACE)).fetchall()
    finally:
        con.close()
    skipped = _skipped(data_dir)
    seen = [(w.lower(), ts) for w, ts in seen if w.lower() not in skipped]
    asof = as_of_many(data_dir, [w for w, _ in seen])
    missed = sorted(((ts - asof.get(w, 0), w, ts) for w, ts in seen if asof.get(w, 0) < ts - 60), reverse=True)
    errors: dict = {}
    dp = data_dir / "history_delta.db"
    if missed and dp.exists():
        d = _ro(dp)
        try:
            ws = [w for _, w, _ in missed[:900]]
            errors = dict(d.execute(f"SELECT wallet, last_error FROM sync WHERE last_error IS NOT NULL AND wallet IN ({','.join('?' * len(ws))})", ws))
        finally:
            d.close()
    n = len(seen)
    ok = not missed
    summary = (f"{n:,} wallets traded 30 min to 24 h ago: all synced past their trade" if ok else
               f"{len(missed):,} of {n:,} wallets that traded 30 min to 24 h ago are not synced past their trade")
    return {"ok": ok, "summary": summary, "wallets": n, "missed": len(missed),
            "examples": [{"wallet": w, "trade_ts": ts, "behind_s": b, "error": errors.get(w)} for b, w, ts in missed[:20]]}


# ---------------------------------------------------------------- 1 and 2: against the data API


def _sample(data_dir: Path, n: int, seed: int, from_sync: bool) -> list[str]:
    """n random stored wallets (not failed, skipped or capped, at most MAX_ROWS rows); from_sync: half of them among
    the wallets sync stored rows for."""
    from .delta import DELTA_FILE

    data_dir = Path(data_dir)
    rnd = random.Random(seed)
    h = _ro(data_dir / "history_full.db")
    try:
        top = h.execute("SELECT MAX(rowid) FROM hist").fetchone()[0] or 0
        ids = rnd.sample(range(1, top + 1), min(top, n * 3))
        picked = []
        for i in range(0, len(ids), 900):
            part = ids[i:i + 900]
            picked += [w for (w,) in h.execute(
                f"SELECT wallet FROM hist WHERE rowid IN ({','.join('?' * len(part))}) AND error IS NULL AND skipped IS NULL "
                f"AND capped = 0 AND rows > 0 AND rows <= ?", (*part, MAX_ROWS))]
    finally:
        h.close()
    rnd.shuffle(picked)
    if not from_sync:
        return picked[:n]
    synced: list[str] = []
    p = data_dir / DELTA_FILE
    if p.exists():
        d = _ro(p)
        try:
            synced = [w for (w,) in d.execute("SELECT wallet FROM sync WHERE changed_at IS NOT NULL AND skipped IS NULL AND capped = 0")]
        finally:
            d.close()
        synced = rnd.sample(synced, min(len(synced), n // 2))
    have = set(synced)
    return synced + [w for w in picked if w not in have][:n - len(synced)]


def check_rows(data_dir: Path, client, n: int = WALLETS_ROWS, threads: int = 4, seed: int | None = None) -> dict:
    from .delta import content_key
    from .universe import KEEP_FIELDS, decode_rows, encode_rows

    data_dir = Path(data_dir)
    wallets = _sample(data_dir, n, seed if seed is not None else int(time.time()), from_sync=True)
    readers = _Readers(data_dir / "history_full.db")

    def one(w: str) -> dict:
        reader = readers.get()
        try:
            raw = []
            for page in client.pages("activity", user=w, start=1):
                raw += [{k: x.get(k) for k in KEEP_FIELDS} for x in page]
            cut = (reader.as_of(w) or 0) - 120  # rows can show up in the API a little after their time
            fresh = collections.Counter(content_key(x) for x in decode_rows(encode_rows(raw)[0]) if x["ts"] < cut)
            mine = collections.Counter(content_key(x) for x in (reader.rows(w) or []) if x["ts"] < cut)
            return {"wallet": w, "rows": sum(fresh.values()), "missing": sum((fresh - mine).values()), "extra": sum((mine - fresh).values())}
        except Exception as e:  # noqa: BLE001
            return {"wallet": w, "error": f"{type(e).__name__}: {e}"[:200]}

    try:
        with ThreadPoolExecutor(threads) as ex:
            out = list(ex.map(one, wallets))
    finally:
        readers.close()
    done = [d for d in out if "error" not in d]
    bad = [d for d in done if d["missing"] or d["extra"]]
    missing, extra = sum(d["missing"] for d in done), sum(d["extra"] for d in done)
    ok = bool(done) and not bad
    summary = (f"{len(done)} wallets downloaded again, {sum(d['rows'] for d in done):,} rows: "
               f"{missing:,} missing, {extra:,} extra" + (f" in {len(bad)} wallets" if bad else "")
               + (f" · {len(out) - len(done)} downloads failed" if len(done) < len(out) else ""))
    return {"ok": ok, "summary": summary, "wallets": len(done), "rows": sum(d["rows"] for d in done), "missing": missing, "extra": extra,
            "failed": len(out) - len(done), "mismatched": bad[:50], "errors": [d for d in out if "error" in d][:10]}


def check_counters(data_dir: Path, client, n: int = WALLETS_COUNTERS, threads: int = 4, seed: int | None = None) -> dict:
    data_dir = Path(data_dir)
    wallets = _sample(data_dir, n, (seed if seed is not None else int(time.time())) + 1, from_sync=False)
    readers = _Readers(data_dir / "history_full.db")

    def one(w: str) -> dict:
        reader = readers.get()
        try:
            asof = reader.as_of(w) or 0
            pts = [p for p in client.user_pnl(w) if p.get("timestamp") and p["timestamp"] <= asof and p["timestamp"] % 86400 == 0]
            if not pts:
                return {"wallet": w, "band": "no counter"}
            p = pts[-1]
            t = p["timestamp"]
            trades = [r for r in (reader.rows(w) or []) if r["ts"] < t and r["type"] == "TRADE"]
            pm, ours = int(p.get("trade_count") or 0), len(trades)
            pm_usd, our_usd = float(p.get("volume_usdc") or 0), sum(r["usdc"] for r in trades)
            band = ("exact" if ours == pm else "within_1pct" if pm and abs(ours / pm - 1) <= 0.01
                    else "fewer" if ours < pm else "more")
            return {"wallet": w, "band": band, "pm_trades": pm, "our_trades": ours, "pm_usd": round(pm_usd, 2), "our_usd": round(our_usd, 2), "day": t}
        except Exception as e:  # noqa: BLE001
            return {"wallet": w, "band": "error", "error": f"{type(e).__name__}: {e}"[:200]}

    try:
        with ThreadPoolExecutor(threads) as ex:
            out = list(ex.map(one, wallets))
    finally:
        readers.close()
    bands = collections.Counter(d["band"] for d in out)
    compared = [d for d in out if d["band"] in ("exact", "within_1pct", "fewer", "more")]
    usd = [d for d in compared if d["pm_usd"] > 10]
    usd_ok = sum(abs(d["our_usd"] / d["pm_usd"] - 1) <= 0.01 for d in usd)
    fewer = sorted((d for d in out if d["band"] == "fewer"), key=lambda d: d["our_trades"] / max(d["pm_trades"], 1))
    ok = bool(compared) and len(fewer) <= max(2, len(compared) // 500)  # the audit of 2 Dec 2026: 1 of 1,591, a counting difference
    summary = (f"{len(compared):,} wallets: {bands['exact'] + bands['within_1pct']:,} within 1% of Polymarket's trade count, "
               f"{bands['more']:,} with a few more (its counter runs behind), {len(fewer):,} with fewer · "
               f"dollar volume within 1% for {usd_ok / len(usd):.0%}" if usd else f"{len(compared)} wallets compared")
    return {"ok": ok, "summary": summary, "bands": dict(bands), "usd_within_1pct": usd_ok, "usd_compared": len(usd),
            "fewer": fewer[:50], "errors": [d for d in out if d["band"] == "error"][:10]}


# ---------------------------------------------------------------- running and storing


class Checks:
    def __init__(self, data_dir: Path, readonly: bool = False):
        p = Path(data_dir) / FILE
        self.data_dir = Path(data_dir)
        if readonly:
            self.db = _ro(p)
        else:
            self.db = sqlite3.connect(p, timeout=60, check_same_thread=False)
            self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def save(self, name: str, at: int, seconds: float, res: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO runs (name, at, seconds, ok, summary, result) VALUES (?,?,?,?,?,?)",
                            (name, at, int(seconds), int(bool(res["ok"])), res["summary"], json.dumps(res, separators=(",", ":"))))

    def last_at(self) -> int:
        """When the last complete set of checks finished (the earliest of the four latest runs); 0 if one never ran."""
        ats = [self.db.execute("SELECT MAX(at) FROM runs WHERE name=?", (n,)).fetchone()[0] for n in CHECKS]
        return 0 if any(a is None for a in ats) else min(ats)

    def latest(self, history: int = 14) -> dict:
        out = {}
        for n in CHECKS:
            rows = self.db.execute("SELECT at, seconds, ok, summary, result FROM runs WHERE name=? ORDER BY at DESC LIMIT ?", (n, history)).fetchall()
            if rows:
                at, sec, ok, summary, result = rows[0]
                out[n] = {"at": at, "seconds": sec, "ok": bool(ok), "summary": summary, "result": json.loads(result),
                          "history": [{"at": a, "ok": bool(o), "summary": s} for a, _, o, s, _ in rows]}
        return out


def run_all(data_dir: Path, client=None, log=print, only: tuple = CHECKS) -> dict:
    """Run the checks (the two fast ones first) and store each result as it finishes."""
    from ..polymarket.client import Client, RateLimiter

    data_dir = Path(data_dir)
    if client is None and ({"rows", "counters"} & set(only)):
        client = Client(RateLimiter(RATE))
    ck = Checks(data_dir)
    out = {}
    try:
        for name in [n for n in CHECKS[2:] + CHECKS[:2] if n in only]:
            t0 = time.time()
            now = int(t0)
            try:
                res = {"staleness": lambda: check_staleness(data_dir, now), "stream": lambda: check_stream(data_dir, now),
                       "rows": lambda: check_rows(data_dir, client), "counters": lambda: check_counters(data_dir, client)}[name]()
            except Exception as e:  # noqa: BLE001  (a check that cannot run is a result too)
                res = {"ok": False, "summary": f"could not run: {type(e).__name__}: {e}"[:300]}
            ck.save(name, int(time.time()), time.time() - t0, res)
            out[name] = res
            log(f"checks | {name}: {'ok' if res['ok'] else 'LOOK'} · {res['summary']} ({time.time() - t0:.0f} s)", flush=True)
    finally:
        ck.close()
    return out
