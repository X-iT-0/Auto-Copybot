"""The wallet rules (C1-C10) as pure functions over normalised wallet data.

Nothing here touches the network. `history.py` builds a `WalletHistory` from the API;
tests build one by hand.

Decisions behind the rules (approved 25 Nov 2026):
- Closed positions = Polymarket's CLOSED positions plus resolved-but-unredeemed ones (REDEEMABLE).
- C2: the wallet traded within the last 15 hours (was 24 h until the 25 Nov revision).
- C7a: every BUY fill in a closed position is at 65 cents or less (per fill, not the average).
- C7b: no SELL fill below 99.8 cents in a closed position, and no MERGE in its market.
  Redemptions are the 0 / 100-cent exits the rule allows.
- Wallet creation = earlier of the profile join date and the first activity.

Revision of 25 Nov 2026 (user's new conditions):
- C2 tightened to 15 hours.
- C9: a run of at least 3 consecutive trading days at some point, for every wallet; Old wallets
  also need at least 20 trading days in the last 30 days. A trading day is a UTC calendar day
  with at least one BUY or SELL fill (redemptions and merges are not trading).
- C10: at least 10 closed positions (CLOSED plus resolved-but-unredeemed). Replaces "no minimum".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

DAY = 86_400

# Thresholds, named as in the approved plan.
MIN_AGE_DAYS = 3
MAX_IDLE_SECONDS = 15 * 3600
MIN_WIN_RATE = 0.60
MAX_DRAWDOWN_USD = 6_000.0
MIN_PNL_PER_VOLUME = 0.10
MAX_BUY_PRICE = 0.65
MIN_SELL_PRICE = 0.998
MAX_LOSING_STREAK = 2
MIN_CONSECUTIVE_DAYS = 3
OLD_MIN_DAYS_IN_30 = 20
MIN_CLOSED_POSITIONS = 10

RULE_IDS = ("C1", "C2", "C3", "C4", "C5", "C6", "C7a", "C7b", "C8", "C9", "C10")
RULES_VERSION = 2  # bump when a rule changes, so the tracker re-checks wallets already on the board
RULE_LABELS = {
    "C1": "Created at least 3 days ago",
    "C2": "Traded in the last 15 hours",
    "C3": "Win rate at least 60%",
    "C4": "Max drawdown at most $6,000",
    "C5": "Realized PnL / volume at least 0.1",
    "C6": "Realized PnL above 0",
    "C7a": "Every buy at 65c or less",
    "C7b": "No sell below 99.8c, no merge",
    "C8": "No 3 losses in a row",
    "C9": "3 trading days in a row (Old: 20 of last 30)",
    "C10": "At least 10 closed positions",
}

Group = Literal["Fresh", "Middle", "Old"]


@dataclass(frozen=True)
class ClosedPosition:
    token_id: str
    condition_id: str
    close_ts: int  # epoch seconds; orders positions for drawdown and streaks
    pnl: float  # realized PnL in USD, including unredeemed resolution value
    avg_price: float  # average entry price
    title: str = ""
    outcome: str = ""
    redeemed: bool = True  # False for resolved-but-unredeemed (REDEEMABLE) positions


@dataclass(frozen=True)
class Fill:
    """One activity row that matters for C7: TRADE (BUY/SELL), MERGE or REDEEM."""

    ts: int
    kind: Literal["BUY", "SELL", "MERGE", "REDEEM"]
    condition_id: str
    token_id: str = ""  # empty for MERGE rows
    price: float = 0.0
    usdc: float = 0.0


@dataclass
class WalletHistory:
    wallet: str
    join_ts: int | None
    first_activity_ts: int | None
    last_activity_ts: int | None
    volume_usdc: float | None
    closed: list[ClosedPosition] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)


@dataclass
class RuleResult:
    rule: str
    passed: bool
    value: float | int | str | None
    detail: str = ""


@dataclass
class Evaluation:
    wallet: str
    evaluated_at: int
    results: dict[str, RuleResult]
    created_ts: int | None
    age_days: float | None
    group: Group | None
    complete: bool  # False when scoring stopped early at the first failed rule

    @property
    def qualifies(self) -> bool:
        return self.complete and all(r.passed for r in self.results.values())

    @property
    def failed(self) -> list[str]:
        return [k for k, r in self.results.items() if not r.passed]


# ---------------------------------------------------------------- metrics


def created_ts(h: WalletHistory) -> int | None:
    known = [t for t in (h.join_ts, h.first_activity_ts) if t]
    return min(known) if known else None


def ordered(closed: list[ClosedPosition]) -> list[ClosedPosition]:
    return sorted(closed, key=lambda p: (p.close_ts, p.token_id))


def win_rate(closed: list[ClosedPosition]) -> float | None:
    if not closed:
        return None
    return sum(1 for p in closed if p.pnl > 0) / len(closed)


def total_pnl(closed: list[ClosedPosition]) -> float:
    return sum(p.pnl for p in closed)


def pnl_curve(closed: list[ClosedPosition]) -> list[tuple[int, float]]:
    out, cum = [], 0.0
    for p in ordered(closed):
        cum += p.pnl
        out.append((p.close_ts, cum))
    return out


def max_drawdown(closed: list[ClosedPosition]) -> float:
    """Largest peak-to-trough fall of cumulative realized PnL, starting from 0."""
    peak = cum = dd = 0.0
    for p in ordered(closed):
        cum += p.pnl
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return dd


def longest_losing_streak(closed: list[ClosedPosition]) -> int:
    """Longest run of consecutive closed positions with PnL < 0. Break-even ends a run."""
    best = run = 0
    for p in ordered(closed):
        run = run + 1 if p.pnl < 0 else 0
        best = max(best, run)
    return best


def max_buy_price(closed: list[ClosedPosition], fills: list[Fill]) -> tuple[float | None, Fill | None]:
    tokens = {p.token_id for p in closed}
    buys = [f for f in fills if f.kind == "BUY" and f.token_id in tokens]
    if not buys:
        return None, None
    worst = max(buys, key=lambda f: f.price)
    return worst.price, worst


def early_exits(closed: list[ClosedPosition], fills: list[Fill]) -> list[Fill]:
    """SELL fills below 99.8c on a closed token, and MERGEs in a closed position's market."""
    tokens = {p.token_id for p in closed}
    conditions = {p.condition_id for p in closed}
    bad = []
    for f in fills:
        if f.kind == "SELL" and f.token_id in tokens and f.price < MIN_SELL_PRICE:
            bad.append(f)
        elif f.kind == "MERGE" and f.condition_id in conditions:
            bad.append(f)
    return bad


