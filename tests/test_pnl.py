"""PnL maths of the All wallets page: drawdown, win rate, and the mapping of positions rows to closed positions."""

from __future__ import annotations

from wallet_tracker.tracker import pnl
from wallet_tracker.tracker.pnl import ClosedPosition, position_from_row


def pos(i: int, p: float) -> ClosedPosition:
    return ClosedPosition(token_id=f"t{i}", condition_id=f"c{i}", close_ts=1_000 + i, pnl=p, avg_price=0.5)


def test_drawdown_peak_to_trough():
    closed = [pos(i, p) for i, p in enumerate([5_000, -4_000, 1_000, -3_000, 10_000])]
    # peak 5000 -> 1000 (4000) -> 2000 -> -1000: trough is 6000 below the 5000 peak
    assert pnl.max_drawdown(closed) == 6_000


def test_drawdown_counts_from_zero():
    assert pnl.max_drawdown([pos(0, -100), pos(1, 50)]) == 100


def test_drawdown_orders_by_close_time_not_list_order():
    a = ClosedPosition("a", "ca", close_ts=2, pnl=-500, avg_price=0.5)
    b = ClosedPosition("b", "cb", close_ts=1, pnl=1_000, avg_price=0.5)
    assert pnl.max_drawdown([a, b]) == 500  # +1000 then -500
    assert pnl.max_drawdown([b, a]) == 500


def test_win_rate_and_total():
    closed = [pos(0, 10), pos(1, -5), pos(2, 0), pos(3, 1)]
    assert pnl.win_rate(closed) == 0.5  # break-even is not a win
    assert pnl.total_pnl(closed) == 6
    assert pnl.win_rate([]) is None


# ---- row mapping (shapes taken from real v2 responses, 25 Nov 2026)


def test_closed_row_uses_realized_pnl():
    p = position_from_row({"status": "CLOSED", "token_id": "t", "condition_id": "c", "realized_pnl": -1.03, "total_pnl": -1.03, "avg_price": 0.40, "last_event_at": 1795503982, "end_date": "2026-11-24"})
    assert p.pnl == -1.03 and p.close_ts == 1795503982 and p.redeemed


def test_redeemable_row_uses_total_pnl_and_resolution_date():
    row = {"status": "REDEEMABLE", "token_id": "t", "condition_id": "c", "realized_pnl": -0.11, "unrealized_pnl": -2.9999, "total_pnl": -3.1099,
           "avg_price": 0.266, "last_event_at": 1795400000, "end_date": "2026-11-24"}
    p = position_from_row(row)
    assert p.pnl == -3.1099 and not p.redeemed
    assert p.close_ts == 1795478400  # 2026-11-24 00:00 UTC, later than the last trade


def test_redeemable_with_future_end_date_uses_last_trade():
    """A market that resolved early still carries its scheduled end date (2028)."""
    row = {"status": "REDEEMABLE", "token_id": "t", "condition_id": "c", "realized_pnl": 0.0, "total_pnl": -147.63,
           "avg_price": 0.259, "last_event_at": 1795142669, "end_date": "2028-12-31"}
    assert position_from_row(row, now=1795612000).close_ts == 1795142669
