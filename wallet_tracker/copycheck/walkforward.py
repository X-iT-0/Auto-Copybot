"""Walk-forward copy test: pick wallets on many past dates using only what was known on each date, copy each pick for
the next 14 days, and score it -> data/walkforward.db. Answers how much evidence a wallet needs before copying it pays,
whatever the wallet's age: a wallet created 3 days before a date competes like any other.

Decision dates: every 7 days, from 90 to 14 days ago. On each date T, a wallet's evidence counts only positions finished
before T (resolved, or sold out of) and orders placed before T:
- held bets: positions kept to resolution (no sale or merge), won when the outcome paid more than 50c a share, 50-50
  resolutions left out; edge = win rate - average price paid; z = edge / sqrt(mean p(1-p) / n);
- realized PnL of every finished position, and of those finished in the 30 days before T;
- age (days since its first activity), active days in the 30 days before T, share of buy money at 95c+.
- money evidence: per finished position, return r = PnL / cost (capped at 10x); money_z = mean r / its standard error.
  It covers wallets that make money by selling before resolution or by sizing, whose held bets understate them.
Paused wallets: every buy that ends a pause of 7+ days (in the same window) is also a pick, judged on what was known just
before that buy and copied from it, so a wallet's return after a pause is measured, not assumed.
A wallet is kept for scoring when, on T: 10+ held bets with z >= 1.5, or 10+ finished positions with money_z >= 1.5;
realized PnL > 0; and a buy in the 7 days before T.
These are deliberately loose: the analysis slices the results by stricter evidence to find where copying starts to pay.

Each kept (wallet, T) is copied from T to T+14 days at $1,000 with stage-4 conditions, $1 per position rounding, and a
ratio recalculated every day: the lowest ratio of 1, 2, 5, ..., 100 at which the wallet's largest open money over the
previous 30 days fits $1,000 (1:100 when none does). Positions keep settling until today.
"""
from __future__ import annotations

import bisect
import json
import math
import time

from .profile import Profile, pause_class
from .stage4 import BANKROLL, DAY, RATIOS, Copy, units

HORIZON = 14 * DAY
STEP = 7 * DAY
FIRST = 90 * DAY
LAST = 14 * DAY
MIN_HELD, MIN_Z, RECENT = 10, 1.5, 7 * DAY
PAUSE = 3 * DAY  # a buy after this long without one is a "resume" pick (3 days: the pause classes start at 3)


def dates(now: int) -> list[int]:
    out, t = [], now - FIRST
    while t <= now - LAST:
        out.append(t)
        t += STEP
    return out


