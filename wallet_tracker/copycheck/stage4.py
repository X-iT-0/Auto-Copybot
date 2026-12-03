"""Stage 4 of plan v2: replay copying each shortlisted wallet at the user's conditions -> data/stage4.db.

Conditions: $1,000 per wallet (a buy is skipped when it would put more than $1,000 of the wallet's money in open positions,
or more than its cash after losses; profits are not reinvested), ratio 1:1 to 1:100, $1 minimum
order, 1c slippage (buys at +1c, sells at -1c, capped to 0.1c..99.9c). Every trade is copied: buys, sells (the same share
of the copy as of the target's position), both legs of hedges, splits (a buy of both outcomes at 50c) and merges (a sale
of both outcomes at 50c). Resolved positions pay out at their market's resolution time.

Honest by construction, no result is scored on the data it was chosen on:
- period A (choose) = 120 to 60 days ago, period B (score) = the last 60 days, reported for 7, 14, 30 and 60 days by the
  time a position finished;
- the ratio is the lowest (largest copies) that fitted $1,000 in period A: copies skipped for lack of money <= 1% of the
  money the copies asked for. A wallet without trades in period A is chosen on B and flagged;
- band verdicts (history/verdicts.py) come from the wallet's orders before period B only.

Variants:
- rounding: "fill" = each fill rounded up to $1; "order" = fills of one order (same time, market, outcome) merged, then
  rounded up; "position" = the first buy of a position rounded up, later buys under $1 added up until they reach $1;
- mode: "flat" = every band at the same ratio; "verdict" = copy bands at full size, reduce/few/new bands at 1/2, skip bands
  not copied; "soft" = as verdict, but skip bands at 1/4.
"""
from __future__ import annotations

import bisect
import heapq
import json
import time
from collections import defaultdict

from ..history.brackets import PRICE_EDGES, SIZE_EDGES

DAY = 86_400
RATIOS = (1, 2, 5, 10, 20, 30, 50, 100)
BANKROLL = 1000.0
MIN_ORDER = 1.0
SLIP = 0.01
FIT = 0.01  # a ratio fits when copies skipped for lack of money are at most 1% of the money asked for
REPORT_DAYS = (7, 14, 30, 60)
ROUNDINGS = ("fill", "order", "position")
MODES = ("flat", "verdict", "soft")
SIZE_BY_VERDICT = {
    "flat": {},
    "verdict": {"copy": 1.0, "reduce": 0.5, "few": 0.5, "new": 0.5, "skip": 0.0},
    "soft": {"copy": 1.0, "reduce": 0.5, "few": 0.5, "new": 0.5, "skip": 0.25},
}
EPS = 1e-9


def band(usd: float, price: float) -> str:
    return f"{bisect.bisect_right(SIZE_EDGES, usd)},{bisect.bisect_right(PRICE_EDGES, price)}"


def units(rows: list[dict], start: int, end: int, merge: bool) -> list[tuple]:
    """The target's actions in [start, end) in time order: (ts, kind, cid, outcome, usd, shares, price).
    kind: B buy, S sell, P split (both outcomes), M merge (both outcomes). merge=True joins the fills of one order."""
    out: list = []
    acc: dict = {}
    for r in rows:
        ts = r["ts"]
        if ts < start or ts >= end or not r["condition_id"]:
            continue
        t = r["type"]
        if t == "TRADE" and r["size"] > 0:
            kind = "B" if r["side"] == "BUY" else "S"
            if merge and kind == "B":
                k = (ts, r["condition_id"], r["outcome_index"])
                a = acc.get(k)
                if a is not None:
                    a[4] += r["usdc"]
                    a[5] += r["size"]
                    continue
                a = [ts, "B", r["condition_id"], r["outcome_index"], r["usdc"], r["size"], 0.0]
                acc[k] = a
                out.append(a)
            else:
                out.append([ts, kind, r["condition_id"], r["outcome_index"], r["usdc"], r["size"], r["price"]])
        elif t == "SPLIT" and r["size"] > 0:
            out.append([ts, "P", r["condition_id"], None, r["usdc"], r["size"], 0.5])
        elif t == "MERGE" and r["size"] > 0:
            out.append([ts, "M", r["condition_id"], None, r["usdc"], r["size"], 0.5])
    for a in out:
        if a[1] == "B":
            a[6] = a[4] / a[5]
    out.sort(key=lambda a: a[0])
    return [tuple(a) for a in out]


