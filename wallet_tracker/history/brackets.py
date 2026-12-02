"""Per-wallet statistics by bet size and price ("brackets"), for 1, 3, 7, 14, 30, 60, 90 days and all time -> brackets.db.

For every wallet: how many of its buy orders fell in each bet-size band and each price band, and per cell the money
put in, the realized PnL and the win rate. That shows where a wallet makes its money and where it leaks it, so a copy
can follow it 1:1 in some bands, 1:N in others, or skip a band. It is also a feature table for the model.

Definitions:
- a transaction is one buy order: fills with the same time, market and outcome are merged (one order often fills
  against many sellers at once);
- an order's PnL = its shares x what each share of that position finally returned (resolution payout, or the sale
  price for shares sold before) - its cost. An order is won when that is above 0. Orders whose position is not settled
  yet are counted as "open" (in count and money, not in PnL or win rate);
- an order belongs to a period by the time it was placed;
- every cell: [orders, money in $, PnL $ (settled orders), won, lost, open, money in settled orders $, shares bought,
  held won, held lost, held money in $, held shares]. Return = PnL / money in settled orders; average price = money in /
  shares;
- "held" orders are those whose position was never sold or merged and whose market resolved, so they show the chance of
  the bet winning, not of a resale at a profit. Held won = the outcome paid more than 50c a share, held lost = less (a 50-50
  resolution counts in neither). Resolution win rate = held won / (held won + held lost); edge = that win rate - the
  average price of the held orders (held money in / held shares).
"""
from __future__ import annotations

import bisect
import json
import time
import zlib
from collections import defaultdict

from .timeline import DAY, EPS, positions

WINDOWS = (1, 3, 7, 14, 30, 60, 90, None)  # None = all time
# Finer above $500 because those bands decide what a copy can afford with a small balance.
SIZE_EDGES = [1, 10, 100, 500, 1000, 2000, 5000, 10000]
SIZE_LABELS = ["<$1", "$1–10", "$10–100", "$100–500", "$500–1k", "$1k–2k", "$2k–5k", "$5k–10k", "$10k+"]
PRICE_EDGES = [0.10, 0.30, 0.60, 0.85, 0.95]
PRICE_LABELS = ["1–10¢", "10–30¢", "30–60¢", "60–85¢", "85–95¢", "95–100¢"]
N, USD, PNL, WON, LOST, OPEN, USD_SETTLED, SHARES, H_WON, H_LOST, H_USD, H_SHARES = range(12)
WIDTH = 12


def wkey(d) -> str:
    return "all" if d is None else f"{d}d"


def orders(rows: list[dict]) -> list[tuple]:
    """Buy orders (ts, cid, outcome, usd, shares) from activity rows: fills with the same time, market and outcome merged."""
    acc: dict = {}
    for r in rows:
        if r["type"] == "TRADE" and r["side"] == "BUY" and r["condition_id"] and r["size"] > 0:
            k = (r["ts"], r["condition_id"], r["outcome_index"])
            a = acc.get(k)
            if a is None:
                acc[k] = [r["usdc"], r["size"]]
            else:
                a[0] += r["usdc"]
                a[1] += r["size"]
    return [(ts, cid, o, u, s) for (ts, cid, o), (u, s) in acc.items()]


def compute(rows: list[dict], markets: dict, now: int | None = None) -> dict:
    """{"1d": {"s,p": cell, ...}, ..., "all": {...}} for one wallet; only non-empty cells."""
    now = now or int(time.time())
    pos, _ = positions(rows, markets)
    per_share = {(p["cid"], p["outcome"]): (p["value"] / p["shares"] if p["value"] is not None and p["shares"] > EPS else None) for p in pos}
    # positions held untouched to resolution: their value per share is the resolution payout
    held = {(p["cid"], p["outcome"]) for p in pos
            if p["settled"] in ("market", "redeem") and p["shares"] > EPS and p["out_shares"] <= 0.001 * p["shares"]}
    out: dict = {wkey(d): defaultdict(lambda: [0, 0.0, 0.0, 0, 0, 0, 0.0, 0.0, 0, 0, 0.0, 0.0]) for d in WINDOWS}
    cut = [(wkey(d), now - d * DAY if d else None) for d in WINDOWS]
    for ts, cid, o, usd, sh in orders(rows):
        price = usd / sh
        key = f"{bisect.bisect_right(SIZE_EDGES, usd)},{bisect.bisect_right(PRICE_EDGES, price)}"
        v = per_share.get((cid, o))
        pnl = None if v is None else sh * v - usd
        res = None if (cid, o) not in held or v is None or abs(v - 0.5) < 0.05 else v > 0.5  # True won, False lost
        for name, since in cut:
            if since is not None and ts < since:
                continue
            c = out[name][key]
            c[N] += 1
            c[USD] += usd
            c[SHARES] += sh
            if pnl is None:
                c[OPEN] += 1
            else:
                c[PNL] += pnl
                c[USD_SETTLED] += usd
                c[WON if pnl > 0 else LOST] += 1
            if res is not None:
                c[H_WON if res else H_LOST] += 1
                c[H_USD] += usd
                c[H_SHARES] += sh
    return {w: {k: [round(x, 2) if isinstance(x, float) else x for x in c] for k, c in cells.items()} for w, cells in out.items() if cells}


