"""Hand-built cases for every rule, its boundary, and the loader's row mapping."""

from __future__ import annotations

import pytest

from wallet_tracker import rules
from wallet_tracker.history import fill_from_row, position_from_row
from wallet_tracker.rules import DAY, ClosedPosition, Fill, WalletHistory

NOW = 1_800_000_000


def pos(i: int, pnl: float, avg: float = 0.5, token: str | None = None, cond: str | None = None) -> ClosedPosition:
    return ClosedPosition(token_id=token or f"t{i}", condition_id=cond or f"c{i}", close_ts=1_000 + i, pnl=pnl, avg_price=avg)


GOOD_PNLS = [100, 50, -30, 80, 60, 40, 20, 30, 10, 25]  # 9 wins, 1 loss, total 385


def buys_on_days(days_ago: list[int], token: str = "open") -> list[Fill]:
    """One BUY per given day (counted back from NOW), on an open position so C7 ignores it."""
    return [Fill(ts=NOW - d * DAY - 60, kind="BUY", condition_id="c-open", token_id=token, price=0.40, usdc=10) for d in days_ago]


def good_wallet(**over) -> WalletHistory:
    """Passes every rule: 10 closed positions (9 wins), buys at 40c held to resolution, and a trade
    on each of the last 22 days (C9, enough for an Old wallet too)."""
    closed = [pos(i, p) for i, p in enumerate(GOOD_PNLS)]
    fills = [Fill(ts=900 + i, kind="BUY", condition_id=p.condition_id, token_id=p.token_id, price=0.40, usdc=100) for i, p in enumerate(closed)]
    fills += [Fill(ts=2_000 + i, kind="REDEEM", condition_id=p.condition_id, token_id=p.token_id) for i, p in enumerate(closed)]
    fills += buys_on_days(list(range(22)))
    h = WalletHistory(wallet="0xabc", join_ts=NOW - 20 * DAY, first_activity_ts=NOW - 19 * DAY, last_activity_ts=NOW - 3_600, volume_usdc=1_000.0, closed=closed, fills=fills)
    for k, v in over.items():
        setattr(h, k, v)
    return h


def test_good_wallet_qualifies_as_middle():
    ev = rules.evaluate(good_wallet(), NOW)
    assert ev.qualifies, ev.failed
    assert ev.group == "Middle"
    assert ev.results["C6"].value == 385
    assert ev.results["C10"].value == 10


# ---- C1 age and the groups


@pytest.mark.parametrize(
    "age_days, ok, group",
    [(2.99, False, None), (3.0, True, "Fresh"), (9.99, True, "Fresh"), (10.0, True, "Middle"), (30.0, True, "Middle"), (30.01, True, "Old")],
)
def test_age_and_group(age_days, ok, group):
    h = good_wallet(join_ts=int(NOW - age_days * DAY), first_activity_ts=None)
    ev = rules.evaluate(h, NOW)
    assert ev.results["C1"].passed is ok
    assert ev.group == group


def test_creation_uses_earlier_of_join_and_first_activity():
    h = good_wallet(join_ts=NOW - 2 * DAY, first_activity_ts=NOW - 5 * DAY)
    assert rules.created_ts(h) == NOW - 5 * DAY


def test_no_dates_fails_c1():
    assert not rules.evaluate(good_wallet(join_ts=None, first_activity_ts=None), NOW).results["C1"].passed


# ---- C2 traded within 15 hours


@pytest.mark.parametrize("idle, ok", [(15 * 3600, True), (15 * 3600 + 1, False), (0, True), (2 * DAY, False)])
def test_traded_within_15_hours(idle, ok):
    assert rules.evaluate(good_wallet(last_activity_ts=NOW - idle), NOW).results["C2"].passed is ok


# ---- C3 win rate


def test_win_rate_boundary():
    closed = [pos(i, p) for i, p in enumerate([10, 10, 10, -1, -1])]  # 3/5 = 0.6
    assert rules.evaluate(good_wallet(closed=closed), NOW).results["C3"].passed
    closed = [pos(i, p) for i, p in enumerate([10, 10, 0, -1, -1])]  # break-even is not a win: 2/5
    assert not rules.evaluate(good_wallet(closed=closed), NOW).results["C3"].passed


def test_no_closed_positions_fails():
    ev = rules.evaluate(good_wallet(closed=[], fills=[]), NOW)
    assert not ev.results["C3"].passed and not ev.results["C6"].passed


# ---- C4 drawdown


