"""Copy verdict per wallet and bet size x price band ("which bands to copy at the full ratio, which at a reduced
ratio, which to skip") -> verdicts.db. Built from brackets.db; the shortlist comes from strategy.db and timeline.db.

Per band (a cell of brackets.py) and period:
- z = edge / its standard error, from the bets held to resolution: edge = bet win rate - price paid, standard error =
  sqrt(p (1 - p) / held bets) with p = the price paid. z >= 2 means the edge is very unlikely to be luck;
- copy   : realized PnL > 0 and z >= 2. Proven: follow at the full ratio;
- skip   : realized PnL < 0 and (z <= -1, or the money returned <= -5%). A leak: do not copy;
- reduce : everything else with at least MIN_SETTLED settled orders. Mixed evidence: follow at a reduced ratio;
- few    : fewer than MIN_SETTLED settled orders. Not judged: follow at a reduced ratio.
Bands the wallet mostly resells before resolution (fewer than MIN_HELD held bets, or held bets under half of the
settled orders) are judged on the money returned instead of z: copy at >= +5% over >= 30 settled orders, skip at <= -5%.
Such a wallet keeps mostly the bets it could not sell, so its held bets understate it.
"suspect": an edge of >= 30c over >= 20 held bets, too good to come from forecasting alone (e.g. buying after the
outcome is known). Check the timing before copying such a band.

Per wallet and period: PnL, the PnL with its skip bands left out ("kept"), what skipping changes, and the cells per verdict.
"""
from __future__ import annotations

import json
import math
import time
import zlib

from .brackets import H_LOST, H_SHARES, H_USD, H_WON, LOST, N, PNL, USD, USD_SETTLED, WON

MIN_SETTLED = 10
MIN_HELD = 10
WINDOWS = ("all", "90d", "30d")  # stored per wallet for the lists; any period can be judged on demand
MIN_ORDERS = 10  # wallets with fewer all-time buy orders are not stored

COPY, REDUCE, SKIP, FEW = "copy", "reduce", "skip", "few"


def judge(c: list) -> dict:
    """The verdict of one cell, with the numbers it rests on."""
    settled = c[WON] + c[LOST]
    held = c[H_WON] + c[H_LOST]
    ret = c[PNL] / c[USD_SETTLED] if c[USD_SETTLED] > 0 else None
    z = edge = None
    if held and c[H_SHARES] > 0:
        p = min(max(c[H_USD] / c[H_SHARES], 0.01), 0.99)
        edge = c[H_WON] / held - c[H_USD] / c[H_SHARES]
        z = edge / math.sqrt(p * (1 - p) / held)
    if settled < MIN_SETTLED:
        v = FEW
    elif held >= MIN_HELD and held >= 0.5 * settled:
        if c[PNL] > 0 and z >= 2:
            v = COPY
        elif c[PNL] < 0 and (z <= -1 or (ret is not None and ret <= -0.05)):
            v = SKIP
        else:
            v = REDUCE
    else:  # mostly resold before resolution: judge on the money
        if c[PNL] > 0 and ret is not None and ret >= 0.05 and settled >= 30:
            v = COPY
        elif c[PNL] < 0 and ret is not None and ret <= -0.05:
            v = SKIP
        else:
            v = REDUCE
    return {"v": v, "z": None if z is None else round(z, 2), "edge": None if edge is None else round(edge, 4),
            "ret": None if ret is None else round(ret, 4), "settled": settled, "held": held,
            "suspect": edge is not None and edge >= 0.30 and held >= 20}


def judge_window(cells: dict) -> dict:
    """{"cells": {"s,p": judge()}, "pnl", "kept_pnl", "skip_pnl", "usd", "skip_usd", and cells per verdict}."""
    out = {"cells": {}, "pnl": 0.0, "kept_pnl": 0.0, "skip_pnl": 0.0, "usd": 0.0, "skip_usd": 0.0, COPY: 0, REDUCE: 0, SKIP: 0, FEW: 0, "suspect": 0}
    for k, c in cells.items():
        j = judge(c)
        out["cells"][k] = j
        out[j["v"]] += 1
        out["suspect"] += j["suspect"]
        out["pnl"] += c[PNL]
        out["usd"] += c[USD]
        if j["v"] == SKIP:
            out["skip_pnl"] += c[PNL]
            out["skip_usd"] += c[USD]
        else:
            out["kept_pnl"] += c[PNL]
    for k in ("pnl", "kept_pnl", "skip_pnl", "usd", "skip_usd"):
        out[k] = round(out[k], 2)
    return out


