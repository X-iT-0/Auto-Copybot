"""The weighted copy score: a weight for every class of every measure, fitted on what copying actually earned.

Data: data/walkforward.db, every wallet picked on 11 past dates (and at buys ending a pause of 3+ days), each copied for
the next 14 days at $1,000 with stage-4 conditions; its copy profile on that date (profile.py) beside the result.

Fit: each measure is cut into classes (CLASSES); a ridge regression of the 14-day copy PnL (trimmed at the 2.5th and
97.5th percentile, so a few huge results do not set the weights) on the classes gives each class a weight in dollars.
Within a measure the worst class is set to 0 points, so a weight reads "this class adds $X per $1,000 copied for 14 days
over the worst one". A wallet's score = base + the points of its class in every measure = its expected 14-day copy PnL
per $1,000.

Checked honestly: each date's picks are scored with weights fitted on the other dates only (leave one date out); the
report gives the result of the top picks per date by that out-of-sample score, against the rule of 1 Dec 2026.

    python -m wallet_tracker weights     # fit -> data/copy_weights.json, print the weights and the check
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .profile import profit_pattern, vol_class

DAY = 86_400


def _cut(v, edges: list, names: list, missing: str = "n/a") -> str:
    if v is None:
        return missing
    for e, n in zip(edges, names):
        if v < e:
            return n
    return names[-1]


def _streak(p: dict) -> str:
    if p["streak5"] >= 2:
        return "5+ twice or more"
    if p["streak5"] == 1:
        return "5+ once"
    return {4: "4", 3: "3"}.get(p["streak_max"], "2 or less")


def _evidence(e: dict) -> str:
    z = max(e["z"] if e["z"] is not None else -99, e["money_z"] if e["money_z"] is not None else -99)
    return _cut(z, [3, 5, 10], ["z under 3", "z 3-5", "z 5-10", "z 10+"], "z under 3")


# measure -> (label, function of (evidence, profile) -> class, classes in display order)
CLASSES: dict[str, tuple] = {
    "pattern": ("Profit by timeframe", lambda e, p: profit_pattern(p["pnl_w"], p["ret_w"]), ["none", "mixed", "fading", "recovering", "dip", "all"]),
    "vol": ("PnL / Vol by timeframe", lambda e, p: vol_class(p["ret_w"]), ["below", "5_3", "5_4", "5_5", "10_3", "10_4", "10_5"]),
    "ret_last": ("PnL / Vol, last 25 positions", lambda e, p: _cut(p["ret_last25"], [0, 0.05, 0.10], ["under 0%", "0-5%", "5-10%", "10%+"]),
                 ["n/a", "under 0%", "0-5%", "5-10%", "10%+"]),
    "active": ("Active days (30d or scaled)", lambda e, p: _cut(p["active_w"][3], [0.25, 0.5, 0.75], ["under 25%", "25-50%", "50-75%", "75%+"]),
               ["under 25%", "25-50%", "50-75%", "75%+"]),
    "win_rate": ("Win rate", lambda e, p: _cut(p["win_rate"], [0.5, 0.6, 0.7, 0.8], ["under 50%", "50-60%", "60-70%", "70-80%", "80%+"]),
                 ["n/a", "under 50%", "50-60%", "60-70%", "70-80%", "80%+"]),
    "dd": ("Max drawdown, in typical bets", lambda e, p: _cut(p["dd_bets"], [3, 6, 12, 25], ["under 3", "3-6", "6-12", "12-25", "25+"]),
           ["n/a", "under 3", "3-6", "6-12", "12-25", "25+"]),
    "hedge": ("Hedge share, 90d", lambda e, p: _cut(p["hedge_90"], [0.05, 0.10, 0.25], ["under 5%", "5-10%", "10-25%", "25%+"]),
              ["n/a", "under 5%", "5-10%", "10-25%", "25%+"]),
    "exits": ("Early exits that don't pay a copy, 90d", lambda e, p: _cut(p["bad_exit_90"], [0.05, 0.15, 0.30], ["under 5%", "5-15%", "15-30%", "30%+"]),
              ["n/a", "under 5%", "5-15%", "15-30%", "30%+"]),
    "hold": ("Held to resolution, 90d", lambda e, p: _cut(p.get("hold_90"), [0.25, 0.5, 0.75, 0.9], ["under 25%", "25-50%", "50-75%", "75-90%", "90%+"]),
             ["n/a", "under 25%", "25-50%", "50-75%", "75-90%", "90%+"]),
    "streak": ("Losing streaks, 90d", lambda e, p: _streak(p), ["2 or less", "3", "4", "5+ once", "5+ twice or more"]),
    "evidence": ("Evidence (z)", lambda e, p: _evidence(e), ["z under 3", "z 3-5", "z 5-10", "z 10+"]),
    "sample": ("Finished positions", lambda e, p: _cut(e["finished"], [30, 100, 1000], ["under 30", "30-100", "100-1000", "1000+"]),
               ["under 30", "30-100", "100-1000", "1000+"]),
    "age": ("Age", lambda e, p: _cut(e["age_days"], [7, 14, 30, 90], ["under 7 days", "7-14 days", "14-30 days", "30-90 days", "90+ days"]),
            ["under 7 days", "7-14 days", "14-30 days", "30-90 days", "90+ days"]),
    "p95": ("Buy money at 95¢+", lambda e, p: _cut(e["share_95"], [0.05, 0.15, 0.5], ["under 5%", "5-15%", "15-50%", "50%+"], "under 5%"),
            ["under 5%", "5-15%", "15-50%", "50%+"]),
    "pause": ("Pause it just came back from", lambda e, p: p["pause_class"], ["none", "3-7", "7-14", "14-30", "30+"]),
}


def classes_of(e: dict, p: dict) -> dict[str, str]:
    return {m: f(e, p) for m, (_, f, _) in CLASSES.items()}


def _columns() -> list[tuple[str, str]]:
    return [(m, c) for m, (_, _, cs) in CLASSES.items() for c in cs]


def _matrix(rows: list[dict]):
    import numpy as np

    cols = _columns()
    ix = {mc: i for i, mc in enumerate(cols)}
    X = np.zeros((len(rows), len(cols)))
    for r, row in enumerate(rows):
        for m, c in row["classes"].items():
            X[r, ix[(m, c)]] = 1.0
    return X, cols


def load(data_dir: Path, db: str = "walkforward.db", target: str = "copy_pnl") -> list[dict]:
    """target: the result column fitted (copy_pnl; copy_pnl_stress = sales cost more; copy_pnl_hold = sales not followed)."""
    import sqlite3

    con = sqlite3.connect(f"file:{(data_dir / db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    out = []
    for r in con.execute("SELECT * FROM picks WHERE prof IS NOT NULL"):
        e = dict(r)
        p = json.loads(e.pop("prof"))
        out.append({"wallet": e["wallet"], "T": e["T"], "kind": e["kind"], "y": e[target], "e": e, "p": p,
                    "classes": classes_of(e, p)})
    return out


def _fold(T: int, dates: list[int]) -> int:
    """The decision date a pick belongs to (a resume pick: the latest date at or before it)."""
    import bisect

    return max(bisect.bisect_right(dates, T) - 1, 0)


def _ridge(X, y, alpha: float):
    import numpy as np

    mu = y.mean()
    A = X.T @ X + alpha * np.eye(X.shape[1])
    w = np.linalg.solve(A, X.T @ (y - mu))
    return mu, w


def fit(data_dir: Path, alphas=(10.0, 100.0, 1000.0, 10000.0), db: str = "walkforward.db", target: str = "copy_pnl") -> dict:
    import numpy as np

    data_dir = Path(data_dir)
    import sqlite3

    meta = dict(sqlite3.connect(f"file:{(data_dir / db).as_posix()}?mode=ro", uri=True).execute("SELECT key, value FROM meta"))
    dates = json.loads(meta["dates"])
    rows = load(data_dir, db, target)
    X, cols = _matrix(rows)
    y_raw = np.array([r["y"] for r in rows], dtype=float)
    lo, hi = np.percentile(y_raw, [2.5, 97.5])
    y = np.clip(y_raw, lo, hi)
    fold = np.array([_fold(r["T"], dates) for r in rows])

    # leave one date out: pick the ridge strength, and keep each pick's out-of-sample prediction
    best = None
    for a in alphas:
        pred = np.zeros(len(rows))
        for f in range(len(dates)):
            tr, te = fold != f, fold == f
            if te.sum() == 0:
                continue
            mu, w = _ridge(X[tr], y[tr], a)
            pred[te] = mu + X[te] @ w
        err = float(np.mean((pred - y) ** 2))
        if best is None or err < best[0]:
            best = (err, a, pred)
    _, alpha, oos = best
    mu, w = _ridge(X, y, alpha)

    # points: within each measure the worst class is 0
    weights: dict = {}
    base = mu
    for m, (label, _, cs) in CLASSES.items():
        vals = {c: float(w[cols.index((m, c))]) for c in cs}
        floor = min(vals.values())
        base += floor
        n = {c: int(sum(1 for r in rows if r["classes"][m] == c)) for c in cs}
        weights[m] = {"label": label, "points": {c: round(v - floor, 2) for c, v in vals.items()}, "n": n}
    return {"fitted_at": int(time.time()), "picks": len(rows), "alpha": alpha, "trim": [round(lo, 2), round(hi, 2)],
            "base": round(float(base), 2), "weights": weights, "dates": dates,
            "_oos": oos, "_rows": rows, "_y": y_raw, "_fold": fold}


def score(cls: dict[str, str], model: dict) -> float:
    """Expected 14-day copy PnL per $1,000: base + the points of the wallet's class in every measure."""
    return model["base"] + sum(model["weights"][m]["points"].get(c, 0.0) for m, c in cls.items() if m in model["weights"])


