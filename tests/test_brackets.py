from wallet_tracker.history.brackets import compute, orders
from wallet_tracker.history.timeline import DAY

NOW = 100 * DAY


def t(ts, cid, o, side, usdc, size):
    return {"ts": ts, "type": "TRADE", "side": side, "price": usdc / size, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def test_fills_of_one_order_are_merged():
    rows = [t(5, "m", 0, "BUY", 30, 100), t(5, "m", 0, "BUY", 20, 50), t(6, "m", 0, "BUY", 5, 10)]
    assert sorted((ts, u, s) for ts, _, _, u, s in orders(rows)) == [(5, 50, 150), (6, 5, 10)]


def test_cells_by_size_price_and_period():
    rows = [
        t(NOW - 2 * DAY, "a", 0, "BUY", 50, 100),     # $10-100 at 50c, won: +50
        t(NOW - 20 * DAY, "b", 0, "BUY", 900, 1000),  # $500-2k at 90c, lost: -900
        t(NOW - 1 * DAY, "c", 0, "BUY", 5, 100),      # $1-10 at 5c, still open
        t(NOW - 3 * DAY, "d", 1, "BUY", 25, 100),     # 25c; sold half at 60c, other half resolved to 0: 30 - 25 = +5
        t(NOW - 2 * DAY, "d", 1, "SELL", 30, 50),
    ]
    rows.sort(key=lambda r: r["ts"])
    mk = {"a": (NOW, [1.0, 0.0]), "b": (NOW, [0.0, 1.0]), "d": (NOW, [1.0, 0.0])}
    out = compute(rows, mk, now=NOW)
    assert out["7d"]["2,2"] == [1, 50, 50, 1, 0, 0, 50, 100]
    assert out["7d"]["1,0"] == [1, 5, 0, 0, 0, 1, 0, 100]
    assert out["7d"]["2,1"] == [1, 25, 5, 1, 0, 0, 25, 100]  # PnL uses the sale for the sold half and the payout for the rest
    assert "4,4" not in out["7d"] and out["30d"]["4,4"] == [1, 900, -900, 0, 1, 0, 900, 1000]
    assert out["all"]["4,4"] == out["30d"]["4,4"] and "1d" not in out or "2,2" not in out.get("1d", {})
