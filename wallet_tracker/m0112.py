"""COPY-M0112: is copying this wallet safe, at what ratio, and how safe? (design: docs/COPY-M0112.md)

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

from .copytrade import (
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
RULES_VERSION = 2  # bump when an exclusion changes: stored wallets are re-judged (2: X3 15%, X4 record = 90 days)
FEATURE_VERSION = 2  # bump when a feature or the label changes: snapshots are then rebuilt (2: return-based label, style features)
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

# hard exclusions (thresholds accepted 26 Nov 2026)
X2_MAX, X2_FREE_PRICE = 0.02, 0.97  # sold before resolution; sells at >= 97c count as waiting for resolution
X3_PRICE, X3_MAX = 0.95, 0.15  # loosened from 5% on 26 Nov 2026
X4_RECORD, X4_FOUR, X4_THREE_PER100 = 6, 2, 3.0
X5_MDD, X5_RECOVERY = 0.20, 1.5
X6_DAYS = 15


# The hard exclusions decide who is in or out; they are not also inputs of the safety factor. Trained on every
# wallet (few pass all six), the model would otherwise learn that excluded behaviour looks safe (found 26 Nov 2026:
# buying at 95c+ gives small, frequent wins, so it earned a positive weight).
NOT_INPUTS = {"x1", "x2", "x3", "x4", "x5", "x6", "x4_n4", "x4_per100",
              # raw price is not safety in itself (it sets the payoff shape); it picks the style instead, and edge/return
              # measures carry what price means for safety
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


def assess(wallet: str, fills: list[Fill], pairs_ts: list[int], rebate_share: float, markets: dict[str, Market], s: dict, t: int) -> dict:
    """Everything the model knows about a wallet at time t, from fills before t only.

    `markets` must already be as of t (see as_of) when t is in the past. Returns features (the model's inputs),
    exclusions X1-X6, the ratio range and a summary for display.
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

    # ---- hard exclusions
    ex = []
    big = [p for p in ps90 if p.cost / n >= min_order]
    units = hedge_units(big, markets)
    n_hedged = sum(hedged(v) for v in units.values())
    ex.append(_x("X1", "Hedges: markets/events with both sides or several outcomes, 90d", n_hedged if units else None, f"{n_hedged} of {len(units)}",
                 "none (copyable positions)", None if not units else n_hedged == 0))

    def sold_early(p: Position) -> bool:
        m = markets.get(p.cid)
        res = m.closed_ts if m and m.closed else None
        return any(f.side == "SELL" and f.price < X2_FREE_PRICE and (res is None or f.ts <= res) for f in p.fills)
    early = sum(sold_early(p) for p in ps90) / len(ps90) if ps90 else None
    ex.append(_x("X2", "Closes before resolution: positions sold under 97¢, 90d", early, f"{early * 100:.1f}%" if early is not None else "",
                 f"≤ {X2_MAX * 100:.0f}% (sells at 97¢+ allowed)", None if early is None else early <= X2_MAX))

    if buys90:
        hi_n = sum(f.price >= X3_PRICE for f in buys90) / len(buys90)
        usd = sum(f.usdc for f in buys90)
        hi_usd = sum(f.usdc for f in buys90 if f.price >= X3_PRICE) / usd if usd else 0.0
        med = statistics.median(f.price for f in buys90)
        x3 = max(hi_n, hi_usd)
        ex.append(_x("X3", "Buys at 95¢ or more, 90d (by count / by dollars)", x3, f"{hi_n * 100:.1f}% / {hi_usd * 100:.1f}%, median {med * 100:.0f}¢",
                     f"≤ {X3_MAX * 100:.0f}% each, median under 95¢", hi_n <= X3_MAX and hi_usd <= X3_MAX and med < X3_PRICE))
    else:
        ex.append(_x("X3", "Buys at 95¢ or more, 90d", None, "", "≤ 5%", None))

    rec_max = max((len(r) for r in loss_streaks(d90)), default=0)  # "on record" = the last 90 days (user, 26 Nov 2026)
    runs90 = loss_streaks(d90)
    n4 = sum(len(r) >= 4 for r in runs90)
    n3 = sum(len(r) >= 3 for r in runs90)
    per100 = n3 / len(d90) * 100 if d90 else 0.0
    ok4 = rec_max < X4_RECORD and n4 < X4_FOUR and not (n3 >= 2 and per100 > X4_THREE_PER100)
    ex.append(_x("X4", "Losing streaks, 90d: longest; streaks of 4+; streaks of 3+ per 100", rec_max if d90 else None,
                 f"{rec_max}; {n4}; {per100:.1f}/100", "longest ≤ 5; fewer than 2 of 4+; at most 3 of 3+ per 100", ok4 if d90 else None))

    mdd30 = checks["mdd"]["value"]
    pnl30 = sm["copy_pnl"]
    if d30:
        rec = pnl30 / mdd30 if mdd30 > 0 else (math.inf if pnl30 > 0 else 0.0)
        ok5 = mdd30 <= X5_MDD * bank and rec >= X5_RECOVERY
        shown = f"${mdd30:,.0f} ({mdd30 / bank * 100:.1f}% of bankroll), PnL÷DD " + ("∞" if rec == math.inf else f"{rec:.2f}")
        ex.append(_x("X5", f"Copy drawdown at 1:{n:g}, 30d", mdd30, shown, f"≤ {X5_MDD * 100:.0f}% of bankroll and PnL÷DD ≥ {X5_RECOVERY}", ok5))
    else:
        ex.append(_x("X5", f"Copy drawdown at 1:{n:g}, 30d", None, "", "≤ 20% of bankroll", None))

    days_any = len({int((t - f.ts) // DAY) for f in fills_t if f.ts > t30})  # 30 whole days back from t
    ex.append(_x("X6", "Days traded of the last 30", days_any, f"{days_any} days", f"≥ {X6_DAYS}", days_any >= X6_DAYS))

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
    for x in ex:
        feats[x["id"].lower()] = None if x["value"] is None or (isinstance(x["value"], float) and math.isinf(x["value"])) else float(x["value"])
    feats["x4_n4"], feats["x4_per100"] = float(n4), per100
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
    # style-neutral: what the price means for a copier, not the price itself
    usd90 = sum(f.usdc for f in buys90)
    feats["style_entry"] = sum(f.price * f.usdc for f in buys90) / usd90 if usd90 else None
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
            "score": pnl / max(mdd, 0.02 * bank)}


def status_of(a: dict, safety: float | None) -> str:
    """excluded > too_big (not copyable at this bankroll) > thin (too little data) > unscored > target / watch"""
    if any(x["passed"] is False for x in a["exclusions"]):
        return "excluded"
    if not a["ratio"]["copyable"]:
        return "too_big"
    if a["sample"] < MIN_SAMPLE:
        return "thin"
    if safety is None:
        return "unscored"
    return "target" if safety >= SAFE_THRESHOLD else "watch"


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


# Chosen 26 Nov 2026: correlation weights. Every stable indicator keeps a weight (its own correlation with a safe
# fortnight), so a wallet's safety factor is a readable sum over all of them, and the user's priorities (30-day PnL,
# slope, steadiness) stay in it; the sign-consistent ridge dropped those as overlapping. Ridge is still fitted and
# tested on unseen weeks, for comparison on the Model tab.
METHOD = "corr"


def train(rows: list[dict], names: list[str], lam: float = 5.0) -> dict:
    """Walk-forward test both weightings and fit them on everything; METHOD is the one used."""
    wf = walk_forward(rows, names, lam)
    method = METHOD
    m = fit(rows, names, lam)
    m.update({"model": MODEL, "method": method, "walk_forward": wf, "trained_at": int(time.time()), "dates": len({r["t"] for r in rows}),
              "feature_version": FEATURE_VERSION})
    return m