def avg_sell_price(closed: list[ClosedPosition], fills: list[Fill]) -> float:
    """Volume-weighted average exit price over SELL fills on closed tokens; 0 when none."""
    tokens = {p.token_id for p in closed}
    sells = [f for f in fills if f.kind == "SELL" and f.token_id in tokens]
    usdc = sum(f.usdc for f in sells)
    shares = sum(f.usdc / f.price for f in sells if f.price > 0)
    return usdc / shares if shares else 0.0


def trading_days(fills: list[Fill]) -> list[int]:
    """Sorted UTC day numbers (epoch // 86400) with at least one BUY or SELL fill."""
    return sorted({f.ts // DAY for f in fills if f.kind in ("BUY", "SELL")})


def longest_day_run(days: list[int]) -> int:
    best = run = 0
    prev = None
    for d in days:
        run = run + 1 if prev is not None and d == prev + 1 else 1
        best = max(best, run)
        prev = d
    return best


def days_in_last_30(days: list[int], now: int) -> int:
    """Trading days among the 30 UTC days ending today (today included)."""
    today = now // DAY
    return sum(1 for d in days if today - 30 < d <= today)


def age_group(age_days: float | None) -> Group | None:
    if age_days is None or age_days < MIN_AGE_DAYS:
        return None
    if age_days < 10:
        return "Fresh"
    if age_days <= 30:
        return "Middle"
    return "Old"


# ---------------------------------------------------------------- rules
# Grouped in the order the scorer can check them cheaply (see history.py).


def rules_profile(h: WalletHistory, now: int) -> dict[str, RuleResult]:
    """C1, C2: need only the profile and the first/last activity."""
    c = created_ts(h)
    age = (now - c) / DAY if c else None
    idle = now - h.last_activity_ts if h.last_activity_ts else None
    return {
        "C1": RuleResult("C1", age is not None and age >= MIN_AGE_DAYS, round(age, 2) if age is not None else None, "days since creation"),
        "C2": RuleResult("C2", idle is not None and idle <= MAX_IDLE_SECONDS, round(idle / 3600, 1) if idle is not None else None, "hours since last trade"),
    }


def rules_positions(h: WalletHistory) -> dict[str, RuleResult]:
    """C3, C4, C6, C8: need only the closed positions."""
    wr = win_rate(h.closed)
    dd = max_drawdown(h.closed)
    pnl = total_pnl(h.closed)
    streak = longest_losing_streak(h.closed)
    return {
        "C3": RuleResult("C3", wr is not None and wr >= MIN_WIN_RATE, round(wr, 4) if wr is not None else None, f"{len(h.closed)} closed positions"),
        "C4": RuleResult("C4", dd <= MAX_DRAWDOWN_USD, round(dd, 2), "USD"),
        "C6": RuleResult("C6", pnl > 0, round(pnl, 2), "USD"),
        "C8": RuleResult("C8", streak <= MAX_LOSING_STREAK, streak, "longest run of losing positions"),
    }


def rule_volume(h: WalletHistory) -> RuleResult:
    """C5: realized PnL over all-time traded volume (buys and sells, USD)."""
    pnl = total_pnl(h.closed)
    if not h.volume_usdc:
        return RuleResult("C5", False, None, "no volume")
    ratio = pnl / h.volume_usdc
    return RuleResult("C5", ratio >= MIN_PNL_PER_VOLUME, round(ratio, 4), f"volume ${h.volume_usdc:,.0f}")


def rule_closed_count(h: WalletHistory) -> RuleResult:
    """C10: at least 10 closed positions."""
    n = len(h.closed)
    return RuleResult("C10", n >= MIN_CLOSED_POSITIONS, n, "closed positions, including resolved but not redeemed")


def rule_trading_days(h: WalletHistory, now: int) -> RuleResult:
    """C9: a run of 3 consecutive trading days for every wallet; Old wallets also 20 of the last 30 days.

    Needs the full fill history (stage 4) and the wallet's age, so it runs after the first activity is known.
    """
    days = trading_days(h.fills)
    run = longest_day_run(days)
    c = created_ts(h)
    group = age_group((now - c) / DAY if c else None)
    ok = run >= MIN_CONSECUTIVE_DAYS
    detail = f"longest run {run} d"
    value: int | str = run
    if group == "Old":
        last30 = days_in_last_30(days, now)
        ok = ok and last30 >= OLD_MIN_DAYS_IN_30
        detail += f"; {last30} of the last 30 days (Old needs {OLD_MIN_DAYS_IN_30})"
        value = f"{run} in a row, {last30}/30"
    return RuleResult("C9", ok, value, detail)


def rules_fills(h: WalletHistory) -> dict[str, RuleResult]:
    """C7a, C7b: need the activity history."""
    price, worst = max_buy_price(h.closed, h.fills)
    exits = early_exits(h.closed, h.fills)
    first = exits[0] if exits else None
    return {
        "C7a": RuleResult(
            "C7a",
            price is None or price <= MAX_BUY_PRICE,
            price,
            f"highest buy {price:.3f} at {worst.ts}" if worst else "no buys found",
        ),
        "C7b": RuleResult(
            "C7b",
            not exits,
            round(avg_sell_price(h.closed, h.fills), 4),
            f"{len(exits)} early exits; first: {first.kind} at {first.price:.3f}" if first else "held to resolution",
        ),
    }


def evaluate(h: WalletHistory, now: int) -> Evaluation:
    """All rules on a fully loaded history."""
    results = {**rules_profile(h, now), **rules_positions(h), "C10": rule_closed_count(h), "C5": rule_volume(h), **rules_fills(h), "C9": rule_trading_days(h, now)}
    return finish(h, now, results, complete=True)


def finish(h: WalletHistory, now: int, results: dict[str, RuleResult], complete: bool) -> Evaluation:
    c = created_ts(h)
    age = (now - c) / DAY if c else None
    ordered_results = {k: results[k] for k in RULE_IDS if k in results}
    ok = complete and all(r.passed for r in ordered_results.values())
    return Evaluation(h.wallet, now, ordered_results, c, round(age, 2) if age is not None else None, age_group(age) if ok else None, complete)