SCHEMA = """
CREATE TABLE IF NOT EXISTS brackets (
    wallet   TEXT PRIMARY KEY,
    built_at INTEGER NOT NULL,
    hist_at  INTEGER NOT NULL,
    orders   INTEGER NOT NULL,   -- all-time buy orders
    pnl      REAL NOT NULL,      -- all-time realized PnL of those orders
    data     BLOB NOT NULL       -- zlib JSON from compute()
);
CREATE TABLE IF NOT EXISTS overall (
    win      TEXT NOT NULL,      -- period, e.g. 30d
    cell     TEXT NOT NULL,      -- "size band,price band"
    cell_sum TEXT NOT NULL,      -- JSON summed cell over all wallets
    wallets  INTEGER NOT NULL,   -- wallets with settled orders in this cell
    leaking  INTEGER NOT NULL,   -- of those, wallets losing money in this cell
    PRIMARY KEY (win, cell)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_MK: dict = {}


def _init(market_paths: list) -> None:
    global _MK
    from .timeline import load_markets

    _MK = load_markets(market_paths)


def _one(args: tuple) -> tuple:
    from .universe import decode_rows

    wallet, blob, hist_at = args
    try:
        return wallet, hist_at, compute(decode_rows(blob), _MK), None
    except Exception as e:  # noqa: BLE001
        return wallet, hist_at, None, f"{type(e).__name__}: {e}"[:300]


def load(db, wallet: str) -> dict | None:
    r = db.execute("SELECT built_at, data FROM brackets WHERE wallet=?", (wallet.lower(),)).fetchone()
    return None if r is None else {"built_at": r[0], "windows": json.loads(zlib.decompress(r[1]))}


def run(data_dir, procs: int = 12, limit: int | None = None, report: float = 60.0, full: bool = False) -> dict:
    """Build the brackets of every loaded wallet whose history is new or changed, then the overall table."""
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    out = sqlite3.connect(data_dir / "brackets.db", timeout=60)
    out.execute("PRAGMA journal_mode=WAL")
    out.executescript(SCHEMA)
    bands = json.dumps([SIZE_EDGES, PRICE_EDGES, WIDTH])  # bands or cell layout changed -> rebuild
    old = out.execute("SELECT value FROM meta WHERE key='bands'").fetchone()
    if old is None or old[0] != bands:  # the bands or the cell layout changed: every stored wallet is keyed by the old bands, rebuild all
        with out:
            out.execute("DELETE FROM brackets")
            out.execute("DELETE FROM overall")
            out.execute("INSERT OR REPLACE INTO meta VALUES ('bands', ?)", (bands,))
    # full=True: every wallet again (e.g. after new market resolutions); else only new or changed histories
    built = {} if full else dict(out.execute("SELECT wallet, hist_at FROM brackets"))
    h = sqlite3.connect(f"file:{data_dir / 'history_full.db'}?mode=ro", uri=True, check_same_thread=False)
    todo = [(w, at) for w, at in h.execute("SELECT wallet, fetched_at FROM hist WHERE error IS NULL AND skipped IS NULL AND rows > 0") if built.get(w) != at]
    if limit:
        todo = todo[:limit]

    def jobs():
        for w, at in todo:
            r = h.execute("SELECT data FROM hist WHERE wallet=?", (w,)).fetchone()
            if r:
                yield w, r[0], at

    stats = {"built": 0, "errors": 0, "todo": len(todo)}
    t0 = last = time.time()
    print(f"brackets | {len(todo):,} wallets to build, {procs} processes", flush=True)
    paths = [data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"]
    batch = []
    with Pool(procs, initializer=_init, initargs=(paths,)) as pool:
        for w, at, rep, err in pool.imap_unordered(_one, jobs(), chunksize=8):
            if err:
                stats["errors"] += 1
                print(f"brackets | {w}: {err}", flush=True)
                continue
            alls = rep.get("all", {})
            batch.append((w, int(time.time()), at, sum(c[N] for c in alls.values()), round(sum(c[PNL] for c in alls.values()), 2),
                          zlib.compress(json.dumps(rep, separators=(",", ":")).encode())))
            stats["built"] += 1
            if len(batch) >= 500:
                with out:
                    out.executemany("INSERT OR REPLACE INTO brackets VALUES (?,?,?,?,?,?)", batch)
                batch = []
            if time.time() - last >= report:
                last = time.time()
                print(f"brackets | {stats['built']:,} of {len(todo):,} built, {stats['errors']} errors, {stats['built'] / (time.time() - t0) * 60:,.0f}/min", flush=True)
    if batch:
        with out:
            out.executemany("INSERT OR REPLACE INTO brackets VALUES (?,?,?,?,?,?)", batch)
    overall(out)
    print(f"brackets | done: {stats}", flush=True)
    return stats


def overall(db) -> None:
    """Sum every wallet's cells, and count per cell how many wallets lose money there (the bands that usually leak)."""
    tot: dict = defaultdict(lambda: [0] * WIDTH)
    wal: dict = defaultdict(lambda: [0, 0])
    for (blob,) in db.execute("SELECT data FROM brackets"):
        for win, cells in json.loads(zlib.decompress(blob)).items():
            for k, c in cells.items():
                t = tot[(win, k)]
                for i in range(WIDTH):
                    t[i] += c[i]
                if c[WON] + c[LOST] > 0:
                    wal[(win, k)][0] += 1
                    wal[(win, k)][1] += c[PNL] < 0
    with db:
        db.execute("DELETE FROM overall")
        db.executemany("INSERT INTO overall VALUES (?,?,?,?,?)",
                       [(w, k, json.dumps([round(x, 2) for x in t]), wal[(w, k)][0], wal[(w, k)][1]) for (w, k), t in tot.items()])
