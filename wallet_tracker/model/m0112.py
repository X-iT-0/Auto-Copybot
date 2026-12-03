"""COPY-M0112: is copying this wallet safe, at what ratio, and how safe? (design: docs/WALLET-TRACKER-DOCS.md, Part 1)

Three layers, all computed from a wallet's fills and the resolution of its markets:
1. Hard exclusions X1-X6: one failure removes the wallet whatever its other numbers.
2. Per-wallet ratio 1:n: as close to 1:1 as the bankroll allows (all of the wallet's open positions must fit),
   and no further than its 10th-percentile bet / minimum order (90% of copies still clear the minimum).
3. Safety factor 0-100: the calibrated probability that copying the wallet for the next 14 days is "safe"
   (copy PnL >= 0, copy drawdown <= 10% of bankroll, no losing streak of 5). Indicator weights are learned
   from weekly snapshots of every tracked wallet's past: features from fills before date T, the label from
   replaying the copy between T and T+14 (positions finished by T+21). Two weightings are fitted, the
   Spearman correlation of each indicator with the label (the user's method) and a ridge logistic regression
   (corrects for indicators that move together); the one that predicts better on unseen weeks is used.

No look-ahead: features at T see only fills before T and treat markets resolved after T as open.
"""

from __future__ import annotations

import math
import statistics
import time

from ..copycheck.replay import (
    DAY,
    LONG,
    SHORT,
    WINDOW,
    Fill,
    Market,
    Position,
    build_positions,
    drawdown,
    evaluate,
    hedge_units,
    hedged,
    loss_streaks,
    pctl,
    peak_exposure,
)

MODEL = "COPY-M0112"
METHOD = "corr"  # bot C's safe-fortnight weights: per-style correlation weights (ridge and one global set are trained for comparison)
RULES_VERSION = 4  # bump when an exclusion changes: stored wallets are re-judged (4: X and Y information only, 28 Nov 2026)
FEATURE_VERSION = 4  # bump when a feature or the label changes: snapshots are then rebuilt (4: trajectory indicators, 28 Nov 2026)
# Slippage the model assumes for a copy, per share, on every buy and sell (27 Nov 2026). Research (docs/WALLET-TRACKER-DOCS.md, Part 2,
# section 2): the copy's return moves ~1.7 pts per cent of slippage, so this one number decides more than any indicator. The
# paper bots measure the real figure against the live book; until 1-2 weeks of their fills say otherwise, 1c: above the
# ~0.1c measured so far (small sample, no queue competition), well under the 3c that made every price style lose on paper.
MODEL_SLIPPAGE = 0.01
HORIZON = 14 * DAY  # label: positions entered in [T, T+14 d)...
SETTLE = 21 * DAY  # ...and finished by T+21 d
GRID = 7 * DAY  # snapshot dates: every Thursday 00:00 UTC (the epoch was a Thursday)
MIN_HISTORY = 60 * DAY  # a snapshot needs this much history before T
MIN_SAMPLE = 10  # finished positions entered in the 30 days before T, else too little data to judge
SAFE_THRESHOLD = 30  # safety factor needed to copy (26 Nov 2026: 70 under the old label; with a real-return label ~12% of fortnights are safe, and 30+ were safe about twice as often as average)
SAFE_MDD = 0.10  # label: copy drawdown over the horizon at most this share of bankroll
SAFE_STREAK = 5  # label: a losing streak this long is unsafe
SAFE_RETURN = 0.02  # label: copy profit at least 2% of the money the copies put in, after slippage (26 Nov 2026)

# Trading styles, by the wallet's dollar-weighted average entry over 90 days. Weights are learned per style: what makes a
# 45c trader safe (a win rate that holds) differs from what makes a 75c trader safe (rare, small losses). A style's own
# correlations are shrunk toward the all-wallet ones in proportion to how few snapshots it has (SHRINK = equal pull).
STYLES = [("low", 0.0, 0.45, "buys mostly under 45¢"), ("mid", 0.45, 0.70, "buys mostly at 45–70¢"), ("high", 0.70, 1.01, "buys mostly at 70¢ or more")]
SHRINK = 500

# Hard rules, by price style (accepted 27 Nov 2026 from the research, section 5b): id -> (label, feature, limit per style).
# None = no limit for that style (the data showed the rule does not raise that style's copy return). A wallet with no
# style yet (no buys) gets the strictest limit of each rule.
HI_PRICE = 0.95
SOLD_UNDER = 0.95  # a sell under 95c before the market resolved counts as closing early
RULES = {
    "X": ("Hedge rate: markets/events with both sides or several outcomes bought, 90d", "hedge_rate", {"low": None, "mid": 0.05, "high": None}),
    "Y": ("Positions sold under 95¢ before resolution, 90d", "sold_under95", {"low": 0.05, "mid": None, "high": None}),
    "B": ("Buys at 95¢ or more, share of buys (count), 90d", "b95_count", {"low": None, "mid": None, "high": 0.05}),
    "D": ("Buys at 95¢ or more, share of buy dollars, 90d", "d95_dollars", {"low": 0.05, "mid": 0.05, "high": 0.05}),
    "R": ("Share of PnL from maker/taker rebates (market making)", "rebates", {"low": 0.05, "mid": 0.05, "high": 0.05}),
}
# Former exclusions kept as information only (27 Nov 2026): they predict a bumpier ride, not a lower return. The bots
# with a smoothness preference (b, c) use them in their own selection instead.
X4_RECORD, X4_FOUR, X4_THREE_PER100 = 6, 2, 3.0
X5_MDD, X5_RECOVERY = 0.20, 1.5
X6_DAYS = 15


# Shown, never exclude (28 Nov 2026): judged on a wallet's whole history, the model's best picks that failed X (hedging)
# or Y (sold under 95c) were still copied at a profit 90-95% of the time (docs/WALLET-TRACKER-DOCS.md, Part 2). D, B and R stay hard.
INFO_RULES = {"X", "Y"}


def rule_limit(rule: str, style: str | None) -> float | None:
    lim = RULES[rule][2]
    if style in lim:
        return lim[style]
    vals = [v for v in lim.values() if v is not None]
    return min(vals) if vals else None


# The hard rules decide who is in or out; they are not also weights. Trained on every wallet, the model would otherwise
# learn that excluded behaviour looks good (found 26 Nov 2026: buying at 95c+ gives small, frequent wins).
NOT_INPUTS = {"x1", "x2", "x3", "x4", "x5", "x6", "x4_n4", "x4_per100",
              "hedge_rate", "sold_under95", "b95_count", "d95_dollars", "rebates", "hedging",
              # raw price is not quality in itself (it sets the payoff shape); it picks the style instead
              "avg_entry", "max_entry", "above_70", "lottery", "style_entry"}


def style_of(features: dict) -> str | None:
    e = features.get("style_entry")
    if e is None:
        return None
    return next(k for k, lo, hi, _ in STYLES if lo <= e < hi)


def snapshot_dates(start_ts: int, now: int) -> list[int]:
    """Grid dates with enough history before them."""
    first = math.ceil((start_ts + MIN_HISTORY) / GRID) * GRID
    return list(range(first, now + 1, GRID))


def as_of(markets: dict[str, Market], t: int) -> dict[str, Market]:
    """Markets as they stood at time t: one resolved later (or at an unknown time) is still open."""
    out = {}
    for cid, m in markets.items():
        if m.closed and (m.closed_ts is None or m.closed_ts > t):
            m = Market(cid, False, None, [], m.neg_risk_id)
        out[cid] = m
    return out


