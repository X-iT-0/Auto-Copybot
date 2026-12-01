"""Copy-trading check: would copying this wallet's recent buys, at my ratio, have made money safely?

Stage 1 (store.copy_due, SQL on stored metrics, no API calls) keeps wallets worth a deep look:
traded in the last 2 days, all-time PnL above 0, average bet big enough to copy at the ratio,
and not an obvious bot (at most 200 trades a day over the wallet's life).

Stage 2 (this module, about 3-6 calls per wallet, repeated daily):
1. user-stats            -> share of PnL from maker/taker rebates (market-maker signal)
2. activity, last 90 days -> every fill: time, side, price, dollars, shares, market, outcome; merges/splits
3. Gamma markets          -> resolution time and winning outcome of each market (resolved ones cached)
Fills become positions (one wallet holding one outcome), positions are replayed as a copier would
trade them (dollars / ratio, $1 minimum order, entry + slippage, exit - slippage), and every check
of the plan is evaluated. A wallet is a target when no check fails; checks without enough data are
"n/a" and do not count as failures.

Conventions:
- Positions belong to a window by ENTRY time (first buy). Positions whose first fill in the 90 days is
  a sell started earlier and are left out (incomplete history).
- A position is finished when its market has resolved, or when the wallet sold (almost) all of it.
  Unfinished positions count toward sizing, price and hedging checks but not toward results.
- Losing streaks run in entry order (what a copier lives through); the copy equity curve and its
  drawdown run in finish order (when money actually comes back).
"""

from __future__ import annotations

import bisect
import json
import math
import statistics
import threading
import time
from dataclasses import dataclass, field

from ..polymarket.client import ApiError, Client

DAY = 86_400
WINDOW, SHORT, LONG = 30 * DAY, 10 * DAY, 90 * DAY
MAX_ACTIVITY_PAGES = 20  # 20,000 fills in 90 days = 222 a day, far past the bot limit
CHECK_VERSION = 3  # bump when a definition changes; stored checks are then redone (2: n/a only with enough data, 3: capital check)

DEFAULT_SETTINGS: dict[str, float] = {"ratio": 30.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}
SETTING_LIMITS: dict[str, tuple[float, float]] = {"ratio": (1, 10_000), "min_order": (0.01, 1000), "slippage": (0, 0.2), "bankroll": (1, 1e9)}


def settings_key(s: dict) -> str:
    return f"v{CHECK_VERSION}:" + json.dumps({k: float(s[k]) for k in sorted(DEFAULT_SETTINGS)}, sort_keys=True)


# ------------------------------------------------------------------ data


@dataclass
class Fill:
    ts: int
    side: str  # BUY | SELL
    price: float
    usdc: float
    shares: float
    token: str
    cid: str
    outcome: int


@dataclass
class Market:
    cid: str
    closed: bool
    closed_ts: int | None
    prices: list[float]  # payout per share of each outcome once resolved
    neg_risk_id: str | None


@dataclass
class Position:
    token: str
    cid: str
    outcome: int
    fills: list[Fill] = field(default_factory=list)
    # filled in by build()
    entry_ts: int = 0
    cost: float = 0.0  # dollars the wallet paid in
    bought: float = 0.0  # shares bought
    proceeds: float = 0.0  # dollars from sells
    held: float = 0.0  # shares still held after the last fill
    avg_entry: float = 0.0
    finished_ts: int | None = None
    pnl: float | None = None  # wallet's result once finished
    early_exit: bool = False  # sold any shares before the market resolved
    partial_exit: bool = False  # ...and kept some to the end
    averaged_down: bool = False  # bought again at least 3c below its running average entry
    copy_cost: float = 0.0
    copy_pnl: float | None = None
    copy_skipped: float = 0.0  # wallet dollars whose copy would be under the minimum order

    @property
    def won(self) -> bool:
        return (self.pnl or 0) > 0