class Copy:
    """One copy run: a wallet's actions replayed at a ratio, a rounding and band sizes, with $1,000 of its own."""

    def __init__(self, markets: dict, ratio: float, rounding: str, sizes: dict | None = None, verdicts: dict | None = None,
                 limit: bool = True, slip: float = SLIP, floor: float = MIN_ORDER, exit: str = "follow"):
        """exit: how the copy follows the target's sales and merges. "follow" = at its price - slip; "stress" = at its price
        - slip - 30% of p(1-p) (a late seller on a moving market: 8.5c lower at 50c, 3.5c at 9c); "hold" = never sells,
        every position is kept to resolution."""
        self.mk, self.ratio, self.rounding = markets, ratio, rounding
        self.exit = exit
        self.sizes, self.verdicts = sizes or {}, verdicts or {}
        self.limit, self.slip, self.floor = limit, slip, floor
        self.cash = BANKROLL
        self.pos: dict = {}  # (cid, outcome) -> position
        self.due: list = []  # heap of (close_ts, cid, outcome)
        self.done: list = []  # finished positions: (open_ts, close_ts, cost, pnl)
        self.asked = self.skipped = 0.0
        self.skips = 0
        self.peak_open = 0.0
        self.open_cost = 0.0

    # -- money
    def _open(self, ts: int, cid: str, o: int) -> dict:
        k = (cid, o)
        p = self.pos.get(k)
        if p is None:
            p = {"open": ts, "cost": 0.0, "sh": 0.0, "tsh": 0.0, "proc": 0.0, "owed": 0.0}
            self.pos[k] = p
            m = self.mk.get(cid)
            if m and m[0]:
                heapq.heappush(self.due, (m[0], cid, o))
        return p

    def _close(self, k: tuple, ts: int, payout: float | None) -> None:
        p = self.pos.pop(k, None)
        if p is None or p["cost"] <= EPS:
            return
        value = p["sh"] * payout if payout is not None else 0.0
        self.cash += value
        self.open_cost -= p["cost"]
        self.done.append((p["open"], ts, p["cost"], p["proc"] + value - p["cost"], p["proc"] > 0))  # last: sold any

    def settle_until(self, ts: int) -> None:
        while self.due and self.due[0][0] <= ts:
            close, cid, o = heapq.heappop(self.due)
            k = (cid, o)
            if k in self.pos:
                m = self.mk[cid]
                pay = m[1][o] if isinstance(o, int) and 0 <= o < len(m[1]) else 0.0
                self._close(k, close, pay)

    def _buy(self, ts: int, cid: str, o: int, usd_target: float, sh_target: float, price: float, key_usd: float) -> None:
        size = self.sizes.get(self.verdicts.get(band(key_usd, price), "new"), 1.0) if self.sizes else 1.0
        p = self._open(ts, cid, o)
        p["tsh"] += sh_target
        if size <= 0 or usd_target <= 0 or price <= 0:  # a skipped band, or shares the target got for nothing
            return
        want = usd_target / self.ratio * size
        if self.rounding == "position":
            if p["cost"] <= EPS and p["owed"] <= EPS:
                want = max(want, self.floor)  # every position is copied
            else:
                p["owed"] += want
                if p["owed"] < self.floor:
                    return
                want, p["owed"] = p["owed"], 0.0
        else:
            want = max(want, self.floor)
        self.asked += want
        # the wallet's $1,000: no more than that open at once (profits are not reinvested), and never more than its cash
        if self.limit and (want > self.cash + EPS or self.open_cost + want > BANKROLL + EPS):
            self.skipped += want
            self.skips += 1
            return
        px = min(max(price + self.slip, 0.001), 0.999)
        self.cash -= want
        self.open_cost += want
        p["cost"] += want
        p["sh"] += want / px
        self.peak_open = max(self.peak_open, self.open_cost)

    def _sell(self, ts: int, cid: str, o: int, sh_target: float, price: float) -> None:
        p = self.pos.get((cid, o))
        if p is None or p["tsh"] <= EPS:
            return  # a position the copy never held (opened before the period)
        if self.exit == "hold":
            return
        f = min(sh_target / p["tsh"], 1.0)
        p["tsh"] -= sh_target if f < 1 else p["tsh"]
        sold = p["sh"] * f
        cut = self.slip + (0.3 * price * (1 - price) if self.exit == "stress" else 0.0)
        got = sold * max(min(price - cut, 0.999), 0.001) if price > 0 else 0.0
        p["sh"] -= sold
        p["proc"] += got
        self.cash += got
        if p["sh"] <= 1e-6 and p["tsh"] <= 1e-6 * max(1.0, sh_target):
            self._close((cid, o), ts, None)

    def step(self, u: tuple) -> None:
        ts, kind, cid, o, usd, sh, price = u
        self.settle_until(ts)
        if kind == "B":
            self._buy(ts, cid, o, usd, sh, price, usd)
        elif kind == "S":
            self._sell(ts, cid, o, sh, price)
        elif kind == "P":  # split: $usd buys `sh` shares of each outcome; copied as two buys at 50c
            for leg in (0, 1):
                self._buy(ts, cid, leg, usd / 2, sh, 0.5 - self.slip, usd)  # no slippage: a split is not a trade
        elif kind == "M":
            for leg in (0, 1):
                self._sell(ts, cid, leg, sh, 0.5 + self.slip)

    def run(self, us: list[tuple], end: int) -> "Copy":
        for u in us:
            self.step(u)
        self.settle_until(end)
        return self

    def result(self, end: int) -> dict:
        done = sorted(self.done, key=lambda x: x[1])
        pnl = {f"pnl_{d}": round(sum(x[3] for x in done if x[1] >= end - d * DAY), 2) for d in REPORT_DAYS}
        eq = dd = peak = 0.0
        for x in done:
            eq += x[3]
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        run = worst = 0
        for x in sorted(done, key=lambda x: x[0]):
            run = run + 1 if x[3] < 0 else 0
            worst = max(worst, run)
        money = sum(x[2] for x in done) + self.open_cost
        return {**pnl, "money_in": round(money, 2), "peak_open": round(self.peak_open, 2), "skips": self.skips,
                "skip_share": round(self.skipped / self.asked, 4) if self.asked else 0.0, "positions": len(done) + len(self.pos),
                "finished": len(done), "open_cost": round(self.open_cost, 2), "max_dd": round(dd, 2), "loss_run": worst,
                "won": sum(1 for x in done if x[3] > 0)}