def ratio_range(fills90: list[Fill], markets: dict[str, Market], s: dict, now: int) -> dict:
    """Copy ratio 1:n allowed by the bankroll and the minimum order."""
    own = build_positions(fills90, markets, {**s, "ratio": 1.0, "min_order": 0.0, "slippage": 0.0})
    exposure = peak_exposure(own, now)  # the wallet's own peak open money, 90 days
    costs30 = [p.cost for p in own if p.entry_ts >= now - WINDOW and p.cost > 0]
    p10 = pctl(costs30, 0.10)
    n_min = max(1.0, float(math.ceil(exposure / s["bankroll"]))) if exposure > 0 else 1.0
    n_max = p10 / s["min_order"] if p10 else None
    return {"n": n_min, "n_min": n_min, "n_max": n_max, "exposure": exposure, "p10": p10, "copyable": n_max is not None and n_min <= n_max}


def _x(id, label, value, shown, rule, passed):
    return {"id": id, "label": label, "value": value, "shown": shown if value is not None else "—", "rule": rule, "passed": passed}


def _fit_line(ys: list[float]) -> tuple[float, float]:
    """Least-squares slope per step and R^2 of ys against 0..n-1."""
    n = len(ys)
    if n < 3:
        return 0.0, 0.0
    mx, my = (n - 1) / 2, statistics.fmean(ys)
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (y - my) for i, y in enumerate(ys))
    syy = sum((y - my) ** 2 for y in ys)
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return slope, r2


