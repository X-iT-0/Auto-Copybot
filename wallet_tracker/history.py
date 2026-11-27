"""Load a wallet from the API into a `WalletHistory` and score it.

Order of work, cheapest first, so most wallets are rejected in a few calls
(Phase 1: only 1 of 25 sampled wallets kept every buy at or below 65 cents):

1. profile + first/last activity   -> C1, C2                 (1-3 calls)
2. closed and redeemable positions -> C3, C4, C6, C8, C10, and an early C7a reject:
                                      an average entry above 65c means some fill was above 65c
3. user volume                     -> C5                     (1 call)
4. activity (TRADE, MERGE, REDEEM) -> C7a, C7b; stops at the first bad fill
5. with the whole history loaded   -> C9 (trading days), and the exact creation date

With `early_exit=True` scoring stops at the first stage with a failed rule; the
evaluation then holds only the rules checked so far and `complete=False`.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from . import rules
from .api import Client
from .rules import ClosedPosition, Evaluation, Fill, RuleResult, WalletHistory


def _date_ts(s: str | None) -> int:
    if not s:
        return 0
    try:
        return int(datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return 0


def position_from_row(r: dict, now: int | None = None) -> ClosedPosition:
    """CLOSED rows carry realized PnL; REDEEMABLE rows carry the settled loss/win as unrealized, so use total_pnl.

    Close time of a REDEEMABLE row: the market resolved after the wallet's last trade, and its
    scheduled end date is the best public proxy, unless that date is still in the future (the
    market resolved early), when the last trade is used. Never later than `now`.
    """
    now = int(now or time.time())
    redeemable = r.get("status") != "CLOSED"
    pnl = r["total_pnl"] if redeemable else r["realized_pnl"]
    close = r.get("last_event_at") or 0
    if redeemable:
        end = _date_ts(r.get("end_date"))
        if end <= now:
            close = max(close, end)
    return ClosedPosition(
        token_id=r["token_id"],
        condition_id=r["condition_id"],
        close_ts=int(close),
        pnl=float(pnl),
        avg_price=float(r.get("avg_price") or 0),
        title=r.get("title", ""),
        outcome=r.get("outcome", ""),
        redeemed=not redeemable,
    )


def fill_from_row(r: dict) -> Fill | None:
    t = r.get("type")
    if t == "TRADE" and r.get("side") in ("BUY", "SELL"):
        kind = r["side"]
    elif t in ("MERGE", "REDEEM"):
        kind = t
    else:
        return None
    return Fill(
        ts=int(r["timestamp"]),
        kind=kind,
        condition_id=r.get("condition_id", ""),
        token_id=r.get("token_id", ""),
        price=float(r.get("price") or 0),
        usdc=float(r.get("usdc_size") or 0),
    )


def load_and_score(
    client: Client, wallet: str, now: int | None = None, early_exit: bool = True, last_activity_hint: int | None = None
) -> tuple[WalletHistory, Evaluation]:
    """`last_activity_hint`: a trade time already seen in the live feed, which saves the latest-activity call.

    The first-activity call is made only when the join date alone cannot pass C1, or at the end
    for a wallet that passes everything (to date it exactly for its Fresh/Middle/Old group).
    """
    now = int(now or time.time())
    wallet = wallet.lower()
    stats = client.user_stats(wallet) or {}
    join = stats.get("join_date") or None
    last_ts = last_activity_hint
    if last_ts is None or now - last_ts > rules.MAX_IDLE_SECONDS:
        last = client.activity_edge(wallet, first=False, trades_only=True)
        last_ts = max(last_ts or 0, last["timestamp"] if last else 0) or None
    first_ts, first_loaded = None, False
    if join is None or now - join < rules.MIN_AGE_DAYS * rules.DAY:
        first = client.activity_edge(wallet, first=True)
        first_ts, first_loaded = (first["timestamp"] if first else None), True
    h = WalletHistory(wallet=wallet, join_ts=join, first_activity_ts=first_ts, last_activity_ts=last_ts, volume_usdc=None)
    results: dict[str, RuleResult] = dict(rules.rules_profile(h, now))
    if early_exit and not all(r.passed for r in results.values()):
        return h, rules.finish(h, now, results, complete=False)

    # Stage 2: positions. Reject on any average entry above 65c while paging.
    rejected_entry: ClosedPosition | None = None
    for status in ("CLOSED", "REDEEMABLE"):
        for page in client.pages("positions", user=wallet, status=status):
            for row in page:
                p = position_from_row(row, now)
                h.closed.append(p)
                if p.avg_price > rules.MAX_BUY_PRICE and rejected_entry is None:
                    rejected_entry = p
            if early_exit and rejected_entry:
                break
        if early_exit and rejected_entry:
            break
    if rejected_entry and early_exit:
        results["C7a"] = RuleResult("C7a", False, rejected_entry.avg_price, f"average entry {rejected_entry.avg_price:.3f} on '{rejected_entry.title}'")
        return h, rules.finish(h, now, results, complete=False)
    results.update(rules.rules_positions(h))
    results["C10"] = rules.rule_closed_count(h)
    if early_exit and not all(r.passed for r in results.values()):
        return h, rules.finish(h, now, results, complete=False)

    # Stage 3: volume.
    vol = client.user_volume(wallet) or {}
    h.volume_usdc = vol.get("volume_usdc")
    results["C5"] = rules.rule_volume(h)
    if early_exit and not results["C5"].passed:
        return h, rules.finish(h, now, results, complete=False)

    # Stage 4: fills, stopping at the first bad one.
    tokens = {p.token_id for p in h.closed}
    conditions = {p.condition_id for p in h.closed}
    for page in client.pages("activity", user=wallet, start=1, type="TRADE,MERGE,REDEEM"):
        bad = False
        for row in page:
            f = fill_from_row(row)
            if f is None:
                continue
            h.fills.append(f)
            if (f.kind == "BUY" and f.token_id in tokens and f.price > rules.MAX_BUY_PRICE) or (
                (f.kind == "SELL" and f.token_id in tokens and f.price < rules.MIN_SELL_PRICE) or (f.kind == "MERGE" and f.condition_id in conditions)
            ):
                bad = True
        if early_exit and bad:
            results.update(rules.rules_fills(h))
            return h, rules.finish(h, now, results, complete=False)
    results.update(rules.rules_fills(h))
    if not first_loaded and (not early_exit or all(r.passed for r in results.values())):
        first = client.activity_edge(wallet, first=True)
        h.first_activity_ts = first["timestamp"] if first else None
        results.update(rules.rules_profile(h, now))
    results["C9"] = rules.rule_trading_days(h, now)  # needs every fill and the wallet's age, so last
    return h, rules.finish(h, now, results, complete=True)
