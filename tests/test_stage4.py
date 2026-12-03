import pytest

from wallet_tracker.copycheck.stage4 import DAY, Copy, units

NOW = 200 * DAY


def t(ts, cid, o, side, usdc, size, typ="TRADE"):
    return {"ts": ts, "type": typ, "side": side, "price": usdc / size if size else 0, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def test_fills_of_one_order_merge_and_split_merge_become_units():
    rows = [t(10, "a", 0, "BUY", 30, 100), t(10, "a", 0, "BUY", 20, 50), t(20, "b", None, "", 10, 10, "SPLIT"), t(30, "b", None, "", 4, 4, "MERGE")]
    us = units(rows, 0, 100, merge=True)
    assert [(u[1], round(u[4], 2), u[5]) for u in us] == [("B", 50, 150), ("P", 10, 10), ("M", 4, 4)]
    assert len(units(rows, 0, 100, merge=False)) == 4


def test_copy_buy_sell_and_resolution_with_slippage():
    mk = {"a": (50, [1.0, 0.0])}
    # target buys $400 at 40c, sells half at 60c, the rest resolves to $1
    us = units([t(10, "a", 0, "BUY", 400, 1000), t(20, "a", 0, "SELL", 300, 500)], 0, 100, merge=True)
    c = Copy(mk, 10, "order").run(us, 100)
    # copy $40 at 41c = 97.56 shares; sells half at 59c = 28.78; the other 48.78 shares pay $1 -> PnL = 28.78 + 48.78 - 40
    (_, close, cost, pnl, sold), = c.done
    assert close == 50 and cost == pytest.approx(40) and pnl == pytest.approx(40 / 0.41 / 2 * 0.59 + 40 / 0.41 / 2 - 40)
    assert sold and c.cash == pytest.approx(1000 + pnl)
    # stress: the sale loses 1c + 30% of 0.6 * 0.4 = 8.2c; hold: the sale is not followed, every share pays $1
    (_, _, _, pnl_s, _), = Copy(mk, 10, "order", exit="stress").run(us, 100).done
    assert pnl_s == pytest.approx(40 / 0.41 / 2 * (0.6 - 0.082) + 40 / 0.41 / 2 - 40)
    (_, _, _, pnl_h, sold_h), = Copy(mk, 10, "order", exit="hold").run(us, 100).done
    assert pnl_h == pytest.approx(40 / 0.41 - 40) and not sold_h


def test_floor_rounding_and_the_money_limit():
    mk = {}
    fills = [t(10 + i, "a", 0, "BUY", 2, 4) for i in range(5)]  # five $2 buys
    assert Copy(mk, 100, "fill").run(units(fills, 0, 100, False), 100).open_cost == pytest.approx(5)  # each rounded up to $1
    pos = Copy(mk, 100, "position").run(units(fills, 0, 100, True), 100)
    assert pos.open_cost == pytest.approx(1)  # first buy $1, the next four add up to $0.08: not yet $1
    big = [t(10, "a", 0, "BUY", 9000, 18000), t(11, "b", 0, "BUY", 9000, 18000)]
    c = Copy(mk, 10, "order").run(units(big, 0, 100, True), 100)
    assert c.open_cost == pytest.approx(900) and c.skips == 1  # $900 each: the second does not fit the $1,000
    assert c.result(100)["skip_share"] == pytest.approx(0.5)


def test_verdict_sizes_skip_and_halve_bands():
    mk = {}
    rows = [t(10, "a", 0, "BUY", 50, 100), t(11, "b", 0, "BUY", 50, 500)]  # $10-100 at 50c (band 2,2) and at 10c (band 2,1)
    sizes = {"copy": 1.0, "reduce": 0.5, "skip": 0.0, "new": 0.5}
    c = Copy(mk, 1, "order", sizes, {"2,2": "skip", "2,1": "copy"}).run(units(rows, 0, 100, True), 100)
    assert set(c.pos) == {("a", 0), ("b", 0)} and c.pos[("a", 0)]["cost"] == 0 and c.pos[("b", 0)]["cost"] == pytest.approx(50)
    c = Copy(mk, 1, "order", sizes, {}).run(units(rows, 0, 100, True), 100)  # bands never seen before: half size
    assert c.open_cost == pytest.approx(50)


def test_split_then_merge_returns_the_money():
    c = Copy({}, 1, "order").run(units([t(10, "a", None, "", 10, 10, "SPLIT"), t(20, "a", None, "", 10, 10, "MERGE")], 0, 100, True), 100)
    assert not c.pos and sum(x[3] for x in c.done) == pytest.approx(0) and c.cash == pytest.approx(1000)
