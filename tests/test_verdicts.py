from wallet_tracker.history.verdicts import COPY, FEW, REDUCE, SKIP, judge, judge_window


def cell(orders, usd, pnl, won, lost, usd_settled, shares, hw, hl, husd, hsh):
    return [orders, usd, pnl, won, lost, 0, usd_settled, shares, hw, hl, husd, hsh]


def test_proven_edge_is_copied():
    # 100 bets held at 40c that won 60 times: edge +20c, z = 0.2 / sqrt(0.24 / 100) = 4.1
    j = judge(cell(100, 4000, 2000, 60, 40, 4000, 10000, 60, 40, 4000, 10000))
    assert j["v"] == COPY and j["z"] > 4 and not j["suspect"]


def test_leak_is_skipped_and_luck_is_reduced():
    assert judge(cell(100, 4000, -800, 32, 68, 4000, 10000, 32, 68, 4000, 10000))["v"] == SKIP  # 32% at 40c
    assert judge(cell(20, 800, 40, 9, 11, 800, 2000, 9, 11, 800, 2000))["v"] == REDUCE  # +5c over 20 bets: could be luck
    assert judge(cell(5, 200, 100, 4, 1, 200, 500, 4, 1, 200, 500))["v"] == FEW


def test_a_reseller_is_judged_on_money_not_on_the_bets_it_kept():
    # 200 orders, 190 resold at a profit, the 10 kept all lost: the held edge is -40c, the money says +20%
    j = judge(cell(200, 8000, 1600, 190, 10, 8000, 20000, 0, 10, 400, 1000))
    assert j["v"] == COPY and j["edge"] < 0


def test_too_good_edge_is_suspect_and_skipping_raises_kept_pnl():
    j = judge(cell(50, 1000, 3000, 45, 5, 1000, 5000, 45, 5, 1000, 5000))  # 90% wins at 20c
    assert j["suspect"]
    w = judge_window({"2,2": cell(100, 4000, 2000, 60, 40, 4000, 10000, 60, 40, 4000, 10000),
                      "3,3": cell(100, 4000, -800, 32, 68, 4000, 10000, 32, 68, 4000, 10000)})
    assert w["pnl"] == 1200 and w["kept_pnl"] == 2000 and w["skip_usd"] == 4000 and w[COPY] == 1 and w[SKIP] == 1
