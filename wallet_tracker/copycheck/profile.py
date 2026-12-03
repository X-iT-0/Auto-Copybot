"""A wallet's copy profile on any date T: the measures the weighted copy score is built from (rule of 2 Dec 2026).

Only what was known before T counts: positions finished before T (resolved or sold out of) and buys placed before T.

Timeframes. A wallet 30+ days old is judged over 3, 7, 14 and 30 days and its whole history. A younger one keeps the five
timeframes, scaled to its age: 1/6, 1/3, 7/12 and 5/6 of it, and all of it (12 days old: 2, 4, 7, 10 and 12 days).

Per timeframe:
- realized PnL of the positions finished in it, and PnL / Vol: that PnL / the money those positions cost (the return on
  the money it put in: +10% = it made $10 for every $100 it bet);
- active days: days with a buy / days in the timeframe (5 of 7, 25 of 30).
Also PnL / Vol over its last 10, 25, 50 and 100 finished positions, for wallets that trade on few days.

Then:
- profit pattern: which timeframes made money (the five weight classes of the rule, see `profit_pattern`);
- PnL / Vol class: 10%+ or 5-10% over the first 3, 4 or all 5 timeframes (see `vol_class`);
- win rate: finished positions with PnL above $0 / finished positions;
- max drawdown, in typical bets: the deepest fall of its cumulative realized PnL from a peak / its median position cost
  (6 = it once lost six typical bets' worth before recovering);
- hedge share, 90 days: buy money in markets where it bought both outcomes / all its buy money;
- early exits that do not pay a copy, 90 days: positions sold before resolution at under 3c above the buy price (a copy
  pays 1c slippage each way and needs some profit) / finished positions;
- held to resolution, 90 days (rule of 2 Dec 2026): positions kept to the market's end with no sale or merge / finished
  positions, the same weighted by cost, and the realized PnL of the held ones and of the sold ones. A sale is the hard
  part to copy: the copier sells later and lower, worst on fast in-play markets. Also the median time from the first buy
  to the last sale of the sold positions, in hours (a scalper flips in minutes);
- losing streaks, 90 days: runs of 2, 3, 4 and 5+ losing positions in a row (by finish time), and the longest;
- evidence: z of bets held to resolution and money z (walkforward.Evidence), share of buy money at 95c+;
- pause: the latest pause of 3+ days without a buy that ended in the 14 days before T, in classes 3-7, 7-14, 14-30, 30+.
"""
from __future__ import annotations

import bisect
from collections import defaultdict

DAY = 86_400
LOW = 0.02  # "low profitability": PnL / Vol under 2%
LAST_N = (10, 25, 50, 100)
EXIT_MARGIN = 0.03  # a sale before resolution pays a copy only at 3c+ above the buy price
RECENT = 90 * DAY
PAUSE_CLASSES = ((30, "30+"), (14, "14-30"), (7, "7-14"), (3, "3-7"))
PAUSE_SEEN = 14 * DAY  # a pause counts while its return is under 14 days old


def windows(age_days: float) -> list[float]:
    """The five timeframes in days, the last one being the whole history."""
    if age_days >= 30:
        return [3, 7, 14, 30, max(age_days, 30)]
    a = max(age_days, 0.01)
    return [a / 6, a / 3, a * 7 / 12, a * 5 / 6, a]


def profit_pattern(pnl: list, ret: list) -> str:
    """The rule's weight classes from the PnL of the five timeframes (shortest first, the last = whole history):
    all: profitable in every timeframe (highest weight); dip: only the 3-day one lost (high); recovering: every recent
    timeframe profitable but the whole history low or lost (medium); fading: 3-14 days profitable, 30 days low or lost
    (low); none: lost in every timeframe (zero); mixed: any other pattern. "Low" = PnL / Vol under 2%."""
    up = [p is not None and p > 0 for p in pnl]
    low = [r is None or r < LOW for r in ret]
    if not any(up):
        return "none"
    if all(up[:3]) and (not up[3] or low[3]):
        return "fading"
    if all(up[:4]) and (not up[4] or low[4]):
        return "recovering"
    if all(up):
        return "all"
    if not up[0] and all(up[1:]):
        return "dip"
    return "mixed"