def test_drawdown_peak_to_trough():
    closed = [pos(i, p) for i, p in enumerate([5_000, -4_000, 1_000, -3_000, 10_000])]
    # peak 5000 -> 1000 (4000) -> 2000 -> -1000: trough is 6000 below the 5000 peak
    assert rules.max_drawdown(closed) == 6_000
    assert rules.evaluate(good_wallet(closed=closed, volume_usdc=10), NOW).results["C4"].passed
    closed.append(pos(9, -1))
    closed[4] = pos(4, -0.01)
    assert rules.max_drawdown(closed) > 6_000


def test_drawdown_counts_from_zero():
    assert rules.max_drawdown([pos(0, -100), pos(1, 50)]) == 100


def test_drawdown_orders_by_close_time_not_list_order():
    a = ClosedPosition("a", "ca", close_ts=2, pnl=-500, avg_price=0.5)
    b = ClosedPosition("b", "cb", close_ts=1, pnl=1_000, avg_price=0.5)
    assert rules.max_drawdown([a, b]) == 500  # +1000 then -500
    assert rules.max_drawdown([b, a]) == 500


# ---- C5 PnL per volume


def test_pnl_per_volume_boundary():
    assert rules.evaluate(good_wallet(volume_usdc=3_850), NOW).results["C5"].passed  # 385/3850 = 0.1
    assert not rules.evaluate(good_wallet(volume_usdc=3_851), NOW).results["C5"].passed
    assert not rules.evaluate(good_wallet(volume_usdc=None), NOW).results["C5"].passed


# ---- C6 total PnL


def test_total_pnl_must_be_positive():
    closed = [pos(i, p) for i, p in enumerate([10, 10, 10, -30])]
    assert not rules.evaluate(good_wallet(closed=closed), NOW).results["C6"].passed


# ---- C7a every buy fill


def test_one_buy_fill_above_65c_fails_even_if_average_is_low():
    h = good_wallet()
    p = h.closed[0]
    h.fills.append(Fill(ts=950, kind="BUY", condition_id=p.condition_id, token_id=p.token_id, price=0.66, usdc=1))
    r = rules.evaluate(h, NOW).results["C7a"]
    assert not r.passed and r.value == 0.66


def test_buy_at_exactly_65c_passes():
    h = good_wallet()
    h.fills.append(Fill(ts=950, kind="BUY", condition_id="c0", token_id="t0", price=0.65, usdc=1))
    assert rules.evaluate(h, NOW).results["C7a"].passed


def test_expensive_buy_on_open_position_is_ignored():
    h = good_wallet()
    h.fills.append(Fill(ts=950, kind="BUY", condition_id="open", token_id="open-token", price=0.95, usdc=1))
    assert rules.evaluate(h, NOW).qualifies


# ---- C7b exits


def test_sell_below_998_fails():
    h = good_wallet()
    h.fills.append(Fill(ts=1_500, kind="SELL", condition_id="c1", token_id="t1", price=0.90, usdc=9))
    r = rules.evaluate(h, NOW).results["C7b"]
    assert not r.passed and r.value == pytest.approx(0.90)


def test_sell_at_998_passes():
    h = good_wallet()
    h.fills.append(Fill(ts=1_500, kind="SELL", condition_id="c1", token_id="t1", price=0.998, usdc=9.98))
    r = rules.evaluate(h, NOW).results["C7b"]
    assert r.passed and r.value == pytest.approx(0.998)


def test_merge_in_closed_market_fails():
    h = good_wallet()
    h.fills.append(Fill(ts=1_500, kind="MERGE", condition_id="c2"))
    assert not rules.evaluate(h, NOW).results["C7b"].passed


def test_merge_in_other_market_ignored():
    h = good_wallet()
    h.fills.append(Fill(ts=1_500, kind="MERGE", condition_id="elsewhere"))
    assert rules.evaluate(h, NOW).results["C7b"].passed


def test_no_sells_means_avg_sell_price_zero():
    assert rules.evaluate(good_wallet(), NOW).results["C7b"].value == 0


# ---- C8 losing streak


@pytest.mark.parametrize(
    "pnls, streak",
    [([10, -1, -1, 10, 10, 10], 2), ([10, -1, -1, -1, 50, 50, 50, 50], 3), ([-1, -1, 0, -1, -1, 10, 10, 10], 2)],
)
def test_losing_streak(pnls, streak):
    closed = [pos(i, p) for i, p in enumerate(pnls)]
    assert rules.longest_losing_streak(closed) == streak
    assert rules.evaluate(good_wallet(closed=closed), NOW).results["C8"].passed is (streak <= 2)


# ---- loader row mapping (shapes taken from real v2 responses, 25 Nov 2026)


def test_closed_row_uses_realized_pnl():
    p = position_from_row({"status": "CLOSED", "token_id": "t", "condition_id": "c", "realized_pnl": -1.03, "total_pnl": -1.03, "avg_price": 0.40, "last_event_at": 1795503982, "end_date": "2026-11-24"})
    assert p.pnl == -1.03 and p.close_ts == 1795503982 and p.redeemed


