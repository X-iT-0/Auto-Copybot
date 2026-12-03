"""COPY-M0112 v2, stage 1: each wallet's timeline, read from its whole stored history (history_full.db).

From the activity rows it builds positions (one market outcome), settles each one, and lays everything out by day:
trades, money put in, realized PnL (booked on the day a position was settled), wins and losses. From the daily series:

- indicators for 1, 7, 14, 30, 40, 60, 90 days and all time: PnL, volume, trades, active days, win rate by count and
  by dollars, average bet, average entry price;
- trends over 7, 30 and 60 days: is trading, money put in, PnL and win rate rising, flat or falling;
- waiting times: account created -> first activity -> first trade;
- activity pattern: active days in the last 30, absences per week, longest pause;
- the current phase: the longest recent run of weeks that is steadily profitable (see `current_phase`).

How a position is settled, in order: the market's known resolution (markets tables), else its REDEEM rows, else a full
exit by sells and merges. Anything else is still open: it counts as money at risk, not as profit or loss. Each wallet
reports `settled_share`, the share of its money in positions that could be settled.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict

DAY = 86400
WINDOWS = (1, 7, 14, 30, 40, 60, 90)
TRENDS = (7, 30, 60)
EPS = 1e-6


# ---------------------------------------------------------------- positions


def positions(rows: list[dict], markets: dict) -> tuple[list[dict], dict]:
    """Positions from activity rows (oldest first). `markets` maps condition_id -> (closed_ts, payout per outcome list).
    Returns the positions and the wallet's other income by day (rewards, yield, rebates; never referral rewards)."""
    pos: dict[tuple, dict] = {}
    redeem: dict[str, list] = defaultdict(list)
    other: dict[int, float] = defaultdict(float)

    def get(cid, o, ts):
        k = (cid, o)
        if k not in pos:
            pos[k] = {"cid": cid, "outcome": o, "open_ts": ts, "cost": 0.0, "shares": 0.0, "proceeds": 0.0, "out_shares": 0.0, "last_exit": None, "buys": 0}
        return pos[k]

    for r in rows:
        t, cid, ts = r["type"], r["condition_id"], r["ts"]
        if t == "TRADE" and cid:
            p = get(cid, r["outcome_index"], ts)
            if r["side"] == "BUY":
                p["cost"] += r["usdc"]
                p["shares"] += r["size"]
                p["buys"] += 1
            else:
                p["proceeds"] += r["usdc"]
                p["out_shares"] += r["size"]
                p["last_exit"] = ts
        elif t == "SPLIT" and cid:  # $1 buys one share of each outcome
            for o in (0, 1):
                p = get(cid, o, ts)
                p["cost"] += r["usdc"] / 2
                p["shares"] += r["size"]
        elif t == "MERGE" and cid:  # one share of each outcome returns $1
            for o in (0, 1):
                if (cid, o) in pos:
                    p = pos[(cid, o)]
                    p["proceeds"] += r["usdc"] / 2
                    p["out_shares"] += r["size"]
                    p["last_exit"] = ts
        elif t == "REDEEM" and cid:
            redeem[cid].append(r)
        elif t in ("REWARD", "YIELD", "MAKER_REBATE", "TAKER_REBATE"):
            # REFERRAL_REWARD is left out of every figure on purpose (user's rule, 2 Dec 2026): it is money from bringing
            # in other users, not from trading, and a copier can't earn it.
            other[ts // DAY] += r["usdc"]

    held: dict[str, set] = defaultdict(set)
    for cid, o in pos:
        held[cid].add(o)
    out = []
    for (cid, o), p in pos.items():
        if p["cost"] <= EPS:
            continue
        left = max(p["shares"] - p["out_shares"], 0.0)
        mk = markets.get(cid)
        value, close_ts, how = None, None, None
        if mk and mk[1] is not None and isinstance(o, int) and 0 <= o < len(mk[1]):
            value, close_ts, how = p["proceeds"] + left * float(mk[1][o]), mk[0] or p["last_exit"] or p["open_ts"], "market"
        elif redeem.get(cid):
            # the market resolved. A redeem row names its outcome; one without (rare) belongs to this position when the
            # wallet held only one outcome of the market. No redeem for this outcome: it paid nothing (losers often never redeem).
            mine = [x for x in redeem[cid] if x["outcome_index"] == o or (x["outcome_index"] not in (0, 1) and len(held[cid]) == 1)]
            value = p["proceeds"] + sum(x["usdc"] for x in mine)
            close_ts, how = max(x["ts"] for x in redeem[cid]), "redeem"
        elif left <= max(EPS, 0.001 * p["shares"]):
            value, close_ts, how = p["proceeds"], p["last_exit"], "exit"
        out.append({**p, "left": left, "value": value, "close_ts": close_ts, "settled": how,
                    "pnl": None if value is None else value - p["cost"], "price": p["cost"] / p["shares"] if p["shares"] > EPS else None})
    out.sort(key=lambda p: p["open_ts"])
    return out, dict(other)


# ---------------------------------------------------------------- daily series


def daily(rows: list[dict], pos: list[dict], other: dict, now: int) -> dict:
    """Per-day arrays from the first activity day to today."""
    d0 = min([r["ts"] for r in rows] or [now]) // DAY
    n = now // DAY - d0 + 1
    s = {k: [0.0] * n for k in ("trades", "buy_usd", "pnl", "wins", "losses", "win_cost", "settled_cost", "opened", "other")}
    for r in rows:
        if r["type"] == "TRADE":
            i = r["ts"] // DAY - d0
            if 0 <= i < n:
                s["trades"][i] += 1
                if r["side"] == "BUY":
                    s["buy_usd"][i] += r["usdc"]
    for p in pos:
        i = p["open_ts"] // DAY - d0
        if 0 <= i < n:
            s["opened"][i] += 1
        if p["pnl"] is None or p["close_ts"] is None:
            continue
        j = min(max(p["close_ts"] // DAY - d0, 0), n - 1)
        s["pnl"][j] += p["pnl"]
        s["settled_cost"][j] += p["cost"]
        if p["pnl"] > 0:
            s["wins"][j] += 1
            s["win_cost"][j] += p["cost"]
        else:
            s["losses"][j] += 1
    for day, v in other.items():
        i = day - d0
        if 0 <= i < n:
            s["other"][i] += v
    s["day0"] = d0
    return s


def _slope(y: list[float]) -> float:
    """Least-squares slope per day."""
    n = len(y)
    if n < 2:
        return 0.0
    mx, my = (n - 1) / 2, sum(y) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (v - my) for i, v in enumerate(y)) / sxx if sxx else 0.0


def _trend(y: list[float]) -> tuple[float, str]:
    """Slope, and a label: the fitted change over the window compared with the window's average level."""
    sl = _slope(y)
    level = sum(abs(v) for v in y) / len(y) if y else 0.0
    change = sl * (len(y) - 1)
    if level <= EPS:
        return sl, "flat"
    rel = change / level
    return sl, "rising" if rel > 0.25 else "falling" if rel < -0.25 else "flat"


def window_stats(s: dict, pos: list[dict], now: int, days: int | None) -> dict:
    n = len(s["trades"])
    a = 0 if days is None else max(0, n - days)
    sl = slice(a, n)
    since = (s["day0"] + a) * DAY
    opened = [p for p in pos if p["open_ts"] >= since]
    cost = sum(p["cost"] for p in opened)
    shares = sum(p["shares"] for p in opened)
    wins, losses = sum(s["wins"][sl]), sum(s["losses"][sl])
    sc = sum(s["settled_cost"][sl])
    return {
        "pnl": round(sum(s["pnl"][sl]), 2),
        "other_income": round(sum(s["other"][sl]), 2),
        "volume": round(sum(s["buy_usd"][sl]), 2),
        "trades": int(sum(s["trades"][sl])),
        "active_days": sum(1 for v in s["trades"][sl] if v > 0),
        "positions_opened": len(opened),
        "positions_settled": int(wins + losses),
        "win_rate": round(wins / (wins + losses), 4) if wins + losses else None,
        "win_rate_usd": round(sum(s["win_cost"][sl]) / sc, 4) if sc > EPS else None,
        "avg_bet": round(cost / len(opened), 2) if opened else None,
        "avg_price": round(cost / shares, 4) if shares > EPS else None,
        "return": round(sum(s["pnl"][sl]) / sc, 4) if sc > EPS else None,
    }


def current_phase(weekly_pnl: list[float], min_profitable: float = 0.75, max_dd: float = 0.3) -> dict:
    """The longest run of recent complete weeks (ending at the last one) that is steadily profitable:
    PnL over the run > 0, at least `min_profitable` of its weeks profitable (weeks without trades count as not
    profitable), its first week profitable, and its worst drawdown at most `max_dd` of its peak cumulative PnL.
    Returns its start (weeks back),
    length and the PnL before it (negative = the wallet lost money first, then found its way)."""
    n = len(weekly_pnl)
    best = None
    for s in range(n - 1, -1, -1):
        run = weekly_pnl[s:]
        if len(run) < 2:
            continue
        tot = sum(run)
        prof = sum(1 for v in run if v > 0) / len(run)
        cum, peak, dd = 0.0, 0.0, 0.0
        for v in run:
            cum += v
            peak = max(peak, cum)
            dd = max(dd, peak - cum)
        if run[0] > 0 and tot > 0 and prof >= min_profitable and (peak <= 0 or dd <= max_dd * peak):
            best = s
    if best is None:
        return {"weeks": 0, "start_weeks_ago": None, "pnl": 0.0, "pre_pnl": round(sum(weekly_pnl), 2), "profitable_weeks": None}
    run = weekly_pnl[best:]
    return {"weeks": len(run), "start_weeks_ago": n - best, "pnl": round(sum(run), 2), "pre_pnl": round(sum(weekly_pnl[:best]), 2),
            "profitable_weeks": round(sum(1 for v in run if v > 0) / len(run), 3)}


def build(wallet: str, rows: list[dict], markets: dict, now: int | None = None, created_ts: int | None = None) -> dict:
    """Everything stage 1 knows about one wallet."""
    now = now or int(time.time())
    pos, other = positions(rows, markets)
    s = daily(rows, pos, other, now)
    n = len(s["trades"])
    trades = [r for r in rows if r["type"] == "TRADE"]
    first_act = rows[0]["ts"] if rows else None
    first_trade = trades[0]["ts"] if trades else None
    total_cost = sum(p["cost"] for p in pos)
    settled = sum(p["cost"] for p in pos if p["pnl"] is not None)
    # complete weeks, oldest first (the current, unfinished week is left out of the phase)
    d0 = s["day0"]
    week_of = lambda i: (d0 + i) // 7  # noqa: E731
    cur_week = (now // DAY) // 7
    weeks: dict[int, dict] = {}
    for i in range(n):
        wk = weeks.setdefault(week_of(i), {"pnl": 0.0, "trades": 0, "volume": 0.0, "wins": 0, "losses": 0, "active_days": 0})
        wk["pnl"] += s["pnl"][i]
        wk["trades"] += int(s["trades"][i])
        wk["volume"] += s["buy_usd"][i]
        wk["wins"] += int(s["wins"][i])
        wk["losses"] += int(s["losses"][i])
        wk["active_days"] += int(s["trades"][i] > 0)
    first_trade_week = (first_trade // DAY) // 7 if first_trade else cur_week
    wk_keys = [k for k in sorted(weeks) if first_trade_week <= k < cur_week]
    weekly = [{"week_start": time.strftime("%Y-%m-%d", time.gmtime(k * 7 * DAY)), **{a: round(b, 2) if isinstance(b, float) else b for a, b in weeks[k].items()}}
              for k in wk_keys]
    phase = current_phase([w["pnl"] for w in weekly])
    if phase["weeks"]:
        start_day = (wk_keys[len(wk_keys) - phase["start_weeks_ago"]] * 7) - d0
        ph = window_stats(s, pos, now, n - start_day)
        phase.update({k: ph[k] for k in ("win_rate", "win_rate_usd", "trades", "active_days", "positions_settled", "avg_bet", "avg_price", "return")})
        phase["pnl_per_day"] = round(phase["pnl"] / (phase["weeks"] * 7), 2)
        phase["start"] = weekly[len(weekly) - phase["start_weeks_ago"]]["week_start"]
    # activity pattern
    last30 = s["trades"][-30:]
    last4w = [w["active_days"] for w in weekly[-4:]]
    gap = longest = 0
    for v in s["trades"][-90:]:
        gap = 0 if v > 0 else gap + 1
        longest = max(longest, gap)
    trends = {}
    for t in TRENDS:
        for key, arr in (("trades", s["trades"]), ("volume", s["buy_usd"]), ("pnl", s["pnl"])):
            sl, label = _trend(arr[-t:])
            trends[f"{key}_{t}d"] = {"slope_per_day": round(sl, 4), "trend": label}
    wr = [(w["wins"] / (w["wins"] + w["losses"])) if w["wins"] + w["losses"] else None for w in weekly[-9:]]
    wr = [v for v in wr if v is not None]
    if len(wr) >= 4:
        h = len(wr) // 2
        diff = sum(wr[h:]) / len(wr[h:]) - sum(wr[:h]) / h
        trends["win_rate_60d"] = {"change": round(diff, 4), "trend": "rising" if diff > 0.05 else "falling" if diff < -0.05 else "flat"}
    return {
        "wallet": wallet,
        "built_at": now,
        "first_activity": first_act,
        "first_trade": first_trade,
        "created": created_ts,
        "wait_created_to_first_trade_days": round((first_trade - created_ts) / DAY, 1) if first_trade and created_ts else None,
        "trading_age_days": round((now - first_trade) / DAY, 1) if first_trade else None,
        "positions": len(pos),
        "open_positions": sum(1 for p in pos if p["pnl"] is None),
        "settled_share": round(settled / total_cost, 4) if total_cost > EPS else None,
        "settled_by": {k: sum(1 for p in pos if p["settled"] == k) for k in ("market", "redeem", "exit")},
        "windows": {**{f"{d}d": window_stats(s, pos, now, d) for d in WINDOWS}, "all": window_stats(s, pos, now, None)},
        "trends": trends,
        "activity": {"active_days_30": sum(1 for v in last30 if v > 0), "absences_per_week_4w": round(sum(7 - a for a in last4w) / len(last4w), 2) if last4w else None,
                     "longest_pause_90d": longest, "days_since_last_trade": round((now - trades[-1]["ts"]) / DAY, 1) if trades else None},
        "phase": phase,
        "weekly": weekly,
    }


# ---------------------------------------------------------------- store and batch


SCHEMA = """
CREATE TABLE IF NOT EXISTS timeline (
    wallet     TEXT PRIMARY KEY,
    built_at   INTEGER NOT NULL,
    hist_at    INTEGER NOT NULL,   -- fetched_at of the history it was built from (rebuilt when that changes)
    phase_weeks INTEGER, phase_pnl REAL, pnl_30 REAL, pnl_all REAL, active_30 INTEGER, settled_share REAL,
    report     TEXT NOT NULL       -- JSON from build()
);
"""


def load_markets(paths: list) -> dict:
    """condition_id -> (closed_ts, [payout per outcome]) from the resolved-markets tables we already keep."""
    import sqlite3

    out: dict = {}
    for p in paths:
        try:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            for cid, closed, prices in c.execute("SELECT condition_id, closed_ts, prices FROM markets"):
                if cid not in out:
                    try:
                        out[cid] = (closed, [float(x) for x in json.loads(prices)])
                    except (ValueError, TypeError):
                        pass
            c.close()
        except sqlite3.Error:
            continue
    return out


_MK: dict = {}
_R = None  # HistoryReader: snapshot plus the rows the sync process added


def _init(market_paths: list, hist_path=None) -> None:
    global _MK, _R
    from .delta import HistoryReader

    _MK = load_markets(market_paths)
    _R = HistoryReader(hist_path) if hist_path else None


def _one(args: tuple) -> tuple:
    wallet, hist_at, created = args
    try:
        return wallet, hist_at, build(wallet, _R.rows(wallet) or [], _MK, created_ts=created), None
    except Exception as e:  # noqa: BLE001  (one wallet must not stop the batch)
        return wallet, hist_at, None, f"{type(e).__name__}: {e}"[:300]


def timeline_row(wallet: str, hist_at: int, rep: dict) -> tuple:
    """The timeline.db row of one wallet's report (build())."""
    ph, wn = rep["phase"], rep["windows"]
    return (wallet, rep["built_at"], hist_at, ph["weeks"], ph["pnl"], wn["30d"]["pnl"], wn["all"]["pnl"], rep["activity"]["active_days_30"],
            rep["settled_share"], json.dumps(rep, separators=(",", ":")))


def created_times(data_dir) -> dict:
    """wallet -> its Polymarket account creation time, where the tracker knows it."""
    import sqlite3

    try:
        tr = sqlite3.connect(f"file:{data_dir / 'tracker.db'}?mode=ro", uri=True)
        try:
            return {w: c for w, c in tr.execute("SELECT wallet, created_ts FROM wallets WHERE created_ts IS NOT NULL")}
        finally:
            tr.close()
    except sqlite3.Error:
        return {}


def run(data_dir, procs: int = 6, limit: int | None = None, report: float = 60.0, full: bool = False) -> dict:
    """Build the timeline of every loaded wallet whose history is new or changed since its last build."""
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    out = sqlite3.connect(data_dir / "timeline.db", timeout=60)
    out.execute("PRAGMA journal_mode=WAL")
    out.executescript(SCHEMA)
    # full=True: every wallet again (e.g. after new market resolutions); else only new or changed histories
    from .delta import stamps

    built = {} if full else dict(out.execute("SELECT wallet, hist_at FROM timeline"))
    todo = [(w, at) for w, at in stamps(data_dir).items() if built.get(w) != at]  # versions: snapshot or the sync's new rows
    if limit:
        todo = todo[:limit]
    created = created_times(data_dir)
    jobs = [(w, at, created.get(w)) for w, at in todo]

    stats = {"built": 0, "errors": 0, "todo": len(todo)}
    t0 = last = time.time()
    print(f"timeline | {len(todo):,} wallets to build, {procs} processes", flush=True)
    with Pool(procs, initializer=_init, initargs=([data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"], data_dir / "history_full.db")) as pool:
        for w, at, rep, err in pool.imap_unordered(_one, jobs, chunksize=4):
            if err:
                stats["errors"] += 1
                print(f"timeline | {w}: {err}", flush=True)
                continue
            with out:
                out.execute("INSERT OR REPLACE INTO timeline VALUES (?,?,?,?,?,?,?,?,?,?)", timeline_row(w, at, rep))
            stats["built"] += 1
            if time.time() - last >= report:
                last = time.time()
                print(f"timeline | {stats['built']:,} of {len(todo):,} built, {stats['errors']} errors, {stats['built'] / (time.time() - t0) * 60:,.0f}/min", flush=True)
    print(f"timeline | done: {stats}", flush=True)
    return stats
