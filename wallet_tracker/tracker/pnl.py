"""Closed positions and the PnL maths of the All wallets page: win rate, total PnL and drawdown.

A closed position comes from a row of Polymarket's positions endpoint (CLOSED or REDEEMABLE). These are the only
pieces of the old C1-C10 rule system (removed 30 Nov 2026) that the wallet metrics still use.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone

DAY = 86_400


@dataclass(frozen=True)
class ClosedPosition:
    token_id: str
    condition_id: str
    close_ts: int  # epoch seconds; orders positions for the drawdown
    pnl: float  # realized PnL in USD, including unredeemed resolution value
    avg_price: float  # average entry price
    title: str = ""
    outcome: str = ""
    redeemed: bool = True  # False for resolved-but-unredeemed (REDEEMABLE) positions


def _date_ts(s: str | None) -> int:
    """'2026-11-28...' -> epoch seconds at 00:00 UTC; 0 when missing or malformed."""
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


def ordered(closed: list[ClosedPosition]) -> list[ClosedPosition]:
    """Positions in the order they closed (ties by token, so the result is stable)."""
    return sorted(closed, key=lambda p: (p.close_ts, p.token_id))


def win_rate(closed: list[ClosedPosition]) -> float | None:
    """Share of closed positions with PnL above 0 (break-even is not a win)."""
    if not closed:
        return None
    return sum(1 for p in closed if p.pnl > 0) / len(closed)


def total_pnl(closed: list[ClosedPosition]) -> float:
    return sum(p.pnl for p in closed)


def max_drawdown(closed: list[ClosedPosition]) -> float:
    """Largest peak-to-trough fall of cumulative realized PnL, starting from 0."""
    peak = cum = dd = 0.0
    for p in ordered(closed):
        cum += p.pnl
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return dd
