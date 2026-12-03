"""Ranking a wallet's band against all wallets: exact at the top, read off the quantile grid further down."""

from wallet_tracker.history.brackets import RANK_MIN, rank_of, rank_values, scopes


def cell(won, lost, pnl, usd):
    return [won + lost, usd, pnl, won, lost, 0, usd, usd * 2, 0, 0, 0, 0]


def test_scopes_add_rows_and_columns():
    s = scopes({"0,1": cell(10, 0, 5, 100), "2,1": cell(5, 5, -1, 50)})
    assert s["*,1"][3] == 15 and s["0,*"][3] == 10 and s["2,*"][4] == 5


def test_rank_values_need_enough_settled_orders():
    assert rank_values(cell(RANK_MIN - 1, 0, 5, 100)) is None
    v = rank_values(cell(15, 5, 10, 200))
    assert v == {"ret": 0.05, "pnl": 10, "win": 0.75}


def test_rank_of_exact_in_the_top_and_approximate_below():
    values = sorted(float(x) for x in range(10_000))  # 0..9999, the best is 9999
    top = values[::-1][:100]
    grid = [values[round(j * 9999 / 100)] for j in range(101)]
    assert rank_of(top, grid, 10_000, 9999.0) == (1, True)
    assert rank_of(top, grid, 10_000, 9950.0) == (50, True)
    rank, exact = rank_of(top, grid, 10_000, 5000.0)
    assert not exact and abs(rank - 5000) <= 2
    assert rank_of(top[:3], grid, 3, -1.0) == (4, True)  # few wallets: always exact