# the PnL / Vol classes, best first (the rule's order): 10%+ in all five timeframes, in 3-30 days, 5%+ in all five, ...
VOL_ORDER = [("10_5", 0.10, 5), ("10_4", 0.10, 4), ("5_5", 0.05, 5), ("10_3", 0.10, 3), ("5_4", 0.05, 4), ("5_3", 0.05, 3)]


def vol_class(ret: list) -> str:
    """The best PnL / Vol class the wallet meets: '10_5' = 10%+ in all five timeframes, '10_4' in the first four
    (3-30 days), '10_3' in the first three; '5_5', '5_4', '5_3' the same at 5%+; 'below' when none."""
    for name, level, span in VOL_ORDER:
        if all(r is not None and r >= level for r in ret[:span]):
            return name
    return "below"


def pause_class(days: float | None) -> str:
    if days is None:
        return "none"
    for lo, name in PAUSE_CLASSES:
        if days >= lo:
            return name
    return "none"


class Profile:
    """Built once per wallet; `at(T)` answers for any date with binary searches and short slices."""

    def __init__(self, pos: list[dict], markets: dict, buys: list[tuple], first_ts: int):
        """pos: history.timeline.positions(); buys: (ts, usd, price, condition_id, outcome) in time order."""
        fin = []
        for p in pos:
            c = p["close_ts"]
            if p["value"] is None or c is None:
                continue
            if p["settled"] == "market" and not (markets.get(p["cid"]) or (None,))[0]:
                continue  # resolved at an unknown time: never counted (as in walkforward.Evidence)
            bad_exit = False
            if p["shares"] > 0 and p["out_shares"] > 0.1 * p["shares"]:  # sold (or merged) before the end
                bad_exit = p["proceeds"] / p["out_shares"] - p["cost"] / p["shares"] < EXIT_MARGIN
            held = p["settled"] in ("market", "redeem") and p["out_shares"] <= 0.001 * p["shares"]
            hold_h = None if held or not p.get("last_exit") else max(p["last_exit"] - p["open_ts"], 0) / 3600
            fin.append((max(c, p["open_ts"]), p["pnl"], p["cost"], bad_exit, held, hold_h))
        fin.sort(key=lambda x: x[0])
        self.fin = fin
        self.ts = [x[0] for x in fin]
        cp, cc, cb = [0.0], [0.0], [0]
        eq = peak = dd = 0.0
        self.dd = [0.0]  # max drawdown of cumulative realized PnL up to each position
        for _, pnl, cost, bad, *_ in fin:
            cp.append(cp[-1] + pnl)
            cc.append(cc[-1] + cost)
            cb.append(cb[-1] + bad)
            eq += pnl
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
            self.dd.append(dd)
        self.cum_pnl, self.cum_cost, self.cum_bad = cp, cc, cb
        self.wins = [0]
        for x in fin:
            self.wins.append(self.wins[-1] + (x[1] > 0))
        self.buys = buys
        self.buy_ts = [b[0] for b in buys]
        self.buy_days = sorted({b[0] // DAY for b in buys})
        self.first_ts = first_ts

    def _sum(self, lo: int, hi: int) -> tuple[float, float]:
        """Realized PnL and cost of the positions finished in [lo, hi)."""
        i, j = bisect.bisect_left(self.ts, lo), bisect.bisect_left(self.ts, hi)
        return self.cum_pnl[j] - self.cum_pnl[i], self.cum_cost[j] - self.cum_cost[i]

    def _active(self, lo: int, hi: int) -> int:
        return bisect.bisect_left(self.buy_days, hi // DAY + (hi % DAY > 0)) - bisect.bisect_left(self.buy_days, lo // DAY)

    def at(self, T: int) -> dict:
        age = (T - self.first_ts) / DAY
        win = windows(age)
        pnl, ret, act = [], [], []
        for d in win:
            lo = T - int(d * DAY)
            p, c = self._sum(lo, T)
            pnl.append(round(p, 2) if c > 0 else None)
            ret.append(round(p / c, 4) if c > 0 else None)
            act.append(round(min(self._active(lo, T) / max(round(d), 1), 1.0), 3))
        n = bisect.bisect_left(self.ts, T)
        last_n = {}
        for k in LAST_N:
            if n >= k:
                c = self.cum_cost[n] - self.cum_cost[n - k]
                last_n[f"ret_last{k}"] = round((self.cum_pnl[n] - self.cum_pnl[n - k]) / c, 4) if c > 0 else None
            else:
                last_n[f"ret_last{k}"] = None
        costs = sorted(x[2] for x in self.fin[max(0, n - 500):n])  # median position cost, latest 500
        med = costs[len(costs) // 2] if costs else 0.0
        # losing streaks, 90 days
        i90 = bisect.bisect_left(self.ts, T - RECENT)
        runs = {2: 0, 3: 0, 4: 0, 5: 0}
        run = longest = 0
        for x in self.fin[i90:n] + [(0, 1.0, 0, False, False, None)]:  # the sentinel closes the last run
            if x[1] < 0:
                run += 1
                continue
            longest = max(longest, run)
            for k in (5, 4, 3, 2):
                if run >= k:
                    runs[k] += 1
                    break
            run = 0
        fin90 = n - i90
        # held to resolution, 90 days
        f90 = self.fin[i90:n]
        held_n = sum(x[4] for x in f90)
        cost90 = sum(x[2] for x in f90)
        held_cost = sum(x[2] for x in f90 if x[4])
        hours = sorted(x[5] for x in f90 if x[5] is not None)
        # hedge share, 90 days, from buys
        j0, j = bisect.bisect_left(self.buy_ts, T - RECENT), bisect.bisect_left(self.buy_ts, T)
        by_mkt: dict = defaultdict(lambda: defaultdict(float))
        for b in self.buys[j0:j]:
            by_mkt[b[3]][b[4]] += b[1]
        tot = sum(sum(m.values()) for m in by_mkt.values())
        hedged = sum(sum(m.values()) for m in by_mkt.values() if len(m) >= 2)
        # pause: the latest gap of 3+ days between buys whose ending buy is in the 14 days before T
        pause = None
        k = j - 1
        while k >= 1 and self.buy_ts[k] >= T - PAUSE_SEEN:
            gap = self.buy_ts[k] - self.buy_ts[k - 1]
            if gap >= 3 * DAY:
                pause = gap / DAY
                break
            k -= 1
        return {
            "win_days": [round(d, 2) for d in win], "pnl_w": pnl, "ret_w": ret, "active_w": act,
            "pattern": profit_pattern(pnl, ret), "vol_class": vol_class(ret),
            "win_rate": round(self.wins[n] / n, 4) if n else None,
            "dd_bets": round(self.dd[n] / med, 2) if med > 0 else None, "dd_usd": round(self.dd[n], 2),
            "hedge_90": round(hedged / tot, 4) if tot > 0 else None,
            "bad_exit_90": round((self.cum_bad[n] - self.cum_bad[i90]) / fin90, 4) if fin90 else None,
            "streak2": runs[2], "streak3": runs[3], "streak4": runs[4], "streak5": runs[5], "streak_max": longest,
            "hold_90": round(held_n / fin90, 4) if fin90 else None,
            "hold_money_90": round(held_cost / cost90, 4) if cost90 > 0 else None,
            "held_pnl_90": round(sum(x[1] for x in f90 if x[4]), 2), "sold_pnl_90": round(sum(x[1] for x in f90 if not x[4]), 2),
            "sold_hold_h_90": round(hours[len(hours) // 2], 2) if hours else None,
            "fin_90": fin90, "pause_days": None if pause is None else round(pause, 1), "pause_class": pause_class(pause),
            **last_n,
        }