def fills_from_activity(rows: list[dict]) -> tuple[list[Fill], int]:
    """Trade fills, oldest first, and the number of merge/split/convert rows (market-maker signal)."""
    fills, pairs = [], 0
    for r in rows:
        t = r.get("type")
        if t in ("MERGE", "SPLIT", "CONVERT"):
            pairs += 1
        elif t == "TRADE" and r.get("side") in ("BUY", "SELL") and r.get("token_id"):
            fills.append(Fill(int(r["timestamp"]), r["side"], float(r.get("price") or 0), float(r.get("usdc_size") or 0),
                              float(r.get("size") or 0), str(r["token_id"]), r.get("condition_id") or "", int(r.get("outcome_index") or 0)))
    fills.sort(key=lambda f: f.ts)
    return fills, pairs


def market_from_gamma(m: dict) -> Market | None:
    cid = m.get("conditionId")
    if not cid:
        return None
    try:
        prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
    except (ValueError, TypeError):
        prices = []
    closed_ts = None
    if m.get("closedTime"):
        closed_ts = _parse_ts(m["closedTime"])
    resolved = bool(m.get("closed")) and bool(prices) and all(p in (0.0, 0.5, 1.0) for p in prices)
    return Market(cid, resolved, closed_ts if resolved else None, prices, m.get("negRiskMarketID") if m.get("negRisk") else None)


def market_from_clob(m: dict, seen_at: int) -> Market | None:
    """A market from the CLOB API. It has no resolution time, so a resolved market gets the time we first saw it
    resolved (`seen_at`): never earlier than the truth, so features at a past date cannot see it early."""
    cid = m.get("condition_id")
    toks = m.get("tokens") or []
    if not cid or not toks:
        return None
    if any(t.get("winner") for t in toks):
        prices = [1.0 if t.get("winner") else 0.0 for t in toks]
    else:
        prices = [float(t.get("price") or 0) for t in toks]
    resolved = bool(m.get("closed")) and (any(t.get("winner") for t in toks) or all(p == 0.5 for p in prices))
    return Market(cid, resolved, seen_at if resolved else None, prices, (m.get("neg_risk_market_id") or None) if m.get("neg_risk") else None)


def _parse_ts(s: str) -> int | None:
    from datetime import datetime

    s = s.strip().replace(" ", "T").replace("Z", "+00:00")
    if s.endswith("+00"):
        s += ":00"
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None


class MarketCache:
    """condition id -> Market. Resolved markets never change and are kept in the store; open ones for 1 hour."""

    OPEN_TTL = 3600
    GAMMA_PAUSE = 900  # after a 403 from Gamma, ask the CLOB API instead for this long

    def __init__(self, store=None):
        self.gamma_off_until = 0.0
        self.store = store
        self.resolved: dict[str, Market] = {}
        self.open: dict[str, tuple[float, Market]] = {}
        self.lock = threading.Lock()

    def get(self, client: Client, cids: list[str]) -> dict[str, Market]:
        now = time.time()
        out: dict[str, Market] = {}
        with self.lock:
            for c in cids:
                hit = self.open.get(c)
                if c in self.resolved:
                    out[c] = self.resolved[c]
                elif hit and now - hit[0] < self.OPEN_TTL:
                    out[c] = hit[1]
        missing = [c for c in cids if c not in out]
        if missing and self.store is not None:
            stored = self.store.markets(missing)
            out |= stored
            with self.lock:
                self.resolved |= stored
            missing = [c for c in missing if c not in stored]
        fetched: list[Market] = []
        if now >= self.gamma_off_until:
            try:
                for closed in (True, False):  # Gamma returns resolved markets only when asked for closed=true
                    for i in range(0, len(missing), 25):
                        for raw in client.gamma_markets(missing[i : i + 25], closed=closed):
                            if (m := market_from_gamma(raw)) and m.cid not in out:
                                out[m.cid] = m
                                fetched.append(m)
                    missing = [c for c in missing if c not in out]
            except ApiError as e:
                if " 403 " not in f" {e} ":
                    raise
                self.gamma_off_until = now + self.GAMMA_PAUSE  # Gamma refuses this IP (27 Nov 2026): use the CLOB API for a while
        if missing and now < self.gamma_off_until:
            for c in missing:
                try:
                    raw = client.clob_market(c)
                except ApiError as e:
                    if " 404 " in f" {e} ":
                        continue  # unknown to the CLOB API: left as not known, like a market Gamma does not return
                    raise
                if (m := market_from_clob(raw, int(now))) and m.cid not in out:
                    out[m.cid] = m
                    fetched.append(m)
            missing = [c for c in missing if c not in out]
        done = [m for m in fetched if m.closed]
        with self.lock:
            self.resolved |= {m.cid: m for m in done}
            self.open |= {m.cid: (now, m) for m in fetched if not m.closed}
        if done and self.store is not None:
            self.store.save_markets(done)
        return out