def shortlist(data_dir) -> dict:
    """The copy shortlist: {wallet: strategy type or None}. The "copy" wallets of candidates.db (judged on evidence, any
    age: copycheck/walkforward.py). Without candidates.db, the old stage-2 rule: not a 95c+ buyer, not fast, edge on
    single bets >= 3c, and a profitable phase of 4+ weeks earning >= $50 a day."""
    import sqlite3
    from pathlib import Path

    data_dir = Path(data_dir)
    if (data_dir / "candidates.db").exists():
        c = sqlite3.connect(f"file:{data_dir / 'candidates.db'}?mode=ro", uri=True)
        picked = [w for (w,) in c.execute("SELECT wallet FROM candidates WHERE status = 'copy'")]
        types: dict = {}
        if (data_dir / "strategy.db").exists():
            s = sqlite3.connect(f"file:{data_dir / 'strategy.db'}?mode=ro", uri=True)
            types = dict(s.execute("SELECT wallet, type FROM strategy"))
        return {w: types.get(w) for w in picked}
    t = sqlite3.connect(f"file:{data_dir / 'timeline.db'}?mode=ro", uri=True)
    ph = {w: json.loads(rep)["phase"] for w, rep in t.execute("SELECT wallet, report FROM timeline WHERE phase_weeks >= 4")}
    s = sqlite3.connect(f"file:{data_dir / 'strategy.db'}?mode=ro", uri=True)
    out = {}
    for w, ty, f, r in s.execute("SELECT wallet, type, flags, report FROM strategy"):
        if w not in ph or ty == "95c+ buyer" or "fast" in json.loads(f):
            continue
        if (json.loads(r)["outcome"].get("edge_singles") or 0) >= 0.03 and ph[w]["pnl_per_day"] >= 50:
            out[w] = ty
    return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS verdicts (
    wallet    TEXT NOT NULL,
    win       TEXT NOT NULL,      -- all, 90d, 30d
    shortlist INTEGER NOT NULL,   -- 1: on the stage-2 shortlist
    type      TEXT,               -- stage-2 strategy type, if profiled
    orders    INTEGER NOT NULL,
    usd       REAL NOT NULL,
    pnl       REAL NOT NULL,      -- realized PnL of all its bands
    kept_pnl  REAL NOT NULL,      -- with the skip bands left out
    gain      REAL NOT NULL,      -- kept_pnl - pnl: what skipping the leaks is worth
    skip_usd  REAL NOT NULL,      -- money it put into skip bands
    n_copy INTEGER NOT NULL, n_reduce INTEGER NOT NULL, n_skip INTEGER NOT NULL, n_few INTEGER NOT NULL,
    n_suspect INTEGER NOT NULL,   -- bands with a too-good edge (see "suspect")
    best      TEXT,               -- the copy band with the most PnL, "s,p"
    worst     TEXT,               -- the skip band with the most loss, "s,p"
    list      TEXT,               -- copy | observe | NULL (candidates.db)
    size      REAL,               -- copy size now: 1 full, 0.5 half (back from a 7-30 day pause, for 14 days)
    gap_days  REAL,               -- days since its last buy
    pause_days REAL,              -- the pause of 3+ days it came back from in the last 14 days, if any
    note      TEXT,               -- why the pause rule changed its list or size
    PRIMARY KEY (wallet, win)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS verdicts_list ON verdicts (win, shortlist, kept_pnl);
CREATE TABLE IF NOT EXISTS overall (
    win    TEXT NOT NULL,
    cell   TEXT NOT NULL,
    copy INTEGER NOT NULL, reduce INTEGER NOT NULL, skip INTEGER NOT NULL, few INTEGER NOT NULL,  -- wallets per verdict
    copy_pnl REAL NOT NULL, skip_pnl REAL NOT NULL,
    PRIMARY KEY (win, cell)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _one(args: tuple) -> tuple:
    wallet, blob = args
    windows = json.loads(zlib.decompress(blob))
    res = {}
    for w in WINDOWS:
        cells = windows.get(w)
        if not cells:
            continue
        j = judge_window(cells)
        copies = [(cells[k][PNL], k) for k, x in j["cells"].items() if x["v"] == COPY]
        skips = [(cells[k][PNL], k) for k, x in j["cells"].items() if x["v"] == SKIP]
        res[w] = {"orders": sum(c[N] for c in cells.values()), "j": {k: v for k, v in j.items() if k != "cells"},
                  "cells": {k: (x["v"], cells[k][PNL]) for k, x in j["cells"].items()},
                  "best": max(copies)[1] if copies else None, "worst": min(skips)[1] if skips else None}
    return wallet, res


def run(data_dir, procs: int = 12, report: float = 60.0) -> dict:
    """Judge every wallet with at least MIN_ORDERS buy orders, rebuilding verdicts.db from scratch."""
    import sqlite3
    from collections import defaultdict
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    short = shortlist(data_dir)
    s = sqlite3.connect(f"file:{data_dir / 'strategy.db'}?mode=ro", uri=True)
    types = dict(s.execute("SELECT wallet, type FROM strategy"))
    cand: dict = {}
    if (data_dir / "candidates.db").exists():
        c = sqlite3.connect(f"file:{data_dir / 'candidates.db'}?mode=ro", uri=True)
        # size is always 1 since the weighted score (2 Dec 2026): a pause is one of its measures, not a half-size rule
        cand = {r[0]: r[1:] for r in c.execute("SELECT wallet, status, 1.0, last_buy_gap_days, json_extract(prof, '$.pause_days'), NULL FROM candidates")}
    tmp = data_dir / "verdicts.db.tmp"
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    out.executescript(SCHEMA)
    b = sqlite3.connect(f"file:{data_dir / 'brackets.db'}?mode=ro", uri=True, check_same_thread=False)
    total = b.execute("SELECT count(*) FROM brackets WHERE orders >= ?", (MIN_ORDERS,)).fetchone()[0]
    print(f"verdicts | {total:,} wallets, shortlist {len(short)}", flush=True)
    agg = defaultdict(lambda: [0, 0, 0, 0, 0.0, 0.0])
    idx = {COPY: 0, REDUCE: 1, SKIP: 2, FEW: 3}
    done, batch, t0, last = 0, [], time.time(), time.time()
    with Pool(procs) as pool:
        for wallet, res in pool.imap_unordered(_one, b.execute("SELECT wallet, data FROM brackets WHERE orders >= ?", (MIN_ORDERS,)), chunksize=64):
            for w, r in res.items():
                j = r["j"]
                batch.append((wallet, w, int(wallet in short), types.get(wallet), r["orders"], j["usd"], j["pnl"], j["kept_pnl"],
                              round(j["kept_pnl"] - j["pnl"], 2), j["skip_usd"], j[COPY], j[REDUCE], j[SKIP], j[FEW], j["suspect"], r["best"], r["worst"],
                              *cand.get(wallet, (None, None, None, None, None))))
                for k, (v, pnl) in r["cells"].items():
                    a = agg[(w, k)]
                    a[idx[v]] += 1
                    if v == COPY:
                        a[4] += pnl
                    elif v == SKIP:
                        a[5] += pnl
            done += 1
            if len(batch) >= 5000:
                out.executemany("INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                out.commit()
                batch = []
            if time.time() - last >= report:
                last = time.time()
                print(f"verdicts | {done:,} of {total:,}, {done / (time.time() - t0) * 60:,.0f}/min", flush=True)
    if batch:
        out.executemany("INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
    out.executemany("INSERT INTO overall VALUES (?,?,?,?,?,?,?,?)", [(w, k, *a[:4], round(a[4], 2), round(a[5], 2)) for (w, k), a in agg.items()])
    out.execute("INSERT OR REPLACE INTO meta VALUES ('built_at', ?)", (str(int(time.time())),))
    out.execute("INSERT OR REPLACE INTO meta VALUES ('shortlist', ?)", (json.dumps(sorted(short)),))
    out.commit()
    out.close()
    tmp.replace(data_dir / "verdicts.db")
    print(f"verdicts | done: {done:,} wallets in {(time.time() - t0) / 60:.1f} min", flush=True)
    return {"wallets": done, "shortlist": len(short)}