class Evidence:
    """What was known about a wallet on any date T (see the module docstring), from prefix sums over its finished
    positions (ordered by finish time) and its buys (ordered by time), so each date costs a binary search."""

    def __init__(self, pos: list[dict], markets: dict, buys: list[tuple], first_ts: int):
        fin = []
        for p in pos:
            c = p["close_ts"]
            if p["value"] is None or c is None:
                continue
            if p["settled"] == "market" and not (markets.get(p["cid"]) or (None,))[0]:
                continue  # resolved, but when is unknown: never counted, so nothing from after T leaks in
            h = None
            if p["settled"] in ("market", "redeem") and p["shares"] > 0 and p["out_shares"] <= 0.001 * p["shares"]:
                v = p["value"] / p["shares"]
                if abs(v - 0.5) >= 0.05:
                    h = (v > 0.5, min(max(p["cost"] / p["shares"], 0.01), 0.99))
            fin.append((max(c, p["open_ts"]), p["pnl"], p["cost"], h))  # known once both opened and finished
        fin.sort(key=lambda x: x[0])
        self.fin_ts = [x[0] for x in fin]
        # prefix sums: finished, pnl, cost, held n, held won, sum price, sum p(1-p), sum r, sum r^2 (r = position return)
        acc = [0, 0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0.0]
        self.pre = [tuple(acc)]
        for _, pnl, cost, h in fin:
            r = max(min(pnl / cost, 10.0), -1.0) if cost > 0 else 0.0  # capped at 10x so one long shot does not decide
            acc[0] += 1
            acc[1] += pnl
            acc[2] += cost
            acc[7] += r
            acc[8] += r * r
            if h:
                acc[3] += 1
                acc[4] += h[0]
                acc[5] += h[1]
                acc[6] += h[1] * (1 - h[1])
            self.pre.append(tuple(acc))
        self.buy_ts = [b[0] for b in buys]
        m = m95 = 0.0
        self.buy_pre = [(0.0, 0.0)]
        for _, u, pr in buys:
            m += u
            m95 += u if pr >= 0.95 else 0.0
            self.buy_pre.append((m, m95))
        self.first_ts = first_ts

    def at(self, T: int) -> dict:
        i = bisect.bisect_left(self.fin_ts, T)
        fin, pnl, cost, n, won, sp, var, sr, sr2 = self.pre[i]
        mz = None  # money evidence: mean position return / its standard error
        if fin >= 2:
            mean = sr / fin
            sd = math.sqrt(max(sr2 / fin - mean * mean, 0.0) * fin / (fin - 1))
            mz = mean / (sd / math.sqrt(fin)) if sd > 0 else None
        pnl30 = pnl - self.pre[bisect.bisect_left(self.fin_ts, T - 30 * DAY)][1]
        edge = z = None
        if n:
            edge = won / n - sp / n
            z = edge / math.sqrt(var / n / n) if var > 0 else None
        j = bisect.bisect_left(self.buy_ts, T)
        money, m95 = self.buy_pre[j]
        last = self.buy_ts[j - 1] if j else None
        k = bisect.bisect_left(self.buy_ts, T - 30 * DAY)
        days30 = len({ts // DAY for ts in self.buy_ts[k:j]})
        return {"held": n, "edge": None if edge is None else round(edge, 4), "z": None if z is None else round(z, 2),
                "money_z": None if mz is None else round(mz, 2), "mean_ret": round(sr / fin, 4) if fin else None,
                "pnl": round(pnl, 2), "pnl_30": round(pnl30, 2), "roi": round(pnl / cost, 4) if cost > 0 else None, "finished": fin,
                "age_days": round((T - self.first_ts) / DAY, 1), "active_30": days30,
                "last_buy_gap_days": None if last is None else round((T - last) / DAY, 2),
                "share_95": round(m95 / money, 4) if money > 0 else None, "buy_money": round(money, 2)}


def buys_of(rows: list[dict]) -> list[tuple]:
    """The wallet's buys in time order: (ts, usd, price, condition_id, outcome)."""
    return sorted((r["ts"], r["usdc"], r["price"], r["condition_id"], r["outcome_index"])
                  for r in rows if r["type"] == "TRADE" and r["side"] == "BUY" and r["size"] > 0)


def evidence(pos: list[dict], markets: dict, buys: list[tuple], first_ts: int, T: int) -> dict:
    return Evidence(pos, markets, buys, first_ts).at(T)


def kept(e: dict, recent: bool = True) -> bool:
    """Loose: either kind of evidence (bets held to resolution, or money returned over finished positions); with
    recent=True also a buy in the 7 days before (dated picks; a resume pick is a buy after a pause by definition)."""
    held_ok = e["held"] >= MIN_HELD and e["z"] is not None and e["z"] >= MIN_Z
    money_ok = e["finished"] >= MIN_HELD and e["money_z"] is not None and e["money_z"] >= MIN_Z
    if not ((held_ok or money_ok) and (e["pnl"] > 0 or e["pnl_30"] > 0)):  # recent profit counts too (the "recovering" class)
        return False
    return not recent or (e["last_buy_gap_days"] is not None and e["last_buy_gap_days"] * DAY <= RECENT)


def resumes(buys: list[tuple], now: int) -> list[tuple[int, int]]:
    """(time, previous buy) of each buy after a pause of PAUSE or more, inside the test window (90 to 14 days ago)."""
    out, prev = [], None
    for ts, _, _ in buys:
        if prev is not None and ts - prev >= PAUSE and now - FIRST <= ts <= now - LAST:
            out.append((ts, prev))
        prev = ts
    return out


def daily_open_peak(us: list[tuple], markets: dict, end: int) -> dict:
    """The wallet's own largest open money per day (ratio 1, no limits)."""
    c = Copy(markets, 1.0, "order", limit=False, slip=0.0, floor=0.0)
    peak: dict = {}
    for u in us:
        c.step(u)
        d = u[0] // DAY
        peak[d] = max(peak.get(d, 0.0), c.open_cost)
    c.settle_until(end)
    return peak


def ratio_for(peak: dict, day: int) -> float:
    """The lowest ratio at which the largest open money of the 30 days before `day` fits $1,000."""
    top = max((peak.get(d, 0.0) for d in range(day - 30, day)), default=0.0)
    for r in RATIOS:
        if top / r <= BANKROLL:
            return r
    return RATIOS[-1]


class RollingCopy(Copy):
    """A copy whose ratio is recalculated every day from the target's recent open money."""

    def __init__(self, markets: dict, peak: dict, **kw):
        super().__init__(markets, 1.0, "position", **kw)
        self.peak, self.day, self.ratios = peak, None, []

    def step(self, u: tuple) -> None:
        d = u[0] // DAY
        if d != self.day:
            self.day, self.ratio = d, ratio_for(self.peak, d)
            self.ratios.append(self.ratio)
        super().step(u)


def score(rows: list[dict], markets: dict, T: int, now: int, us_all: list[tuple] | None = None, peak: dict | None = None) -> dict:
    """Copy from T to T+14 days, settled until now; with the wallet's own result on the same trades.
    us_all / peak: the wallet's merged actions and daily open money over the whole window, computed once per wallet."""
    if us_all is None:
        us_all = units(rows, T - 60 * DAY, T + HORIZON, True)
    if peak is None:
        peak = daily_open_peak(us_all, markets, now)
    ts = [u[0] for u in us_all]
    us = us_all[bisect.bisect_left(ts, T):bisect.bisect_left(ts, T + HORIZON)]
    c = RollingCopy(markets, peak)
    for u in us:
        c.step(u)
    c.settle_until(now)
    r = c.result(now)
    alt = {}
    for mode in ("stress", "hold"):  # the same copy, but sales cost more, or are never followed
        a = RollingCopy(markets, peak, exit=mode)
        for u in us:
            a.step(u)
        a.settle_until(now)
        alt[mode] = (round(sum(x[3] for x in a.done), 2), round(a.open_cost, 2))
    own = Copy(markets, 1.0, "order", limit=False, slip=0.0, floor=0.0)
    for u in us:
        own.step(u)
    own.settle_until(now)
    done = own.done
    return {"copy_pnl": round(sum(x[3] for x in c.done), 2),
            "copy_pnl_sold": round(sum(x[3] for x in c.done if x[4]), 2), "copy_n_sold": sum(1 for x in c.done if x[4]),
            "copy_pnl_stress": alt["stress"][0], "copy_pnl_hold": alt["hold"][0], "copy_open_hold": alt["hold"][1],
            "copy_open": r["open_cost"], "copy_money": r["money_in"],
            "copy_peak": r["peak_open"], "copy_skip": r["skip_share"], "copy_dd": r["max_dd"], "copy_positions": r["positions"],
            "ratio_first": c.ratios[0] if c.ratios else None, "ratio_max": max(c.ratios) if c.ratios else None,
            "own_pnl": round(sum(x[3] for x in done), 2), "own_money": round(sum(x[2] for x in done) + own.open_cost, 2),
            "trades": len(us)}


def wallet(rows: list[dict], markets: dict, now: int) -> list[dict]:
    from ..history.timeline import positions

    rows = sorted(rows, key=lambda r: r["ts"])
    if not rows:
        return []
    pos, _ = positions(rows, markets)
    buys5 = buys_of(rows)
    buys = [b[:3] for b in buys5]
    ev = Evidence(pos, markets, buys, rows[0]["ts"])
    pr = Profile(pos, markets, buys5, rows[0]["ts"])
    keep = [(T, "date", {**e, "prof": pr.at(T)}) for T in dates(now) if rows[0]["ts"] < T for e in (ev.at(T),) if kept(e)]
    # paused wallets: judged just before the buy that ends a pause of 3+ days, copied from that buy
    keep += [(R, "resume", {**e, "prof": {**pr.at(R), "pause_class": pause_class((R - prev) / DAY), "pause_days": round((R - prev) / DAY, 1)}})
             for R, prev in resumes(buys, now) for e in (ev.at(R),) if kept(e, recent=False)]
    if not keep:
        return []
    keep.sort(key=lambda x: x[0])
    us_all = units(rows, keep[0][0] - 60 * DAY, now, True)
    peak = daily_open_peak(us_all, markets, now)
    return [{"T": T, "kind": k, **e, **score(rows, markets, T, now, us_all, peak)} for T, k, e in keep]


SCHEMA = """
CREATE TABLE IF NOT EXISTS picks (
    wallet TEXT NOT NULL, T INTEGER NOT NULL,
    kind TEXT NOT NULL,           -- date: picked on a decision date; resume: picked at the buy that ended a pause of 7+ days
    held INTEGER, edge REAL, z REAL, money_z REAL, mean_ret REAL, pnl REAL, pnl_30 REAL, roi REAL, finished INTEGER, age_days REAL,
    active_30 INTEGER, last_buy_gap_days REAL, share_95 REAL, buy_money REAL,
    copy_pnl REAL, copy_pnl_sold REAL, copy_n_sold INTEGER, copy_pnl_stress REAL, copy_pnl_hold REAL, copy_open_hold REAL, copy_open REAL, copy_money REAL, copy_peak REAL, copy_skip REAL, copy_dd REAL, copy_positions INTEGER,
    ratio_first REAL, ratio_max REAL, own_pnl REAL, own_money REAL, trades INTEGER,
    prof TEXT,                    -- the copy profile on T (profile.py), JSON
    PRIMARY KEY (wallet, T)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
COLS = ["held", "edge", "z", "money_z", "mean_ret", "pnl", "pnl_30", "roi", "finished", "age_days", "active_30", "last_buy_gap_days", "share_95", "buy_money",
        "copy_pnl", "copy_pnl_sold", "copy_n_sold", "copy_pnl_stress", "copy_pnl_hold", "copy_open_hold", "copy_open", "copy_money", "copy_peak", "copy_skip", "copy_dd", "copy_positions", "ratio_first", "ratio_max",
        "own_pnl", "own_money", "trades"]

_MK: dict = {}
_H = None
_R = None  # HistoryReader: snapshot plus the rows the sync process added (the lists read today's histories)
_MODEL: dict = {}


def _init(market_paths: list, hist_path, model: dict | None = None) -> None:
    global _MK, _H, _R, _MODEL
    _MODEL = model or {}
    import sqlite3

    from ..history.delta import HistoryReader
    from ..history.timeline import load_markets

    _MK = load_markets(market_paths)
    _H = sqlite3.connect(f"file:{hist_path}?mode=ro", uri=True)
    _R = HistoryReader(hist_path)


def _one(args: tuple) -> tuple:
    from ..history.universe import decode_rows

    w, now = args
    try:
        r = _H.execute("SELECT data FROM hist WHERE wallet=?", (w,)).fetchone()
        return w, wallet(decode_rows(r[0]), _MK, now) if r else [], None
    except Exception as e:  # noqa: BLE001
        return w, None, f"{type(e).__name__}: {e}"[:300]


def pool_of_wallets(data_dir, now: int) -> list[str]:
    """Every wallet that could be kept on some date: active in the window, and 10+ settled orders by now (a superset of
    10+ held bets or 10+ finished positions on any earlier date; nothing about how they turned out is used)."""
    import sqlite3
    import zlib

    from ..history.brackets import LOST, WON

    h = sqlite3.connect(f"file:{data_dir / 'history_full.db'}?mode=ro", uri=True)
    act = {w for w, f, last in h.execute("SELECT wallet, first_ts, last_ts FROM hist WHERE rows > 0 AND error IS NULL AND skipped IS NULL")
           if last and f and last >= now - FIRST - 7 * DAY and f <= now - LAST}
    b = sqlite3.connect(f"file:{data_dir / 'brackets.db'}?mode=ro", uri=True)
    out = []
    for w, blob in b.execute("SELECT wallet, data FROM brackets"):
        if w in act and sum(c[WON] + c[LOST] for c in json.loads(zlib.decompress(blob)).get("all", {}).values()) >= MIN_HELD:
            out.append(w)
    return out


def run(data_dir, procs: int = 12, limit: int | None = None, name: str = "walkforward.db") -> dict:
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    now = int(time.time())
    todo = pool_of_wallets(data_dir, now)
    if limit:
        todo = todo[:limit]
    tmp = data_dir / f"{name}.tmp"
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    out.executescript(SCHEMA)
    out.execute("INSERT INTO meta VALUES ('now', ?)", (str(now),))
    out.execute("INSERT INTO meta VALUES ('dates', ?)", (json.dumps(dates(now)),))
    paths = [data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"]
    t0 = last = time.time()
    print(f"walkforward | {len(todo):,} wallets, {len(dates(now))} dates, {procs} processes", flush=True)
    done = errors = picks = 0
    batch: list = []
    with Pool(procs, initializer=_init, initargs=(paths, data_dir / "history_full.db")) as pool:
        for w, res, err in pool.imap_unordered(_one, [(w, now) for w in todo], chunksize=16):
            done += 1
            if err:
                errors += 1
                print(f"walkforward | {w}: {err}", flush=True)
                continue
            for x in res:
                batch.append((w, x["T"], x["kind"], *[x[c] for c in COLS], json.dumps(x["prof"])))
            picks += len(res)
            if len(batch) >= 2000:
                out.executemany(f"INSERT INTO picks VALUES ({','.join('?' * (4 + len(COLS)))})", batch)
                out.commit()
                batch = []
            if time.time() - last >= 60:
                last = time.time()
                print(f"walkforward | {done:,} of {len(todo):,}, {picks:,} picks, {errors} errors, {done / (time.time() - t0) * 60:,.0f}/min", flush=True)
    if batch:
        out.executemany(f"INSERT INTO picks VALUES ({','.join('?' * (4 + len(COLS)))})", batch)
    out.commit()
    out.close()
    tmp.replace(data_dir / name)
    print(f"walkforward | done: {done:,} wallets, {picks:,} picks, {errors} errors, {(time.time() - t0) / 60:.1f} min", flush=True)
    return {"wallets": done, "picks": picks, "errors": errors}


# ------------------------------------------------------------------ the copy lists, set from this test

# The rule of 1 Dec 2026, kept as the baseline the weighted score is checked against (weights.check).
# Walk-forward of 1 Dec 2026 (97,947 picks over 11 dates, $1,000 each, copied 14 days): copying paid when the evidence was
# strong, at any age; weak evidence (z under 3) lost or broke even at every age.
# - held rule (z >= 5 over 30+ held bets, edge >= 3c): +$169 a pick, median +$38, positive on 11 of 11 dates;
# - money rule (money_z >= 5 over 30+ finished positions): +$151 a pick, 69% profitable, 11 of 11 dates; it adds wallets
#   that make money by selling early or by sizing (+$135 a pick on those the held rule misses);
# - either rule, wallets 7-30 days old: +$297 a pick, 77% profitable, 11 of 11 dates (under 7 days: too few to tell).
# Both rules also need no loss over the last 30 days and under half the buy money at 95c+.
# No activity rule for the lists (decision of 1 Dec 2026): a pause is not an exit, and copying an idle wallet costs nothing,
# since copies happen only when it trades. A wallet leaves the lists when its evidence weakens or it loses money.
COPY_RULE = {"min_n": 30, "min_z": 5.0, "min_edge": 0.03, "max_share_95": 0.5}
MAX_SHARE_95 = 0.15  # rule of 2 Dec 2026 (was 50%)
SCAN_DAYS = 90  # the lists are rebuilt from wallets with any activity in the last 90 days
OBSERVE_RULE = {"min_n": 10, "min_z": 3.0}


def gates(e: dict, p: dict) -> bool:
    """The two hard conditions of the rule of 2 Dec 2026: not losing over the last 30 days, under 15% of buy money at 95c+."""
    return e["pnl_30"] >= 0 and (e["share_95"] or 0) < MAX_SHARE_95


def status(e: dict) -> str | None:
    """The rule of 1 Dec 2026 (baseline only). copy: strong evidence of either kind, copy now. observe: promising, not yet proven (promoted as soon as its evidence
    is strong). None: neither. Neither age nor recent activity is a condition."""
    if e["pnl"] <= 0:
        return None
    z, mz = e["z"] if e["z"] is not None else -99, e.get("money_z") if e.get("money_z") is not None else -99
    held_ok = e["held"] >= COPY_RULE["min_n"] and z >= COPY_RULE["min_z"] and (e["edge"] or 0) >= COPY_RULE["min_edge"]
    money_ok = e["finished"] >= COPY_RULE["min_n"] and mz >= COPY_RULE["min_z"]
    if (held_ok or money_ok) and (e["share_95"] or 0) < COPY_RULE["max_share_95"] and e["pnl_30"] >= 0:
        return "copy"
    if (e["held"] >= OBSERVE_RULE["min_n"] and z >= OBSERVE_RULE["min_z"]) or (e["finished"] >= OBSERVE_RULE["min_n"] and mz >= OBSERVE_RULE["min_z"]):
        return "observe"
    return None


# The weighted copy score (rule of 2 Dec 2026, weights.py): copy = passes both gates and scores COPY_MIN+; observe =
# scores OBSERVE_MIN+ (or COPY_MIN+ but fails a gate). Out of sample on the walk-forward of 2 Dec 2026 (184,135 picks,
# 11 dates, $1,000 copied 14 days): score 50+ with both gates +$241 a pick, 71% profitable, positive on 11 of 11 dates
# (rule of 1 Dec: +$131, 64%); score 25+ +$109, 58%.
COPY_MIN, OBSERVE_MIN = 50.0, 25.0


def judge(e: dict, cls: dict, model: dict) -> tuple[str | None, float]:
    """(copy | observe | None, score). On no list without the walk-forward's minimum evidence (10+ bets or positions,
    z >= 1.5) and some profit, whole history or 30 days: the weights were fitted on such wallets only."""
    from .weights import score

    sc = round(score(cls, model), 1)
    if not kept(e, recent=False):
        return None, sc
    if sc >= COPY_MIN and gates(e, {}):
        return "copy", sc
    return ("observe" if sc >= OBSERVE_MIN else None), sc


def checks(e: dict, cls: dict, model: dict) -> dict:
    """The rule for one wallet: the two gates (pass/fail) and every measure with its class and points."""
    gate_rows = [
        {"id": "recent", "label": "Not losing in the last 30 days", "rule": "realized PnL over 30 days ≥ $0", "value": e["pnl_30"], "passed": e["pnl_30"] >= 0},
        {"id": "price95", "label": "Not a 95¢+ collector", "rule": f"under {MAX_SHARE_95:.0%} of its buy money at 95¢ or more",
         "value": e["share_95"], "passed": (e["share_95"] or 0) < MAX_SHARE_95},
    ]
    from .weights import CLASSES

    measures = []
    for m, (label, _, order) in CLASSES.items():
        w = model["weights"].get(m)
        if not w:
            continue
        pts = w["points"]
        measures.append({"id": m, "label": label, "class": cls[m], "points": pts.get(cls[m], 0.0), "max": max(pts.values()),
                         "classes": [{"class": c, "points": pts.get(c, 0.0)} for c in order if w["n"].get(c)]})
    return {"gates": gate_rows, "measures": measures}


CANDIDATES_SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    wallet TEXT PRIMARY KEY, status TEXT NOT NULL,   -- copy | observe
    score REAL NOT NULL,          -- the weighted copy score (weights.py)
    classes TEXT NOT NULL,        -- its class in every measure, JSON
    prof TEXT NOT NULL,           -- its copy profile now (profile.py), JSON
    held INTEGER, edge REAL, z REAL, money_z REAL, mean_ret REAL, pnl REAL, pnl_30 REAL, roi REAL, finished INTEGER,
    age_days REAL, active_30 INTEGER, last_buy_gap_days REAL, share_95 REAL, buy_money REAL,
    calc_at INTEGER,              -- when this wallet was judged (the time its measures are "as of")
    hist_at INTEGER,              -- the history version it was judged on (HistoryReader.version)
    combo_share REAL              -- share of its buy dollars in combo (parlay) markets, last COMBO_DAYS (G9)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
EV_COLS = ["held", "edge", "z", "money_z", "mean_ret", "pnl", "pnl_30", "roi", "finished", "age_days", "active_30", "last_buy_gap_days", "share_95", "buy_money"]
COMBO_DAYS = 30


def combo_share(rows: list[dict], now: int, days: int = COMBO_DAYS) -> float | None:
    """Share of the wallet's buy dollars that went into combo (parlay) markets in the last `days`, or over all its buys
    when it bought nothing in that time. future.news cannot copy combo markets (analysis of 0x1206…4528, 2 Dec 2026)."""
    from ..history.delta import is_combo

    buys = [r for r in rows if r["type"] == "TRADE" and r["side"] == "BUY" and r["condition_id"]]
    recent = [r for r in buys if r["ts"] >= now - days * DAY] or buys
    total = sum(r["usdc"] for r in recent)
    if total <= 0:
        return None
    return round(sum(r["usdc"] for r in recent if is_combo(r["condition_id"])) / total, 4)


def _now_one(args: tuple) -> tuple:
    w, now = args
    try:
        return w, judge_now(_R.rows(w) or [], now, _MK, _MODEL), None
    except Exception as ex:  # noqa: BLE001
        return w, None, f"{type(ex).__name__}: {ex}"[:300]


def judge_now(rows: list[dict], now: int, markets: dict, model: dict) -> tuple | None:
    """A wallet's list today from its whole history (oldest first): (status, evidence, score, classes, profile) on a
    list, ("none", why) off them, None without rows."""
    from ..history.timeline import positions
    from .weights import classes_of

    if not rows:
        return None
    pos, _ = positions(rows, markets)
    buys5 = buys_of(rows)
    e = Evidence(pos, markets, [b[:3] for b in buys5], rows[0]["ts"]).at(now + 1)
    prof = Profile(pos, markets, buys5, rows[0]["ts"]).at(now + 1)
    cls = classes_of(e, prof)
    s, sc = judge(e, cls, model)
    if s:
        return s, {**e, "combo_share": combo_share(rows, now)}, sc, cls, prof
    # not on a list: why, for the counts on the Copy wallets page
    if e["pnl"] <= 0 and e["pnl_30"] <= 0:
        why = "loss"
    elif max(e["held"], e["finished"]) < MIN_HELD:
        why = "few"
    elif not kept(e, recent=False):
        why = "weak"
    else:
        why = "low"
    return "none", why


def candidate_row(w: str, res: tuple, calc_at: int, hist_at: int | None) -> tuple:
    """The candidates.db row of a wallet on a list (res from judge_now)."""
    s, e, sc, cls, prof = res
    return (w, s, sc, json.dumps(cls), json.dumps(prof), *[e[c] for c in EV_COLS], calc_at, hist_at, e.get("combo_share"))


CAND_COLS = ["wallet", "status", "score", "classes", "prof", *EV_COLS, "calc_at", "hist_at", "combo_share"]
# by name: a candidates.db from before a column was added has it at the end (ALTER TABLE ... ADD COLUMN)
CAND_INSERT = f"INSERT OR REPLACE INTO candidates ({','.join(CAND_COLS)}) VALUES ({','.join('?' * len(CAND_COLS))})"


def active_wallets(data_dir, since: int) -> dict[str, int]:
    """wallet -> history version of every wallet with activity since `since`, in its snapshot or in the rows added since."""
    import sqlite3

    from ..history.delta import DELTA_FILE, stamps

    st = stamps(data_dir)
    h = sqlite3.connect(f"file:{data_dir / 'history_full.db'}?mode=ro", uri=True)
    act = {w for w, last in h.execute("SELECT wallet, last_ts FROM hist WHERE rows > 0 AND error IS NULL AND skipped IS NULL") if last and last >= since}
    h.close()
    p = data_dir / DELTA_FILE
    if p.exists():
        d = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=60)
        act |= {w for (w,) in d.execute("SELECT DISTINCT wallet FROM delta WHERE ts >= ?", (since,))}
        d.close()
    return {w: st[w] for w in act if w in st}


def candidates(data_dir, procs: int = 12) -> dict:
    """Judge every wallet on its evidence today -> data/candidates.db (copy and observe lists), whatever its age."""
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    now = int(time.time())
    versions = active_wallets(data_dir, now - SCAN_DAYS * DAY)
    todo = list(versions)
    tmp = data_dir / "candidates.db.tmp"
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    out.executescript(CANDIDATES_SCHEMA)
    out.execute("INSERT INTO meta VALUES ('built_at', ?)", (str(now),))
    from .weights import load_model

    model = load_model(data_dir)
    if model is None:
        raise SystemExit("no copy weights yet: run `python -m wallet_tracker weights` (after `walkforward`)")
    out.execute("INSERT INTO meta VALUES ('rule', ?)", (json.dumps({"copy_min": COPY_MIN, "observe_min": OBSERVE_MIN, "max_share_95": MAX_SHARE_95,
                                                                   "fitted_at": model["fitted_at"], "check": model.get("check")}),))
    paths = [data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"]
    t0 = time.time()
    print(f"candidates | {len(todo):,} wallets active in the last {SCAN_DAYS} days", flush=True)
    n = {"copy": 0, "observe": 0, "errors": 0}
    excluded = {"scanned": len(todo), "loss": 0, "few": 0, "weak": 0, "low": 0, "empty": 0}
    with Pool(procs, initializer=_init, initargs=(paths, data_dir / "history_full.db", model)) as pool:
        for w, res, err in pool.imap_unordered(_now_one, [(w, now) for w in todo], chunksize=16):
            if err:
                n["errors"] += 1
                print(f"candidates | {w}: {err}", flush=True)
            elif res is None:
                excluded["empty"] += 1
            elif res[0] == "none":
                excluded[res[1]] += 1
            else:
                n[res[0]] += 1
                out.execute(CAND_INSERT, candidate_row(w, res, now, versions.get(w)))
    out.execute("INSERT INTO meta VALUES ('excluded', ?)", (json.dumps(excluded),))
    out.commit()
    out.close()
    tmp.replace(data_dir / "candidates.db")
    print(f"candidates | done: {n}, {(time.time() - t0) / 60:.1f} min", flush=True)
    return n