# ------------------------------------------------------------------ positions and the copy replay


def build_positions(fills: list[Fill], markets: dict[str, Market], s: dict) -> list[Position]:
    by_token: dict[str, Position] = {}
    for f in fills:
        p = by_token.get(f.token)
        if p is None:
            if f.side != "BUY":
                continue  # first fill seen is a sell: the position started before the window
            p = by_token[f.token] = Position(f.token, f.cid, f.outcome)
        p.fills.append(f)
    out = []
    for p in by_token.values():
        replay(p, markets.get(p.cid), s)
        out.append(p)
    out.sort(key=lambda p: p.entry_ts)
    return out


def replay(p: Position, market: Market | None, s: dict) -> None:
    """The wallet's own result and a copier's result for one position."""
    ratio, min_order, slip = s["ratio"], s["min_order"], s["slippage"]
    resolved_ts = market.closed_ts if market and market.closed else None
    payout = market.prices[p.outcome] if market and market.closed and p.outcome < len(market.prices) else None
    p.entry_ts = p.fills[0].ts
    held = c_shares = c_proceeds = 0.0
    last_sell = None
    for f in p.fills:
        if resolved_ts and f.ts > resolved_ts:
            continue  # after resolution only redemption remains; payout covers it
        if f.side == "BUY":
            if p.bought and f.price <= p.avg_entry - 0.03 and f.usdc >= 1:
                p.averaged_down = True
            p.cost += f.usdc
            p.bought += f.shares
            held += f.shares
            p.avg_entry = p.cost / p.bought if p.bought else 0.0
            amount = f.usdc / ratio
            if amount < min_order:
                p.copy_skipped += f.usdc
            else:
                c_shares += amount / min(max(f.price + slip, 0.01), 0.99)
                p.copy_cost += amount
        else:
            frac = min(1.0, f.shares / held) if held > 0 else 1.0
            held = max(0.0, held - f.shares)
            p.proceeds += f.usdc
            sold = c_shares * frac
            c_proceeds += sold * max(f.price - slip, 0.01)
            c_shares -= sold
            p.early_exit = True
            last_sell = f.ts
    p.held = held
    exited = p.bought > 0 and held <= 0.01 * p.bought
    p.partial_exit = p.early_exit and not exited
    if payout is not None:
        p.finished_ts = max(resolved_ts or 0, p.entry_ts)
        p.pnl = p.proceeds + held * payout - p.cost
        p.copy_pnl = c_proceeds + c_shares * payout - p.copy_cost
    elif exited:
        p.finished_ts = last_sell
        p.pnl = p.proceeds - p.cost
        p.copy_pnl = c_proceeds - p.copy_cost


# ------------------------------------------------------------------ statistics helpers