def own_result(us: list[tuple], markets: dict, end: int) -> dict:
    """The wallet's own PnL on the same positions: ratio 1, no floor, no slippage, no money limit."""
    c = Copy(markets, 1.0, "order", limit=False, slip=0.0, floor=0.0).run(us, end)
    return c.result(end)


def verdicts_before(rows: list[dict], markets: dict, cutoff: int) -> dict:
    """Band verdicts from the orders placed before `cutoff`, with only resolutions known by then."""
    from ..history.brackets import compute
    from ..history.verdicts import judge

    known = {cid: m for cid, m in markets.items() if m[0] and m[0] < cutoff}
    cells = compute([r for r in rows if r["ts"] < cutoff], known, now=cutoff).get("all", {})
    return {k: judge(c)["v"] for k, c in cells.items()}


def wallet_runs(rows: list[dict], markets: dict, now: int) -> dict:
    """Every variant for one wallet: ratios chosen on period A, results on period B."""
    b0 = now - 60 * DAY
    a0 = now - 120 * DAY
    verdicts = verdicts_before(rows, markets, b0)
    us_a = {m: units(rows, a0, b0, m) for m in (False, True)}
    us_b = {m: units(rows, b0, now, m) for m in (False, True)}
    out = {"own": own_result(us_b[True], markets, now), "verdict_cells": {v: sum(1 for x in verdicts.values() if x == v) for v in ("copy", "reduce", "skip", "few")},
           "runs": []}
    variants = [("flat", r) for r in ROUNDINGS] + [(m, "order") for m in MODES if m != "flat"]
    for mode, rounding in variants:
        sizes = SIZE_BY_VERDICT[mode]
        merge = rounding != "fill"
        fit = {}
        for ratio in RATIOS:
            if us_a[merge]:
                a = Copy(markets, ratio, rounding, sizes, verdicts).run(us_a[merge], b0).result(b0)
                fit[ratio] = a["skip_share"] <= FIT
        b_all = {}
        for ratio in RATIOS:
            b_all[ratio] = Copy(markets, ratio, rounding, sizes, verdicts).run(us_b[merge], now).result(now)
        if fit:
            ok = [r for r in RATIOS if fit[r]]
            chosen, how = (ok[0], "A") if ok else (RATIOS[-1], "A: none fit")
        else:
            ok = [r for r in RATIOS if b_all[r]["skip_share"] <= FIT]
            chosen, how = (ok[0], "B: no trades in A") if ok else (RATIOS[-1], "B: none fit")
        for ratio in RATIOS:
            out["runs"].append({"mode": mode, "rounding": rounding, "ratio": ratio, "chosen": int(ratio == chosen), "how": how if ratio == chosen else None, **b_all[ratio]})
    return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    wallet TEXT NOT NULL, mode TEXT NOT NULL, rounding TEXT NOT NULL, ratio INTEGER NOT NULL,
    chosen INTEGER NOT NULL,      -- 1: the ratio chosen on period A for this mode and rounding
    how TEXT,                     -- how it was chosen (A, A: none fit, B: no trades in A, B: none fit)
    pnl_7 REAL, pnl_14 REAL, pnl_30 REAL, pnl_60 REAL,   -- copy PnL of positions finished in the last N days
    money_in REAL, peak_open REAL, skips INTEGER, skip_share REAL, positions INTEGER, finished INTEGER,
    open_cost REAL, max_dd REAL, loss_run INTEGER, won INTEGER,
    PRIMARY KEY (wallet, mode, rounding, ratio)
);
CREATE TABLE IF NOT EXISTS wallets (
    wallet TEXT PRIMARY KEY, built_at INTEGER NOT NULL, type TEXT,
    own TEXT NOT NULL,            -- JSON: the wallet's own result on the same positions
    verdict_cells TEXT NOT NULL,  -- JSON: bands per verdict, from before period B
    error TEXT
);
"""

_MK: dict = {}
_H = None


def _init(market_paths: list, hist_path) -> None:
    global _MK, _H
    import sqlite3

    from ..history.timeline import load_markets

    _MK = load_markets(market_paths)
    _H = sqlite3.connect(f"file:{hist_path}?mode=ro", uri=True)


def _one(args: tuple) -> tuple:
    from ..history.universe import decode_rows

    wallet, now = args
    try:
        r = _H.execute("SELECT data FROM hist WHERE wallet=?", (wallet,)).fetchone()
        if not r:
            return wallet, None, "no history"
        rows = sorted(decode_rows(r[0]), key=lambda x: x["ts"])
        return wallet, wallet_runs(rows, _MK, now), None
    except Exception as e:  # noqa: BLE001
        return wallet, None, f"{type(e).__name__}: {e}"[:300]


def run(data_dir, procs: int = 12, wallets: list[str] | None = None) -> dict:
    """Replay the shortlist (or the given wallets) -> stage4.db, rebuilt from scratch."""
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    from ..history.verdicts import shortlist

    data_dir = Path(data_dir)
    short = shortlist(data_dir)
    todo = wallets or sorted(short)
    now = int(time.time())
    tmp = data_dir / "stage4.db.tmp"
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    out.executescript(SCHEMA)
    paths = [data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"]
    t0 = time.time()
    print(f"stage4 | {len(todo)} wallets, {procs} processes", flush=True)
    done = errors = 0
    with Pool(procs, initializer=_init, initargs=(paths, data_dir / "history_full.db")) as pool:
        for wallet, res, err in pool.imap_unordered(_one, [(w, now) for w in todo]):
            done += 1
            if err:
                errors += 1
                out.execute("INSERT OR REPLACE INTO wallets VALUES (?,?,?,?,?,?)", (wallet, now, short.get(wallet), "{}", "{}", err))
                print(f"stage4 | {wallet}: {err}", flush=True)
            else:
                out.execute("INSERT OR REPLACE INTO wallets VALUES (?,?,?,?,?,?)",
                            (wallet, now, short.get(wallet), json.dumps(res["own"]), json.dumps(res["verdict_cells"]), None))
                out.executemany("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                [(wallet, x["mode"], x["rounding"], x["ratio"], x["chosen"], x["how"], x["pnl_7"], x["pnl_14"], x["pnl_30"],
                                  x["pnl_60"], x["money_in"], x["peak_open"], x["skips"], x["skip_share"], x["positions"], x["finished"],
                                  x["open_cost"], x["max_dd"], x["loss_run"], x["won"]) for x in res["runs"]])
            out.commit()
            if done % 25 == 0:
                print(f"stage4 | {done} of {len(todo)}, {errors} errors, {(time.time() - t0) / 60:.1f} min", flush=True)
    out.close()
    tmp.replace(data_dir / "stage4.db")
    print(f"stage4 | done: {done} wallets, {errors} errors, {(time.time() - t0) / 60:.1f} min", flush=True)
    return {"wallets": done, "errors": errors}