def daily_curve(ps: list[Position], start: int, days: int) -> list[float]:
    """Cumulative copy PnL at the end of each day from `start`, by the day each position finished."""
    per = [0.0] * days
    for p in ps:
        if p.copy_pnl is not None and p.finished_ts is not None and start <= p.finished_ts < start + days * DAY:
            per[int((p.finished_ts - start) // DAY)] += p.copy_pnl
    out, cum = [], 0.0
    for v in per:
        cum += v
        out.append(cum)
    return out


def _z(recent: list[float], base: list[float]) -> float | None:
    if len(recent) < 3 or len(base) < 10:
        return None
    sd = statistics.pstdev(base)
    return (statistics.fmean(recent) - statistics.fmean(base)) / sd if sd > 0 else 0.0


def _slope_r2(ys: list[float]) -> tuple[float | None, float | None]:
    if len(ys) < 3:
        return None, None
    slope, r2 = _fit_line(ys)
    return slope, (r2 if any(ys) else None)


def trajectory(fills_t: list[Fill], ps: list[Position], t: int, start_ts: int | None, created: int | None) -> dict:
    """How the wallet's own results and activity moved over time, before t (research 28 Nov 2026, docs/WALLET-TRACKER-DOCS.md, Part 2):
    realized PnL over 7-60 days, the weekly PnL curve (run of profitable weeks, losses before it), daily consistency,
    activity and its trend, win rate and its trend, wallet age and the lag from creation to the first trade."""
    e: dict[str, float | None] = {}
    if not fills_t:
        return e
    fin = [p for p in ps if p.pnl is not None and p.finished_ts is not None and p.finished_ts < t]
    first = fills_t[0].ts
    censored = start_ts is not None and first < start_ts + 2 * DAY  # our history may begin before its first trade
    e["trading_age"] = (t - first) / DAY
    e["age_censored"] = float(censored)
    e["account_age"] = (t - created) / DAY if created else None
    e["lag_to_first_trade"] = max(0.0, (first - created) / DAY) if created and not censored else None
    for w in (7, 14, 30, 40, 60):
        lo = t - w * DAY
        fw = [p for p in fin if p.finished_ts >= lo]
        cost = sum(p.cost for p in fw)
        e[f"pnl_{w}"] = sum(p.pnl for p in fw)
        e[f"ret_{w}"] = e[f"pnl_{w}"] / cost if cost > 0 else None
        e[f"npos_{w}"] = float(len(fw))
        e[f"win_{w}"] = sum(p.pnl > 0 for p in fw) / len(fw) if fw else None
        ff = [f for f in fills_t if f.ts >= lo]
        e[f"trades_{w}"] = float(len(ff))
        e[f"vol_{w}"] = sum(f.usdc for f in ff)
        e[f"active_{w}"] = float(len({f.ts // DAY for f in ff}))
    wk = [sum(p.pnl for p in fin if t - (i + 1) * 7 * DAY <= p.finished_ts < t - i * 7 * DAY) for i in range(12)]
    e["pos_weeks_4"] = float(sum(x > 0 for x in wk[:4]))
    e["pos_weeks_8"] = float(sum(x > 0 for x in wk[:8]))
    streak = 0
    for x in wk:
        if x <= 0:
            break
        streak += 1
    e["pos_week_streak"] = float(streak)
    e["pnl_before_streak"] = sum(p.pnl for p in fin if p.finished_ts < t - streak * 7 * DAY)
    e["pnl_in_streak"] = sum(wk[:streak])
    e["learned"] = float(streak >= 3 and e["pnl_before_streak"] < 0)  # lost first, then profitable weeks
    e["neg_weeks_8"] = float(sum(x < 0 for x in wk[:8]))
    e["worst_week_8"], e["best_week_8"] = min(wk[:8]), max(wk[:8])
    e["weekly_pnl_slope"], e["weekly_pnl_r2"] = _slope_r2(list(reversed(wk[:8])))
    days: dict[int, float] = {}
    for p in fin:
        if p.finished_ts >= t - 30 * DAY:
            days[p.finished_ts // DAY] = days.get(p.finished_ts // DAY, 0.0) + p.pnl
    e["pos_day_share_30"] = sum(v > 0 for v in days.values()) / len(days) if days else None
    act = sorted({f.ts // DAY for f in fills_t if f.ts >= t - 30 * DAY})
    gaps = [b - a - 1 for a, b in zip(act, act[1:])] + ([t // DAY - act[-1] - 1] if act else [])
    e["max_gap_30"] = float(max(gaps)) if gaps else 30.0
    cum, run = [], 0.0
    for i in range(30, 0, -1):
        run += days.get(t // DAY - i, 0.0)
        cum.append(run)
    b, r2 = _slope_r2(cum)
    cost30 = sum(p.cost for p in fin if p.finished_ts >= t - 30 * DAY)
    e["cum_slope_30"] = b * 30 / cost30 if b is not None and cost30 > 0 else None
    e["cum_r2_30"] = r2

    def span(lo, hi):
        fw = [p for p in fin if lo <= p.finished_ts < hi]
        return sum(p.pnl for p in fw), sum(p.cost for p in fw), len(fw), sum(p.pnl > 0 for p in fw)

    a, bb = span(t - 14 * DAY, t), span(t - 28 * DAY, t - 14 * DAY)
    e["pnl_trend_14"] = a[0] - bb[0]
    e["ret_trend_14"] = a[0] / a[1] - bb[0] / bb[1] if a[1] > 0 and bb[1] > 0 else None
    e["win_trend_14"] = a[3] / a[2] - bb[3] / bb[2] if a[2] and bb[2] else None
    f14 = [f for f in fills_t if f.ts >= t - 14 * DAY]
    f28 = [f for f in fills_t if t - 28 * DAY <= f.ts < t - 14 * DAY]
    e["active_trend_14"] = float(len({f.ts // DAY for f in f14}) - len({f.ts // DAY for f in f28}))
    e["trades_trend_14"] = math.log((len(f14) + 1) / (len(f28) + 1))
    e["pnl_30_vs_prev30"] = e["pnl_30"] - sum(p.pnl for p in fin if t - 60 * DAY <= p.finished_ts < t - 30 * DAY)
    e["pnl_all"] = sum(p.pnl for p in fin)
    e["avg_bet_30"] = e["vol_30"] / max(1, sum(1 for f in fills_t if f.ts >= t - 30 * DAY and f.side == "BUY"))
    return e


def assess(wallet: str, fills: list[Fill], pairs_ts: list[int], rebate_share: float, markets: dict[str, Market], s: dict, t: int,
           start_ts: int | None = None, created: int | None = None) -> dict:
    """Everything the model knows about a wallet at time t, from fills before t only.

    `markets` must already be as of t (see as_of) when t is in the past. Returns features (the model's inputs),
    exclusions X1-X6, the ratio range and a summary for display. `start_ts` (where the stored history begins) and
    `created` (the account's creation time) let the trajectory tell a new wallet from a history we only partly hold.
    """
    bank, min_order = s["bankroll"], s["min_order"]
    fills_t = [f for f in fills if f.ts <= t]
    f90 = [f for f in fills_t if f.ts >= t - LONG]
    rr = ratio_range(f90, markets, s, t)
    n = rr["n"]
    sn = {**s, "ratio": n}
    ps90 = build_positions(f90, markets, sn)
    pairs = sum(1 for x in pairs_ts if t - LONG <= x <= t)
    stats = {"all_time_pnl": {"realized_pnl": 1.0 - rebate_share, "maker_rebate": rebate_share}}
    rep = evaluate(wallet, f90, pairs, stats, markets, sn, t, positions=ps90)
    checks = {c["id"]: c for c in rep["checks"]}
    sm = rep["summary"]

    t30, t10 = t - WINDOW, t - SHORT
    d90 = [p for p in ps90 if p.pnl is not None]
    p30 = [p for p in ps90 if p.entry_ts >= t30]
    d30 = [p for p in p30 if p.pnl is not None]
    d10 = [p for p in d30 if p.entry_ts >= t10]
    p10_ = [p for p in ps90 if p.entry_ts >= t10]
    buys90 = [f for f in f90 if f.side == "BUY"]
    buys30 = [f for f in buys90 if f.ts >= t30]
    buys10 = [f for f in buys90 if f.ts >= t10]

    # ---- indicators behind the hard rules
    usd90 = sum(f.usdc for f in buys90)
    style_entry = sum(f.price * f.usdc for f in buys90) / usd90 if usd90 else None
    style = style_of({"style_entry": style_entry})
    units = hedge_units(ps90, markets)
    hedge_rate = sum(hedged(v) for v in units.values()) / len(units) if units else None

    def sold_below(p: Position, px: float) -> bool:
        m = markets.get(p.cid)
        res = m.closed_ts if m and m.closed else None
        return any(f.side == "SELL" and f.price < px and (res is None or f.ts <= res) for f in p.fills)
    sold95 = sum(sold_below(p, SOLD_UNDER) for p in ps90) / len(ps90) if ps90 else None
    b95 = sum(f.price >= HI_PRICE for f in buys90) / len(buys90) if buys90 else None
    d95 = sum(f.usdc for f in buys90 if f.price >= HI_PRICE) / usd90 if usd90 else None
    rule_values = {"hedge_rate": hedge_rate, "sold_under95": sold95, "b95_count": b95, "d95_dollars": d95, "rebates": rebate_share}

    # ---- hard rules (per style) and former exclusions (information only)
    ex = []
    for rid, (lab, key, _) in RULES.items():
        v, lim = rule_values[key], rule_limit(rid, style)
        shown = f"{v * 100:.1f}%" if v is not None else ""
        if rid in INFO_RULES:
            was = f"≤ {lim * 100:g}% for the {style} style" if lim is not None and style else "per style"
            ex.append({**_x(rid, lab, v, shown, f"information (was: {was})", None), "hard": False})
        elif lim is None:
            ex.append({**_x(rid, lab, v, shown, f"no limit for the {style} style", None), "hard": True})
        else:
            ex.append({**_x(rid, lab, v, shown, f"≤ {lim * 100:g}%" + ("" if style else " (no style yet: strictest)"), None if v is None else v <= lim), "hard": True})

    rec_max = max((len(r) for r in loss_streaks(d90)), default=0)
    runs90 = loss_streaks(d90)
    n4 = sum(len(r) >= 4 for r in runs90)
    n3 = sum(len(r) >= 3 for r in runs90)
    per100 = n3 / len(d90) * 100 if d90 else 0.0
    ex.append({**_x("S", "Losing streaks, 90d: longest; streaks of 4+; streaks of 3+ per 100", rec_max if d90 else None,
                    f"{rec_max}; {n4}; {per100:.1f}/100", "information (was: longest ≤ 5)", None), "hard": False})
    mdd30 = checks["mdd"]["value"]
    pnl30 = sm["copy_pnl"]
    if d30:
        rec = pnl30 / mdd30 if mdd30 > 0 else (math.inf if pnl30 > 0 else 0.0)
        shown = f"${mdd30:,.0f} ({mdd30 / bank * 100:.1f}% of bankroll), PnL÷DD " + ("∞" if rec == math.inf else f"{rec:.2f}")
    else:
        shown = ""
    ex.append({**_x("M", f"Copy drawdown at 1:{n:g}, 30d", mdd30 if d30 else None, shown, f"information (bot b: ≤ {X5_MDD * 100:.0f}% of bankroll)", None), "hard": False})
    days_any = len({int((t - f.ts) // DAY) for f in fills_t if f.ts > t30})  # 30 whole days back from t
    ex.append({**_x("A", "Days traded of the last 30", days_any, f"{days_any} days", f"information (was: ≥ {X6_DAYS})", None), "hard": False})

    # ---- features (raw numbers; dollar amounts relative to bankroll so wallets of every size compare)
    feats: dict[str, float | None] = {}
    for cid, c in checks.items():
        v = c["value"]
        if v is None:
            feats[cid] = None
            continue
        v = float(v)
        if math.isinf(v):
            v = 100.0
        if cid in ("streak_usd", "mdd", "capital", "copy_pnl"):
            v /= bank
        elif cid == "smallest":
            v /= min_order
        feats[cid] = v
    feats.update(rule_values)
    feats["max_streak90"], feats["streaks4_90"], feats["streaks3_per100"] = float(rec_max) if d90 else None, float(n4), per100
    feats["active_days30"] = float(days_any)
    cost30 = sum(p.cost for p in d30)
    feats["own_return30"] = sum(p.pnl for p in d30) / cost30 if cost30 else None
    curve30 = daily_curve(ps90, t30, 30)
    slope30, r2 = _fit_line(curve30)
    slope10, _ = _fit_line(curve30[-10:])
    feats["slope30"] = slope30 / bank  # share of bankroll gained per day, copying
    feats["r2_30"] = r2 if any(curve30) else None
    feats["slope_change"] = (slope10 - slope30) / bank
    feats["trades_day"] = len(buys30) / 30
    feats["log_n"] = math.log10(n)
    feats["headroom"] = math.log10(rr["n_max"] / n) if rr["n_max"] else None
    lc90 = [math.log(p.cost) for p in ps90 if p.cost > 0]
    lc10 = [math.log(p.cost) for p in p10_ if p.cost > 0]
    feats["size_z"] = _z(lc10, lc90)
    feats["entry_z"] = _z([p.avg_entry for p in p10_ if p.bought], [p.avg_entry for p in ps90 if p.bought])
    wr90 = sum(p.won for p in d90) / len(d90) if d90 else None
    wr10 = sum(p.won for p in d10) / len(d10) if len(d10) >= 5 else None
    feats["wr_shift"] = wr10 - wr90 if wr10 is not None and wr90 is not None else None
    span = min(LONG, t - fills_t[0].ts) if fills_t else 0
    feats["pace_ratio"] = (len(buys10) / 10) / (len(buys90) / (span / DAY)) if buys90 and span >= 20 * DAY else None
    feats["style_entry"] = style_entry
    # ---- profit quality and size (research 27 Nov 2026, section 4a): the wallet's own results, not the copy's
    own90 = sum(p.pnl for p in d90)
    cost90 = sum(p.cost for p in d90)
    vol90 = sum(f.usdc for f in f90)
    feats["own_pnl90"] = own90 if d90 else None
    feats["own_ret90"] = own90 / cost90 if cost90 else None
    feats["volume90"] = vol90
    feats["pnl_per_volume"] = own90 / vol90 if vol90 and d90 else None
    feats["volume_per_pnl"] = vol90 / own90 if own90 > 0 else None
    all_ps = build_positions(fills_t, markets, sn) if len(fills_t) > len(f90) else ps90
    feats["total_pnl"] = sum(p.pnl for p in all_ps if p.pnl is not None)
    open_cost = sum(max(p.cost - p.proceeds, 0) for p in ps90 if p.pnl is None and p.entry_ts >= t30)
    feats["open_cost"] = open_cost
    feats["open_vs_daily_volume"] = open_cost / (vol90 / 90) if vol90 else None
    feats["avg_bet"] = usd90 / len(buys90) if buys90 else None
    feats["win_rate90"] = sum(p.won for p in d90) / len(d90) if d90 else None
    c_cost30 = sum(p.copy_cost for p in d30)
    feats["copy_return30"] = sum(p.copy_pnl or 0 for p in d30) / c_cost30 if c_cost30 else None
    if d90 and usd90:
        feats["edge90"] = sum(p.won for p in d90) / len(d90) - (feats["style_entry"] + s["slippage"])
    else:
        feats["edge90"] = None
    wins = [p.copy_pnl / p.copy_cost for p in d90 if p.copy_cost > 0 and (p.copy_pnl or 0) > 0]
    losses = [-p.copy_pnl / p.copy_cost for p in d90 if p.copy_cost > 0 and (p.copy_pnl or 0) < 0]
    # how many average wins one average loss wipes out: high for near-certain buying (tail risk), low for mid prices
    feats["loss_to_win"] = statistics.fmean(losses) / statistics.fmean(wins) if wins and losses else None
    worst = min((p.copy_pnl for p in d90 if p.copy_pnl is not None), default=0.0)
    profit90 = sum(p.copy_pnl or 0 for p in d90)
    feats["worst_vs_profit"] = -worst / profit90 if profit90 > 0 and worst < 0 else (0.0 if profit90 > 0 else None)
    feats.update(trajectory(fills_t, all_ps, t, start_ts, created))

    summary = {
        "positions30": len(d30), "open30": len(p30) - len(d30), "copy_pnl30": pnl30, "copy_mdd30": mdd30 if d30 else None,
        "own_pnl30": round(sum(p.pnl for p in d30), 2) if d30 else None, "slope30": slope30, "r2_30": feats["r2_30"],
        "trades_day": feats["trades_day"], "active_days": days_any, "max_streak": rec_max if d90 else None,
        "win_rate30": sm["win_rate"], "avg_entry": sm["avg_entry"], "copy_cost30": sm["copy_cost"],
        "last_buy": max((f.ts for f in buys90), default=None), "style": style_of(feats),
    }
    return {"features": feats, "exclusions": ex, "ratio": rr, "summary": summary, "sample": len(d30)}


def label(fills: list[Fill], markets: dict[str, Market], s: dict, n: float, t: int) -> dict | None:
    """What copying at 1:n from t would have done over the next 14 days (positions finished by t+21).
    None when every position entered is still unfinished (no outcome to learn from)."""
    end, settle = t + HORIZON, t + SETTLE
    fl = [f for f in fills if t - LONG <= f.ts < settle]
    ps = build_positions(fl, as_of(markets, settle), {**s, "ratio": n})
    entered = [p for p in ps if t <= p.entry_ts < end]
    done = [p for p in entered if p.copy_pnl is not None and (p.finished_ts or 0) <= settle]
    bank = s["bankroll"]
    if entered and not done:
        return None
    pnl = sum(p.copy_pnl for p in done)
    cost = sum(p.copy_cost for p in done)
    mdd = drawdown([p.copy_pnl for p in sorted(done, key=lambda p: p.finished_ts or 0)])
    streak = max((len(r) for r in loss_streaks(done)), default=0)
    # a safe fortnight also earns a real return: buying at 93c to win 7% is not safe just because no loss came yet
    safe = cost > 0 and pnl >= SAFE_RETURN * cost and mdd <= SAFE_MDD * bank and streak < SAFE_STREAK
    return {"safe": safe, "pnl": pnl, "cost": cost, "mdd": mdd, "streak": streak, "entered": len(entered), "done": len(done),
            "score": pnl / max(mdd, 0.02 * bank), "ret": pnl / cost if cost > 0 else None,
            "win_rate": sum((p.copy_pnl or 0) > 0 for p in done) / len(done) if done else None}


def hard_fail(exclusions: list[dict]) -> list[str]:
    """Ids of the hard rules a wallet fails (information-only rows never exclude)."""
    return [x["id"] for x in exclusions if x["passed"] is False and x.get("hard", True)]


TARGET_P = 0.60  # chance of a profitable copy fortnight needed to be a target (the average wallet: 64%, the top picks ~87%)


def status_of(a: dict, exp_ret: float | None, p_profit: float | None = None) -> str:
    """excluded > too_big (not copyable at this bankroll) > thin (too little data) > unscored > target (typical copy
    return above zero and, with the copy model, a chance of profit of at least TARGET_P) / watch"""
    if hard_fail(a["exclusions"]):
        return "excluded"
    if not a["ratio"]["copyable"]:
        return "too_big"
    if a["sample"] < MIN_SAMPLE:
        return "thin"
    if exp_ret is None:
        return "unscored"
    return "target" if exp_ret > 0 and (p_profit is None or p_profit >= TARGET_P) else "watch"


# ------------------------------------------------------------------ learning the weights (numpy)


def _prep_fit(X):
    import numpy as np

    lo = np.nanpercentile(X, 1, axis=0)
    hi = np.nanpercentile(X, 99, axis=0)
    Xc = np.clip(X, lo, hi)
    med = np.nanmedian(Xc, axis=0)
    Xc = np.where(np.isnan(Xc), med, Xc)
    mu, sd = Xc.mean(axis=0), Xc.std(axis=0)
    return {"lo": lo, "hi": hi, "med": med, "mu": mu, "sd": np.where(sd > 0, sd, 1.0)}


def _prep_apply(X, p):
    import numpy as np

    Xc = np.clip(X, p["lo"], p["hi"])
    Xc = np.where(np.isnan(Xc), p["med"], Xc)
    return (Xc - p["mu"]) / p["sd"]


def _rank(a):
    import numpy as np

    order = a.argsort(kind="mergesort")
    r = np.empty(len(a))
    r[order] = np.arange(len(a))
    # average ties
    _, inv, counts = np.unique(a, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, weights=r)
    return sums[inv] / counts[inv]


def spearman(Z, y):
    import numpy as np

    ry = _rank(y)
    ry = ry - ry.mean()
    out = np.zeros(Z.shape[1])
    for j in range(Z.shape[1]):
        rx = _rank(Z[:, j])
        rx = rx - rx.mean()
        d = math.sqrt(float((rx * rx).sum() * (ry * ry).sum()))
        out[j] = float((rx * ry).sum()) / d if d > 0 else 0.0
    return out


def logistic(Z, y, lam: float, iters: int = 50):
    """Ridge logistic regression by Newton's method; intercept not penalised. Returns (b0, w)."""
    import numpy as np

    n, k = Z.shape
    A = np.hstack([np.ones((n, 1)), Z])
    beta = np.zeros(k + 1)
    pen = np.full(k + 1, lam)
    pen[0] = 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(A @ beta, -30, 30)))
        g = A.T @ (p - y) + pen * beta
        H = (A * (p * (1 - p))[:, None]).T @ A + np.diag(pen) + 1e-9 * np.eye(k + 1)
        step = np.linalg.solve(H, g)
        beta -= step
        if np.abs(step).max() < 1e-7:
            break
    return float(beta[0]), beta[1:]


def fit(rows: list[dict], names: list[str], lam: float = 5.0) -> dict:
    """Fit both weightings on labelled snapshots. rows: {"t", "features", "safe"}."""
    import numpy as np

    X = np.array([[r["features"].get(k) if r["features"].get(k) is not None else np.nan for k in names] for r in rows], dtype=float)
    style = np.array([style_of(r["features"]) or "" for r in rows])
    y = np.array([1.0 if r["safe"] else 0.0 for r in rows])
    t = np.array([r["t"] for r in rows])
    use = (np.isnan(X).mean(axis=0) <= 0.5) & np.array([k not in NOT_INPUTS for k in names])
    names = [k for k, u in zip(names, use) if u]
    X = X[:, use]
    prep = _prep_fit(X)
    Z = _prep_apply(X, prep)
    rho = spearman(Z, y)
    mid = np.median(t)
    early, late = t <= mid, t > mid
    if early.sum() >= 30 and late.sum() >= 30 and len(set(t)) >= 2:
        r1, r2 = spearman(Z[early], y[early]), spearman(Z[late], y[late])
        stable = (np.sign(r1) == np.sign(r2)) & (np.minimum(np.abs(r1), np.abs(r2)) >= 0.02)
    else:
        r1 = r2 = rho
        stable = np.abs(rho) >= 0.02
    w_corr = np.where(stable, rho, 0.0)
    s = Z @ w_corr
    a0, a = logistic(s[:, None], y, lam=0.0)  # Platt scaling: correlation score -> probability
    # Ridge uses the same stable indicators, and keeps only weights pointing the same way as the indicator's own
    # correlation: when two indicators overlap, an unconstrained fit can give one of them the "wrong" sign
    # (more profit -> less safe) to cancel the other. Such an indicator is dropped and the rest refitted, so every
    # weight keeps its plain meaning while the overlap is still corrected.
    use_r = stable.copy()
    sign_dropped = np.zeros(len(names), dtype=bool)
    for _ in range(len(names)):
        b0, w_kept = logistic(Z[:, use_r], y, lam=lam)
        w_ridge = np.zeros(len(names))
        w_ridge[use_r] = w_kept
        wrong = use_r & (np.sign(w_ridge) != np.sign(rho)) & (w_ridge != 0)
        if not wrong.any():
            break
        worst = int(np.argmax(np.where(wrong, np.abs(w_ridge), -1)))  # one at a time: dropping it can fix the others
        use_r[worst] = False
        sign_dropped[worst] = True
    # per style: the style's own correlations, shrunk toward the all-wallet ones, and its own probability scale
    groups = {}
    for g, _, _, _ in STYLES:
        m = style == g
        n_g = int(m.sum())
        if n_g >= 30 and 0 < y[m].mean() < 1:
            rho_g = spearman(Z[m], y[m])
            w_g = np.where(stable, (n_g * rho_g + SHRINK * rho) / (n_g + SHRINK), 0.0)
            g0, ga = logistic((Z[m] @ w_g)[:, None], y[m], lam=0.0)
            groups[g] = {"n": n_g, "base_rate": float(y[m].mean()), "rho": rho_g.tolist(), "w": w_g.tolist(), "platt": [g0, float(ga[0])]}
    feats = [
        {"name": k, "rho": float(rho[j]), "rho_early": float(r1[j]), "rho_late": float(r2[j]), "kept": bool(stable[j]), "w_corr": float(w_corr[j]),
         "w_ridge": float(w_ridge[j]), "sign_dropped": bool(sign_dropped[j]), "lo": float(prep["lo"][j]), "hi": float(prep["hi"][j]), "med": float(prep["med"][j]),
         "mu": float(prep["mu"][j]), "sd": float(prep["sd"][j])}
        for j, k in enumerate(names)
    ]
    return {"features": feats, "platt": [a0, float(a[0])], "b0": b0, "groups": groups, "rows": len(rows), "base_rate": float(y.mean()), "lam": lam}


def _scale(model: dict, method: str, group: str | None):
    """(intercept, slope, weight of feature j) for a method. "corr" uses the wallet's style group when the model has one
    for it; "global" is the one set of correlation weights for all wallets."""
    if method == "ridge":
        return model["b0"], 1.0, lambda j, f: f["w_ridge"]
    grp = (model.get("groups") or {}).get(group) if method == "corr" and group else None
    if grp:
        return grp["platt"][0], grp["platt"][1], lambda j, f: grp["w"][j]
    return model["platt"][0], model["platt"][1], lambda j, f: f["w_corr"]


def baseline(model: dict, method: str | None = None, group: str | None = None) -> float:
    """Safety of an average wallet (every indicator at its training mean): where each wallet's breakdown starts."""
    logit, _, _ = _scale(model, method or model["method"], group)
    return 1 / (1 + math.exp(-logit))


def predict(model: dict, features: dict, method: str | None = None) -> tuple[float, list[dict]]:
    """Probability of a safe next 14 days, and every weighted indicator's push on it, in log-odds from the
    average wallet (+ safer, - riskier). The pushes add up: baseline log-odds + sum of pushes = the wallet's log-odds."""
    method = method or model["method"]
    logit, slope, weight = _scale(model, method, style_of(features))
    contrib = []
    for j, f in enumerate(model["features"]):
        v = features.get(f["name"])
        x = f["med"] if v is None else min(max(float(v), f["lo"]), f["hi"])
        z = (x - f["mu"]) / f["sd"]
        w = slope * weight(j, f)
        c = w * z
        logit += c
        if w:
            contrib.append({"name": f["name"], "value": v, "average": f["mu"], "z": z, "weight": w, "effect": c})
    p = 1 / (1 + math.exp(-max(-30.0, min(30.0, logit))))
    contrib.sort(key=lambda c: -abs(c["effect"]))
    return p, contrib


def auc(p, y) -> float | None:
    pos, neg = y == 1, y == 0
    if not pos.any() or not neg.any():
        return None
    r = _rank(p)
    return float((r[pos].sum() - pos.sum() * (pos.sum() - 1) / 2) / (pos.sum() * neg.sum()))


def _metrics(p, y, top_mask=None) -> dict:
    import numpy as np

    p = np.clip(p, 1e-6, 1 - 1e-6)
    out = {
        "n": int(len(y)), "base_rate": float(y.mean()) if len(y) else None, "auc": auc(p, y),
        "log_loss": float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean()) if len(y) else None,
        "brier": float(((p - y) ** 2).mean()) if len(y) else None,
    }
    sel = p >= SAFE_THRESHOLD / 100
    out["at_threshold"] = {"n": int(sel.sum()), "safe_rate": float(y[sel].mean()) if sel.any() else None}
    out["calibration"] = [
        {"from": b / 10, "to": (b + 1) / 10, "n": int(m.sum()), "predicted": float(p[m].mean()), "actual": float(y[m].mean())}
        for b in range(10) if (m := (p >= b / 10) & (p < (b + 1) / 10 + (1e-9 if b == 9 else 0))).any()
    ]
    return out


def walk_forward(rows: list[dict], names: list[str], lam: float = 5.0, min_dates: int = 3, min_rows: int = 200) -> dict:
    """Train on every week whose label was known by the test week (T + 21 d <= test T), test on that week."""
    import numpy as np

    dates = sorted({r["t"] for r in rows})
    meths = ("corr", "global", "ridge")  # per-style correlation weights (in use), one set for all wallets, ridge
    preds: dict[str, list] = {k: [] for k in meths}
    ys, folds = [], []
    for d in dates:
        train = [r for r in rows if r["t"] + SETTLE <= d]
        test = [r for r in rows if r["t"] == d]
        if len({r["t"] for r in train}) < min_dates or len(train) < min_rows or not test:
            continue
        m = fit(train, names, lam)
        y = np.array([1.0 if r["safe"] else 0.0 for r in test])
        fold = {"t": d, "train": len(train), "test": len(test)}
        for meth in meths:
            p = np.array([predict(m, r["features"], meth)[0] for r in test])
            preds[meth].append(p)
            fold[meth] = auc(p, y)
        ys.append(y)
        folds.append(fold)
    if not folds:
        return {"folds": [], **{k: None for k in meths}}
    y = np.concatenate(ys)
    return {"folds": folds, **{meth: _metrics(np.concatenate(preds[meth]), y) for meth in meths}}


# ------------------------------------------------------------------ the return model (27 Nov 2026)
#
# Target: the copy's return per dollar over the next 14 days (label "ret": copy PnL / money the copy put in, at
# MODEL_SLIPPAGE). Each indicator is turned into a percentile (0-100: the share of training snapshots with a lower value),
# and its weight is the rank correlation of that indicator with the copy return; indicators whose correlation changes sign
# between the earlier and later half of the weeks, or stays under RET_MIN_RHO, get no weight. Per price style the weights
# are the style's own correlations shrunk toward the all-wallet ones (SHRINK). A wallet's score = sum of
# weight x (percentile - 50), in points; the score is then mapped to an expected return by what the training snapshots
# with similar scores actually returned (dollar-weighted, made non-decreasing).

RET_MIN_RHO = 0.02
RET_BINS = 12
GRID101 = [float(i) for i in range(101)]


def _pct_table(q: list[float]) -> tuple[list[float], list[float]]:
    """101 quantiles -> (distinct values, mean percentile of each) for interpolation that handles ties."""
    xs, ps = [], []
    for i, v in enumerate(q):
        if xs and v == xs[-1]:
            ps[-1].append(float(i))
        else:
            xs.append(v)
            ps.append([float(i)])
    return xs, [sum(p) / len(p) for p in ps]


def _interp(x: float, xs: list[float], ys: list[float]) -> float:
    import bisect

    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    j = bisect.bisect_right(xs, x)
    x0, x1, y0, y1 = xs[j - 1], xs[j], ys[j - 1], ys[j]
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else (y0 + y1) / 2


def percentile(value: float | None, q: list[float]) -> float:
    """Where a value sits among the training snapshots, 0-100 (50 when unknown)."""
    if value is None or (isinstance(value, float) and (math.isnan(value) or math.isinf(value))):
        return 50.0
    xs, ps = _pct_table(q)
    return 50.0 if len(xs) < 2 else _interp(float(value), xs, ps)


def _pav(ys: list[float], ws: list[float]) -> list[float]:
    """Pool-adjacent-violators: the weighted non-decreasing fit of ys (already in score order)."""
    out: list[list[float]] = []
    for y, w in zip(ys, ws):
        out.append([y, w, 1])
        while len(out) > 1 and out[-2][0] > out[-1][0]:
            y2, w2, n2 = out.pop()
            y1, w1, n1 = out.pop()
            w = w1 + w2
            out.append([(y1 * w1 + y2 * w2) / w if w else (y1 + y2) / 2, w, n1 + n2])
    fit: list[float] = []
    for y, _, k in out:
        fit += [y] * int(k)
    return fit


def _calibrate(score, pnl, cost) -> dict:
    """Score -> expected return: RET_BINS equal-count bins, dollar-weighted return each, made non-decreasing."""
    import numpy as np

    order = np.argsort(score, kind="mergesort")
    bins = [b for b in np.array_split(order, min(RET_BINS, max(1, len(order) // 50))) if len(b)]
    xs = [float(np.median(score[b])) for b in bins]
    ws = [float(cost[b].sum()) for b in bins]
    ys = [float(pnl[b].sum() / cost[b].sum()) if cost[b].sum() > 0 else 0.0 for b in bins]
    return {"x": xs, "raw": ys, "y": _pav(ys, ws), "n": [int(len(b)) for b in bins], "q": [float(v) for v in np.percentile(score, GRID101)]}


def fit_return(rows: list[dict], names: list[str]) -> dict | None:
    """rows: {"t", "features", "label"} with label pnl/cost. Weights = percentile correlation with the copy return."""
    import numpy as np

    rows = [r for r in rows if (r["label"].get("cost") or 0) > 0]
    if len(rows) < 100:
        return None
    pnl = np.array([r["label"]["pnl"] for r in rows], dtype=float)
    cost = np.array([r["label"]["cost"] for r in rows], dtype=float)
    y = pnl / cost
    t = np.array([r["t"] for r in rows])
    style = np.array([style_of(r["features"]) or "" for r in rows])
    X = np.array([[r["features"].get(k) if r["features"].get(k) is not None else np.nan for k in names] for r in rows], dtype=float)
    X[~np.isfinite(X)] = np.nan
    use = (np.isnan(X).mean(axis=0) <= 0.5) & np.array([k not in NOT_INPUTS for k in names])
    names = [k for k, u in zip(names, use) if u]
    X = X[:, use]
    Q = np.nanpercentile(X, GRID101, axis=0)  # (101, k)
    P = np.full(X.shape, 50.0)
    for j in range(X.shape[1]):
        xs, ps = _pct_table([float(v) for v in Q[:, j]])
        ok = ~np.isnan(X[:, j])
        if len(xs) >= 2:
            P[ok, j] = np.interp(X[ok, j], xs, ps)
    rho = spearman(P, y)
    mid = np.median(t)
    early, late = t <= mid, t > mid
    if early.sum() >= 30 and late.sum() >= 30 and len(set(t.tolist())) >= 2:
        r1, r2 = spearman(P[early], y[early]), spearman(P[late], y[late])
        stable = (np.sign(r1) == np.sign(r2)) & (np.minimum(np.abs(r1), np.abs(r2)) >= RET_MIN_RHO)
    else:
        r1 = r2 = rho
        stable = np.abs(rho) >= RET_MIN_RHO
    w = np.where(stable, rho, 0.0)
    D = P - 50.0
    score = D @ w
    groups = {}
    for g, _, _, _ in STYLES:
        m = style == g
        n_g = int(m.sum())
        if n_g >= 100:
            rho_g = spearman(P[m], y[m])
            w_g = np.where(stable, (n_g * rho_g + SHRINK * rho) / (n_g + SHRINK), 0.0)
            score[m] = D[m] @ w_g
            groups[g] = {"n": n_g, "w": w_g.tolist(), "rho": rho_g.tolist(), "mean_ret": float(pnl[m].sum() / cost[m].sum()),
                         "calib": _calibrate(score[m], pnl[m], cost[m])}
    feats = [{"name": k, "rho": float(rho[j]), "rho_early": float(r1[j]), "rho_late": float(r2[j]), "kept": bool(stable[j]), "w": float(w[j]),
              "q": [float(v) for v in Q[:, j]]} for j, k in enumerate(names)]
    return {"target": "copy return per $ over the next 14 days", "slippage": MODEL_SLIPPAGE, "features": feats, "groups": groups,
            "calib": _calibrate(score, pnl, cost), "rows": len(rows), "mean_ret": float(pnl.sum() / cost.sum())}


def predict_return(rm: dict, features: dict) -> dict:
    """Expected copy return per $ (next 14 days), the score in points, where the score sits among training snapshots of
    the same style, and every weighted indicator's line: (percentile - 50) x weight = points."""
    grp = (rm.get("groups") or {}).get(style_of(features) or "")
    lines, score = [], 0.0
    for j, f in enumerate(rm["features"]):
        w = grp["w"][j] if grp else f["w"]
        if not w:
            continue
        v = features.get(f["name"])
        pc = percentile(v, f["q"])
        pts = w * (pc - 50.0)
        score += pts
        lines.append({"name": f["name"], "value": v, "pct": pc, "weight": w, "points": pts})
    cal = grp["calib"] if grp else rm["calib"]
    lines.sort(key=lambda c: -abs(c["points"]))
    exp = _interp(score, cal["x"], cal["y"]) if cal["x"] else rm["mean_ret"]
    base = _interp(0.0, cal["x"], cal["y"]) if cal["x"] else rm["mean_ret"]
    return {"exp_ret": exp, "score": score, "score_pct": percentile(score, cal["q"]), "lines": lines, "baseline": base}


# ------------------------------------------------------------------ the copy model (28 Nov 2026)
# Two gradient-boosted tree models read every indicator of a wallet's history together, the trajectory included:
# the chance that copying it for the next 14 days ends in profit, and the typical copy return per $ (median, so a few huge
# wins do not drive it). A third gives the typical $ result at the bankroll. Ranked by chance x return. On unseen weeks
# (docs/WALLET-TRACKER-DOCS.md, Part 2) the top 25 each week were copied at a profit 87% of the time, against 78% for the percentile model.

GBM_PARAMS = {"max_iter": 200, "learning_rate": 0.05, "max_leaf_nodes": 15, "l2_regularization": 1.0}
REASONS = 6  # indicators shown per wallet: the ones that moved its chance of profit most
REASON_POOL = 30  # ...chosen among the indicators that move chances most across all wallets (keeps rescoring fast)
_GBM_CACHE: dict = {}
_ONE_THREAD: list = []


def _predict_single_threaded() -> None:
    """Predictions are tiny and run from many worker threads at once: give OpenMP one thread per process. Left at the
    default (one per core), every predict call wakes 32 threads that then spin, and 4 idle model processes burnt ~8 cores
    (28 Nov 2026). Training raises the limit again for its own duration (see train)."""
    if not _ONE_THREAD:
        import sklearn.ensemble  # noqa: F401  (loads its OpenMP library first: threadpoolctl only limits loaded ones)
        from threadpoolctl import threadpool_limits

        _ONE_THREAD.append(threadpool_limits(limits=1, user_api="openmp"))


def _gbm_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if (r.get("label") or {}).get("cost") and r["label"]["cost"] > 0]


def _matrix(feats: list[dict], names: list[str]):
    import numpy as np

    X = np.full((len(feats), len(names)), np.nan)
    for i, f in enumerate(feats):
        for j, k in enumerate(names):
            v = f.get(k)
            if isinstance(v, bool):
                v = float(v)
            if isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isinf(v) or math.isnan(v))):
                X[i, j] = v
    return X


def gbm_names(rows: list[dict]) -> list[str]:
    return sorted({k for r in rows for k, v in r["features"].items() if isinstance(v, (int, float)) and not isinstance(v, bool)})


def _fit_gbm_models(X, won, ret, usd):
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    clf = HistGradientBoostingClassifier(min_samples_leaf=100, random_state=0, **GBM_PARAMS).fit(X, won)
    reg = HistGradientBoostingRegressor(min_samples_leaf=200, loss="absolute_error", random_state=0, **GBM_PARAMS).fit(X, ret)
    usd_m = HistGradientBoostingRegressor(min_samples_leaf=200, loss="absolute_error", random_state=0, **GBM_PARAMS).fit(X, usd)
    return clf, reg, usd_m


def _labels(rows: list[dict]):
    import numpy as np

    pnl = np.array([r["label"]["pnl"] for r in rows], dtype=float)
    cost = np.array([r["label"]["cost"] for r in rows], dtype=float)
    return pnl, cost, pnl > 0, np.clip(pnl / cost, -1, 3)


def fit_gbm(rows: list[dict], names: list[str] | None = None) -> dict | None:
    """Fit the copy model on labelled snapshots. Returns a JSON-safe dict (the trees are pickled, base64)."""
    import base64
    import pickle

    import numpy as np

    rows = _gbm_rows(rows)
    if len(rows) < 500:
        return None
    names = names or gbm_names(rows)
    X = _matrix([r["features"] for r in rows], names)
    pnl, cost, won, ret = _labels(rows)
    clf, reg, usd_m = _fit_gbm_models(X, won, ret, np.clip(pnl, np.percentile(pnl, 1), np.percentile(pnl, 99)))
    med = [None if np.all(np.isnan(X[:, j])) else float(np.nanmedian(X[:, j])) for j in range(len(names))]
    pct = {k: [float(x) for x in np.nanpercentile(X[:, j], GRID101)] for j, k in enumerate(names) if not np.all(np.isnan(X[:, j]))}
    # the indicators that move a wallet's chance most, on a sample: only these are tried as per-wallet reasons
    sample = np.random.default_rng(0).choice(len(rows), size=min(500, len(rows)), replace=False)
    medv = np.array([np.nan if m is None else m for m in med])
    Xs = X[sample]
    eff = _effects(clf, Xs, clf.predict_proba(Xs)[:, 1], medv, list(range(len(names))))
    reason_cols = [int(j) for j in np.argsort(-np.abs(eff).mean(axis=0))[:REASON_POOL] if np.abs(eff[:, j]).mean() > 0]
    blob = base64.b64encode(pickle.dumps((clf, reg, usd_m))).decode()
    return {"names": names, "median": med, "pct": pct, "blob": blob, "rows": len(rows), "base_win": float(won.mean()),
            "base_ret": float(pnl.sum() / cost.sum()), "reason_cols": reason_cols, "importance": {names[j]: float(np.abs(eff[:, j]).mean()) for j in reason_cols}}


def _gbm_models(gm: dict):
    import base64
    import pickle

    key = hash(gm["blob"][:200] + gm["blob"][-200:]) ^ len(gm["blob"])
    if key not in _GBM_CACHE:
        _GBM_CACHE.clear()
        _GBM_CACHE[key] = pickle.loads(base64.b64decode(gm["blob"]))  # noqa: S301 - our own model, from our own DB
    return _GBM_CACHE[key]


def predict_gbm(gm: dict, feats: list[dict], reasons: bool = True) -> list[dict]:
    """For each wallet: chance the copy ends in profit, typical return per $, typical $ at the bankroll, the ranking
    value (chance x return) and, with `reasons`, the indicators that moved its chance most: for each, the change in
    chance when that indicator alone is set to the typical wallet's value."""

    if not feats:
        return []
    _predict_single_threaded()  # more threads made a busy machine 12x slower (28 Nov 2026): one thread, always
    return _predict_gbm(gm, feats, reasons)


def _effects(clf, X, p, med, cols):
    """Change in chance of profit when each indicator in `cols` alone is set to the typical value, (rows x all columns)."""
    import numpy as np

    effects = np.zeros(X.shape)
    keep = np.zeros(X.shape[1], bool)
    keep[cols] = True
    rows, cj = np.where(~np.isnan(X) & ~np.isnan(med)[None, :] & (X != med[None, :]) & keep[None, :])
    CHUNK = 50_000
    for a in range(0, len(rows), CHUNK):
        ri, cc = rows[a : a + CHUNK], cj[a : a + CHUNK]
        V = X[ri].copy()
        V[np.arange(len(ri)), cc] = med[cc]
        effects[ri, cc] = p[ri] - clf.predict_proba(V)[:, 1]
    return effects


def _predict_gbm(gm: dict, feats: list[dict], reasons: bool) -> list[dict]:
    import numpy as np

    clf, reg, usd_m = _gbm_models(gm)
    names = gm["names"]
    X = _matrix(feats, names)
    p = clf.predict_proba(X)[:, 1]
    r = reg.predict(X)
    u = usd_m.predict(X)
    out = [{"p_profit": float(p[i]), "exp_ret": float(r[i]), "usd14": float(u[i]), "rank": float(p[i] * max(r[i], 0.0)), "reasons": []} for i in range(len(feats))]
    if not reasons:
        return out
    # every (wallet, indicator) variant with that one indicator at the typical value, predicted in a few large calls
    # (one call per indicator made a single wallet take ~15 s), and only for the indicators that matter most overall
    med = np.array([np.nan if m is None else m for m in gm["median"]])
    cols = gm.get("reason_cols") or list(range(len(names)))
    effects = _effects(clf, X, p, med, cols)
    for i in range(len(feats)):
        top = np.argsort(-np.abs(effects[i]))[:REASONS]
        out[i]["reasons"] = [{"name": names[j], "value": float(X[i, j]), "pct": round(percentile(float(X[i, j]), gm["pct"][names[j]]), 1) if names[j] in gm["pct"] else None,
                              "typical": gm["median"][j], "effect": round(float(effects[i, j]) * 100, 2)} for j in top if effects[i, j] != 0]
    return out


def walk_forward_gbm(rows: list[dict], names: list[str] | None = None, min_dates: int = 3, min_rows: int = 500, last: int = 5) -> dict:
    """The last `last` weeks, each predicted by a model trained only on weeks whose outcome was known by then:
    how often the top picks were copied at a profit, what they earned, and how well profit/loss was told apart."""
    import numpy as np

    rows = _gbm_rows(rows)
    names = names or gbm_names(rows)
    X = _matrix([r["features"] for r in rows], names)
    pnl, cost, won, ret = _labels(rows)
    T = np.array([r["t"] for r in rows])
    ok = np.array([not r.get("excluded") for r in rows])
    folds, agg = [], {}
    for d in sorted(set(T.tolist()))[-last:]:
        tr, te = T + SETTLE <= d, np.where(T == d)[0]
        if len(set(T[tr].tolist())) < min_dates or tr.sum() < min_rows or not len(te):
            continue
        clf, reg, _ = _fit_gbm_models(X[tr], won[tr], ret[tr], pnl[tr])
        p = clf.predict_proba(X[te])[:, 1]
        rank = p * np.maximum(reg.predict(X[te]), 0)
        order = te[np.argsort(-rank, kind="mergesort")]
        elig = order[ok[order]]
        fold = {"t": int(d), "test": int(len(te)), "auc": auc(p, won[te].astype(int))}
        for k, take in (("all", order), ("top10", order[:10]), ("top25", order[:25]), ("top50", order[:50]), ("eligible_top25", elig[:25])):
            if not len(take):
                continue
            c = float(cost[take].sum())
            fold[k] = {"n": int(len(take)), "ret": float(pnl[take].sum()) / c if c > 0 else None, "win": float(won[take].mean()), "median_usd": float(np.median(pnl[take]))}
            a = agg.setdefault(k, {"n": 0, "pnl": 0.0, "cost": 0.0, "wins": 0, "weeks": 0, "weeks_up": 0, "usd": []})
            a["n"] += int(len(take)); a["pnl"] += float(pnl[take].sum()); a["cost"] += c; a["wins"] += int(won[take].sum())
            a["weeks"] += 1; a["weeks_up"] += int(pnl[take].sum() > 0); a["usd"] += pnl[take].tolist()
        folds.append(fold)
    summary = {k: {"n": v["n"], "ret": v["pnl"] / v["cost"] if v["cost"] > 0 else None, "win": v["wins"] / v["n"] if v["n"] else None,
                   "median_usd": float(np.median(v["usd"])) if v["usd"] else None, "weeks": v["weeks"], "weeks_up": v["weeks_up"]} for k, v in agg.items()}
    aucs = [f["auc"] for f in folds if f.get("auc") is not None]
    return {"folds": folds, "summary": summary, "auc": float(np.mean(aucs)) if aucs else None}


def train(rows: list[dict], names: list[str], lam: float = 5.0) -> dict:
    """The safe-fortnight weights (bot C) and the copy model (bots A and B, the Copy wallets list), each tested on unseen weeks."""
    wf = walk_forward(rows, names, lam)
    method = METHOD
    m = fit(rows, names, lam)
    m.update({"model": MODEL, "method": method, "walk_forward": wf, "trained_at": int(time.time()), "dates": len({r["t"] for r in rows}),
              "feature_version": FEATURE_VERSION, "slippage": MODEL_SLIPPAGE})
    if rows and all("label" in r for r in rows):
        import os

        import sklearn.ensemble  # noqa: F401  (load OpenMP before limiting it: threadpoolctl only sees loaded libraries)
        from threadpoolctl import threadpool_limits

        gn = gbm_names(_gbm_rows(rows))
        # training: one OpenMP thread by default. On this machine (32 busy job workers, MSVC OpenMP) more threads are far
        # slower, not faster: a 1,200-row fit took 4 s on 1 thread, 188 s on 4 and over 7 minutes on 16 (28 Nov 2026)
        with threadpool_limits(limits=max(1, int(os.environ.get("WT_TRAIN_THREADS", "1"))), user_api="openmp"):
            m["gbm"] = fit_gbm(rows, gn)
            m["walk_forward_gbm"] = walk_forward_gbm(rows, gn)
    return m