def pctl(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def wilson_lower(wins: int, n: int, z: float = 1.96) -> float | None:
    if n == 0:
        return None
    p = wins / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def loss_streaks(ps: list[Position]) -> list[list[Position]]:
    """Runs of consecutive losing positions, entry order. Break-even ends a run."""
    runs, cur = [], []
    for p in ps:
        if (p.pnl or 0) < 0:
            cur.append(p)
        else:
            if cur:
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def drawdown(values: list[float]) -> float:
    peak = cum = dd = 0.0
    for v in values:
        cum += v
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return dd


def peak_exposure(ps: list[Position], now: int) -> float:
    """Largest sum of copy dollars in positions open at the same time (entry to finish; unfinished ones to now)."""
    events = []
    for p in ps:
        if p.copy_cost > 0:
            events += [(p.entry_ts, p.copy_cost), (p.finished_ts or now, -p.copy_cost)]
    peak = cur = 0.0
    for _, d in sorted(events, key=lambda e: (e[0], e[1])):  # at equal times, release before adding
        cur += d
        peak = max(peak, cur)
    return peak


def cv(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = statistics.fmean(xs)
    return statistics.pstdev(xs) / m if m > 0 else None


# ------------------------------------------------------------------ checks


@dataclass
class Check:
    id: str
    group: str
    label: str
    value: float | None
    shown: str  # value as text
    rule: str  # pass condition as text
    passed: bool | None  # None = not enough data


def _chk(out: list, id, group, label, value, shown, rule, ok):
    out.append(Check(id, group, label, value, shown if value is not None else "—", rule, None if value is None or ok is None else bool(ok)))


def _pct(x):
    return f"{x * 100:.1f}%"


def _usd(x):
    return f"${x:,.2f}" if abs(x) < 1000 else f"${x:,.0f}"


def hedged(picks: set) -> bool:
    """Outcomes bought within one market or neg-risk event, as (condition id, outcome) pairs: both sides of a market,
    or YES on several markets of one event, is a hedge."""
    cids = {cid for cid, _ in picks}
    both_sides = any(len({o for cid2, o in picks if cid2 == cid}) > 1 for cid in cids)
    several_yes = sum(1 for _, o in picks if o == 0) > 1 and len(cids) > 1
    return both_sides or several_yes


def hedge_units(ps: list[Position], markets: dict[str, Market]) -> dict[str, set]:
    """market, or neg-risk event -> the (market, outcome) pairs bought in it"""
    units: dict[str, set] = {}
    for p in ps:
        m = markets.get(p.cid)
        key = (m.neg_risk_id if m and m.neg_risk_id else None) or p.cid
        units.setdefault(key, set()).add((p.cid, p.outcome))
    return units


def evaluate(wallet: str, fills: list[Fill], pairs: int, stats: dict | None, markets: dict[str, Market], s: dict, now: int, truncated: bool = False,
             positions: list[Position] | None = None) -> dict:
    """Every check for one wallet. Returns the report stored and served to the UI.
    `positions` may be passed when the caller already built them from these fills with these settings."""
    ratio, min_order, slip, bank = s["ratio"], s["min_order"], s["slippage"], s["bankroll"]
    if positions is None:
        positions = build_positions(fills, markets, s)
    t30, t10 = now - WINDOW, now - SHORT
    p30 = [p for p in positions if p.entry_ts >= t30]
    d30 = [p for p in p30 if p.pnl is not None]
    d10 = [p for p in d30 if p.entry_ts >= t10]
    d90 = [p for p in positions if p.pnl is not None]
    buys30 = [f for f in fills if f.side == "BUY" and f.ts >= t30]
    trades30 = [f for f in fills if f.ts >= t30]
    buy_usd30 = sum(f.usdc for f in buys30)
    c: list[Check] = []

    # A. a wallet you can copy
    days_active = len({time.strftime("%Y-%m-%d", time.gmtime(f.ts)) for f in buys30})
    _chk(c, "active_days", "Copyable", "Active days (buys) in last 30", days_active, f"{days_active} days", "≥ 20 days", days_active >= 20)
    last_buy = max((f.ts for f in fills if f.side == "BUY"), default=None)
    age_h = (now - last_buy) / 3600 if last_buy else None
    _chk(c, "last_buy", "Copyable", "Last buy", age_h, f"{age_h:.0f} h ago" if age_h is not None else "", "≤ 48 h ago", age_h is not None and age_h <= 48)
    fpd = len(trades30) / 30
    _chk(c, "fills_per_day", "Copyable", "Fills per day (bot check)", fpd, f"{fpd:.1f}", "≤ 100" + (" (history cut at 20,000 fills)" if truncated else ""), fpd <= 100 and not truncated)
    pnl_block = (stats or {}).get("all_time_pnl") or {}
    rebates = float(pnl_block.get("maker_rebate") or 0) + float(pnl_block.get("taker_rebate") or 0)
    realized = float(pnl_block.get("realized_pnl") or 0)
    reb_share = rebates / (abs(realized) + rebates) if (abs(realized) + rebates) > 0 else 0.0
    _chk(c, "rebates", "Copyable", "PnL from maker/taker rebates", reb_share, _pct(reb_share), "< 10% (market makers live on rebates)", reb_share < 0.10)
    _chk(c, "pairs", "Copyable", "Merges / splits / converts in 90 days", pairs, str(pairs), "none", pairs == 0)
    _chk(c, "sample", "Copyable", "Finished positions entered in last 30 days", len(d30), str(len(d30)), "≥ 30", len(d30) >= 30)

    # B. sizing at 1:n
    costs = [p.cost for p in p30 if p.cost > 0]
    p10, p90, med = pctl(costs, 0.10), pctl(costs, 0.90), pctl(costs, 0.5)
    _chk(c, "smallest", "Sizing", f"10th-percentile position ÷ {ratio:g}", p10 / ratio if p10 else None, _usd(p10 / ratio) if p10 else "", f"≥ {_usd(min_order)}", p10 and p10 / ratio >= min_order)
    spread = p90 / p10 if p10 and p90 else None
    _chk(c, "spread", "Sizing", "Size range (90th ÷ 10th percentile)", spread, f"{spread:.1f}×" if spread else "", "≤ 10×", spread is not None and spread <= 10)
    skipped = sum(p.copy_skipped for p in p30)
    sk = skipped / buy_usd30 if buy_usd30 else None
    _chk(c, "skipped", "Sizing", f"Buy dollars too small to copy (< {_usd(min_order)})", sk, _pct(sk) if sk is not None else "", "≤ 10%", sk is not None and sk <= 0.10)

    # C. entry price
    entries = [p.avg_entry for p in p30 if p.bought > 0]
    max_entry = max(entries, default=None)
    _chk(c, "max_entry", "Entry price", "Highest average entry of a position", max_entry, f"{max_entry * 100:.0f}¢" if max_entry is not None else "", "≤ 80¢", max_entry is not None and max_entry <= 0.80)
    hi = sum(f.usdc for f in buys30 if f.price > 0.70) / buy_usd30 if buy_usd30 else None
    _chk(c, "above_70", "Entry price", "Buy dollars above 70¢", hi, _pct(hi) if hi is not None else "", "≤ 10%", hi is not None and hi <= 0.10)
    avg_entry = sum(f.price * f.usdc for f in buys30) / buy_usd30 if buy_usd30 else None
    _chk(c, "avg_entry", "Entry price", "Average entry (dollar-weighted)", avg_entry, f"{avg_entry * 100:.1f}¢" if avg_entry is not None else "", "40–65¢", avg_entry is not None and 0.40 <= avg_entry <= 0.65)

    # D. results after slippage
    wins30 = sum(p.won for p in d30)
    wr30 = wins30 / len(d30) if d30 else None
    edge = wr30 - (avg_entry + slip) if wr30 is not None and avg_entry is not None else None
    _chk(c, "edge", "Results", f"Copy edge: win rate − (entry + {slip * 100:.0f}¢)", edge, f"{edge * 100:+.1f} pts" if edge is not None else "", "≥ +5 pts", edge is not None and edge >= 0.05)
    wl = wilson_lower(wins30, len(d30))
    _chk(c, "win_rate", "Results", f"Win rate 30d, sample-adjusted ({_pct(wr30) if wr30 is not None else '—'} raw)", wl, _pct(wl) if wl is not None else "", "lower bound ≥ 55%", wl is not None and wl >= 0.55)
    wr10 = sum(p.won for p in d10) / len(d10) if d10 else None
    trend = wr10 - wr30 if wr10 is not None and wr30 is not None and len(d10) >= 10 else None
    _chk(c, "trend", "Results", f"Win rate 10d vs 30d ({_pct(wr10) if wr10 is not None else '—'} vs {_pct(wr30) if wr30 is not None else '—'})", trend, f"{trend * 100:+.1f} pts" if trend is not None else "", "not more than 10 pts lower (needs 10 positions in 10d)", trend is not None and trend >= -0.10)
    copy30 = sum(p.copy_pnl or 0 for p in d30)
    _chk(c, "copy_pnl", "Results", "Your simulated copy PnL, 30d", copy30 if d30 else None, _usd(copy30), "> $0", copy30 > 0)
    blocks = [sum(p.copy_pnl or 0 for p in d30 if t30 + i * SHORT <= p.entry_ts < t30 + (i + 1) * SHORT) for i in range(3)]
    good = sum(b > 0 for b in blocks)
    _chk(c, "blocks", "Results", "10-day blocks with copy profit", good if d30 else None, f"{good} of 3 ({', '.join(_usd(b) for b in blocks)})", "≥ 2 of 3", good >= 2)

    # E. survivable losses
    runs30, runs90 = loss_streaks(d30), loss_streaks(d90)
    st30 = max((len(r) for r in runs30), default=0)
    st90 = max((len(r) for r in runs90), default=0)
    _chk(c, "streak30", "Losses", "Longest losing streak, 30d (entry order)", st30 if d30 else None, str(st30), "≤ 4", st30 <= 4)
    _chk(c, "streak90", "Losses", "Longest losing streak, 90d", st90 if d90 else None, str(st90), "≤ 5", st90 <= 5)
    worst = max((-sum(p.copy_pnl or 0 for p in r) for r in runs30), default=0.0)
    _chk(c, "streak_usd", "Losses", "Your money lost in the worst streak, 30d", worst if d30 else None, f"{_usd(worst)} ({_pct(worst / bank)} of bankroll)", f"≤ 25% of {_usd(bank)}", worst <= 0.25 * bank)
    curve = [p.copy_pnl or 0 for p in sorted(d30, key=lambda p: p.finished_ts or 0)]
    mdd = drawdown(curve)
    _chk(c, "mdd", "Losses", "Your copy max drawdown, 30d", mdd if d30 else None, f"{_usd(mdd)} ({_pct(mdd / bank)} of bankroll)", f"≤ 20% of {_usd(bank)}", mdd <= 0.20 * bank)
    capital = peak_exposure(p30, now)
    _chk(c, "capital", "Losses", "Most money tied up in open copies at once, 30d", capital if p30 else None,
         f"{_usd(capital)} ({_pct(capital / bank)} of bankroll)", f"≤ {_usd(bank)} (you cannot copy what you cannot fund)", capital <= bank)
    rec = copy30 / mdd if mdd > 0 else (math.inf if copy30 > 0 else 0.0)
    _chk(c, "recovery", "Losses", "Copy PnL ÷ max drawdown, 30d", rec if d30 else None, "no drawdown" if rec == math.inf else f"{rec:.2f}", "≥ 2", rec >= 2)

    # F. clean, one-directional trading
    units = hedge_units(p30, markets)
    hedge = sum(hedged(v) for v in units.values()) / len(units) if units else None
    _chk(c, "hedging", "Clean trading", "Markets/events with both sides or several outcomes bought", hedge, _pct(hedge) if hedge is not None else "", "≤ 5%", hedge is not None and hedge <= 0.05)
    exits = sum(p.early_exit for p in p30) / len(p30) if p30 else None
    _chk(c, "early_exit", "Clean trading", "Positions sold before the market resolved", exits, _pct(exits) if exits is not None else "", "≤ 15%", exits is not None and exits <= 0.15)
    partial = sum(p.partial_exit for p in p30) / len(p30) if p30 else None
    _chk(c, "partial_exit", "Clean trading", "Positions partly sold, rest kept", partial, _pct(partial) if partial is not None else "", "≤ 10%", partial is not None and partial <= 0.10)

    # G. composure (greed signals)
    size_cv = cv(costs)
    _chk(c, "size_cv", "Composure", "Bet size variation (coefficient of variation)", size_cv, f"{size_cv:.2f}" if size_cv is not None else "", "≤ 1.0", size_cv is not None and size_cv <= 1.0)
    after: dict[bool, list[float]] = {True: [], False: []}
    entry_times = [p.entry_ts for p in positions]  # positions are in entry order
    for q in d90:
        i = bisect.bisect_right(entry_times, q.finished_ts or 0)
        if i < len(positions) and (q.pnl or 0) != 0:
            after[q.won].append(positions[i].cost)
    chase = statistics.median(after[False]) / statistics.median(after[True]) if len(after[False]) >= 5 and len(after[True]) >= 5 and statistics.median(after[True]) > 0 else None
    _chk(c, "chasing", "Composure", "Next bet after a loss ÷ after a win (median size)", chase, f"{chase:.2f}×" if chase is not None else "", "≤ 1.3× (needs 5 of each)", chase is not None and chase <= 1.3)
    buy_ts = [f.ts for f in fills if f.side == "BUY"]  # fills are in time order

    def burst(ps):
        return [bisect.bisect_right(buy_ts, q.finished_ts + 3600) - bisect.bisect_right(buy_ts, q.finished_ts) for q in ps if q.finished_ts]
    after_loss, after_win = burst([q for q in d90 if (q.pnl or 0) < 0]), burst([q for q in d90 if (q.pnl or 0) > 0])
    revenge = (statistics.fmean(after_loss) + 0.25) / (statistics.fmean(after_win) + 0.25) if len(after_loss) >= 5 and len(after_win) >= 5 else None
    _chk(c, "revenge", "Composure", "Buys in the hour after a loss ÷ after a win", revenge, f"{revenge:.2f}×" if revenge is not None else "", "≤ 1.5× (needs 5 of each)", revenge is not None and revenge <= 1.5)
    avg_down = sum(p.averaged_down for p in p30) / len(p30) if p30 else None
    _chk(c, "avg_down", "Composure", "Positions averaged down (rebought ≥ 3¢ lower)", avg_down, _pct(avg_down) if avg_down is not None else "", "≤ 10%", avg_down is not None and avg_down <= 0.10)
    allin = max(costs) / med if costs and med else None
    _chk(c, "all_in", "Composure", "Largest position ÷ median position", allin, f"{allin:.1f}×" if allin is not None else "", "≤ 5×", allin is not None and allin <= 5)
    lotto = sum(f.usdc for f in buys30 if f.price < 0.10) / buy_usd30 if buy_usd30 else None
    _chk(c, "lottery", "Composure", "Buy dollars below 10¢ (lottery tickets)", lotto, _pct(lotto) if lotto is not None else "", "≤ 5%", lotto is not None and lotto <= 0.05)
    daily: dict[str, float] = {}
    for f in buys30:
        d = time.strftime("%Y-%m-%d", time.gmtime(f.ts))
        daily[d] = daily.get(d, 0) + f.usdc
    pace = cv(list(daily.values())) if len(daily) >= 5 else None
    _chk(c, "pace", "Composure", "Day-to-day variation of money put in", pace, f"{pace:.2f}" if pace is not None else "", "≤ 1.5 (needs 5 active days)", pace is not None and pace <= 1.5)

    # "n/a" means a small-sample check could not be judged on an otherwise solid record. Without the minimum
    # sample there is no record to judge, so every check that could not be evaluated counts as failed;
    # otherwise a wallet with no trades would look closer to a target than one with real, imperfect results.
    if not next(x for x in c if x.id == "sample").passed:
        for x in c:
            if x.passed is None:
                x.passed, x.shown = False, "no data" if x.value is None else x.shown
    failed = sum(x.passed is False for x in c)
    na = sum(x.passed is None for x in c)
    score = copy30 / max(mdd, 0.02 * bank) if d30 else None
    summary = {
        "failed": failed, "na": na, "total": len(c), "score": round(score, 3) if score is not None else None,
        "copy_pnl": round(copy30, 2) if d30 else None, "copy_mdd": round(mdd, 2) if d30 else None,
        "win_rate": wr30, "win_rate_10": wr10, "edge": edge, "avg_entry": avg_entry, "max_entry": max_entry,
        "streak": st30 if d30 else None, "active_days": days_active, "positions": len(d30), "open_positions": len(p30) - len(d30),
        "size_p10": p10, "size_p90": p90, "copy_cost": round(sum(p.copy_cost for p in p30), 2), "capital": round(capital, 2),
    }
    return {"wallet": wallet, "checked_at": now, "settings": dict(s), "summary": summary, "checks": [vars(x) for x in c], "truncated": truncated}


def check_wallet(client: Client, wallet: str, markets: MarketCache, s: dict, now: int | None = None) -> dict:
    now = int(now or time.time())
    rows: list[dict] = []
    truncated = False
    for n, page in enumerate(client.pages("activity", user=wallet, start=now - LONG), 1):
        rows += page
        if n >= MAX_ACTIVITY_PAGES:
            truncated = True
            break
    fills, pairs = fills_from_activity(rows)
    cids = list(dict.fromkeys(f.cid for f in fills if f.cid))
    mk = markets.get(client, cids)
    stats = client.user_stats(wallet)
    return evaluate(wallet, fills, pairs, stats, mk, s, now, truncated)