def test_redeemable_row_uses_total_pnl_and_resolution_date():
    row = {"status": "REDEEMABLE", "token_id": "t", "condition_id": "c", "realized_pnl": -0.11, "unrealized_pnl": -2.9999, "total_pnl": -3.1099,
           "avg_price": 0.266, "last_event_at": 1795400000, "end_date": "2026-11-24"}
    p = position_from_row(row)
    assert p.pnl == -3.1099 and not p.redeemed
    assert p.close_ts == 1795478400  # 2026-11-24 00:00 UTC, later than the last trade


def test_fill_rows():
    assert fill_from_row({"type": "TRADE", "side": "BUY", "timestamp": 1, "condition_id": "c", "token_id": "t", "price": 0.4, "usdc_size": 4}).kind == "BUY"
    m = fill_from_row({"type": "MERGE", "side": "", "timestamp": 1, "condition_id": "c", "token_id": "", "price": 0.0, "usdc_size": 2})
    assert m.kind == "MERGE" and m.token_id == ""
    assert fill_from_row({"type": "REWARD", "timestamp": 1}) is None


def test_redeemable_with_future_end_date_uses_last_trade():
    """Found in Phase 5: a market that resolved early still carries its scheduled end date (2028)."""
    row = {"status": "REDEEMABLE", "token_id": "t", "condition_id": "c", "realized_pnl": 0.0, "total_pnl": -147.63,
           "avg_price": 0.259, "last_event_at": 1795142669, "end_date": "2028-12-31"}
    assert position_from_row(row, now=1795612000).close_ts == 1795142669


# ---- C9 trading days (revision of 25 Nov 2026)


def with_days(days_ago: list[int], age_days: float = 20) -> WalletHistory:
    h = good_wallet(join_ts=int(NOW - age_days * DAY), first_activity_ts=None)
    h.fills = [f for f in h.fills if f.token_id != "open"] + buys_on_days(days_ago)
    return h


def test_trading_days_ignore_redeems_and_merges():
    fills = [
        Fill(ts=5 * DAY + 10, kind="REDEEM", condition_id="c"),
        Fill(ts=6 * DAY, kind="MERGE", condition_id="c"),
        Fill(ts=7 * DAY + 1, kind="SELL", condition_id="c", token_id="t", price=0.999),
        Fill(ts=7 * DAY + 99, kind="BUY", condition_id="c", token_id="t", price=0.3),
    ]
    assert rules.trading_days(fills) == [7]


def test_day_run_breaks_on_a_gap():
    assert rules.longest_day_run([1, 2, 4, 5, 6, 9]) == 3
    assert rules.longest_day_run([1, 3, 5]) == 1
    assert rules.longest_day_run([]) == 0


@pytest.mark.parametrize("days_ago, ok", [([0, 1, 2], True), ([0, 1, 3], False), ([10, 11, 12], True), ([0, 1], False)])
def test_every_wallet_needs_three_days_in_a_row(days_ago, ok):
    for age in (5, 20):  # Fresh and Middle: the run is the whole rule
        r = rules.evaluate(with_days(days_ago, age), NOW).results["C9"]
        assert r.passed is ok, (age, r)


def test_old_wallet_needs_20_of_the_last_30_days():
    assert rules.evaluate(with_days(list(range(20)), 45), NOW).results["C9"].passed
    r = rules.evaluate(with_days(list(range(19)), 45), NOW).results["C9"]
    assert not r.passed and r.value == "19 in a row, 19/30"
    # 20 trading days, but five fall outside the 30-day window
    assert not rules.evaluate(with_days(list(range(15)) + [31, 32, 33, 34, 35], 45), NOW).results["C9"].passed
    # 30 trading days in the last 60, every other day: 15 in the window and never 3 in a row
    assert not rules.evaluate(with_days(list(range(0, 60, 2)), 90), NOW).results["C9"].passed


def test_middle_wallet_does_not_need_20_days():
    assert rules.evaluate(with_days([3, 4, 5], 25), NOW).results["C9"].passed


# ---- C10 closed positions


def test_at_least_ten_closed_positions():
    h = good_wallet()
    assert rules.evaluate(h, NOW).results["C10"].passed
    h.closed = h.closed[:9]
    r = rules.evaluate(h, NOW).results["C10"]
    assert not r.passed and r.value == 9


def test_unredeemed_positions_count_as_closed():
    h = good_wallet()
    h.closed = h.closed[:9] + [ClosedPosition("u", "cu", 1_500, -5.0, 0.3, redeemed=False)]
    assert rules.evaluate(h, NOW).results["C10"].passed