def check(model: dict, gate) -> dict:
    """Out-of-sample: per date, the picks passing `gate` ranked by the out-of-sample score; the mean result of the top
    25 and of every pick scoring at least each threshold, against the rule of 1 Dec 2026."""
    import numpy as np

    from .walkforward import status

    rows, oos, y, fold = model["_rows"], model["_oos"], model["_y"], model["_fold"]
    ok = np.array([gate(r["e"], r["p"]) for r in rows])
    old = np.array([status(r["e"]) == "copy" for r in rows])
    out: dict = {"old_rule": _summary(y[old], fold[old]), "all_picks": _summary(y, fold)}
    for t in (0, 25, 50, 75, 100, 150):
        sel = ok & (oos >= t)
        out[f"score {t}+"] = _summary(y[sel], fold[sel])
    top = np.zeros(len(rows), bool)
    for f in set(fold.tolist()):
        idx = np.where((fold == f) & ok)[0]
        top[idx[np.argsort(-oos[idx])][:25]] = True
    out["top 25 per date"] = _summary(y[top], fold[top])
    return out


def _summary(y, fold) -> dict:
    import numpy as np

    if len(y) == 0:
        return {"picks": 0}
    lo, hi = np.percentile(y, [2.5, 97.5]) if len(y) > 40 else (y.min(), y.max())
    per = [float(y[fold == f].mean()) for f in sorted(set(fold.tolist()))]
    return {"picks": int(len(y)), "mean": round(float(y.mean()), 1), "trimmed": round(float(np.clip(y, lo, hi).mean()), 1),
            "median": round(float(np.median(y)), 1), "profitable": round(float((y > 0).mean()), 3),
            "dates_positive": f"{sum(p > 0 for p in per)} of {len(per)}"}


def save(model: dict, data_dir: Path, extra: dict | None = None) -> Path:
    path = Path(data_dir) / "copy_weights.json"
    out = {k: v for k, v in model.items() if not k.startswith("_")}
    out.update(extra or {})
    path.write_text(json.dumps(out, indent=1), encoding="utf8")
    return path


def load_model(data_dir: Path) -> dict | None:
    path = Path(data_dir) / "copy_weights.json"
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else None
