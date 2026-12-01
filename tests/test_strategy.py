from wallet_tracker.history.strategy import category, profile
from wallet_tracker.history.timeline import DAY


def trade(ts, cid, o, side, usdc, size):
    return {"ts": ts, "type": "TRADE", "side": side, "price": usdc / size, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def merge(ts, cid, size):
    return {"ts": ts, "type": "MERGE", "side": "", "price": 0, "size": size, "usdc": size, "condition_id": cid, "outcome_index": 999}


def test_hedger_is_judged_by_pair_not_by_legs():
    """Buys UP and DOWN at 45c each and merges: each pair locks 10c. Stage 1 sees two winning legs; here it is one hedge unit."""
    rows = []
    for d in range(10):
        c = f"m{d}"
        rows += [trade(d * DAY, c, 0, "BUY", 45, 100), trade(d * DAY + 30, c, 1, "BUY", 45, 100), merge(d * DAY + 60, c, 100)]
    p = profile(rows, {}, {}, since=0, now=20 * DAY)
    assert p["type"] == "hedge"
    h = p["hedge"]
    assert h["pairs"] == 10 and h["share_of_buy_usd"] == 1.0 and abs(h["median_sum_price"] - 0.9) < 1e-9
    assert abs(h["locked_profit_usd"] - 100) < 1e-6 and h["median_gap_s"] == 30 and h["merged_share"] == 1.0
    assert p["outcome"]["units"] == 10 and p["outcome"]["win_rate_units"] == 1.0


def test_martingale_doubles_after_losses():
    rows, markets, cost, d = [], {}, 10, 0
    pattern = [0, 0, 0, 1] * 6  # lose 3 times, doubling, then win and restart
    for i, win in enumerate(pattern):
        c = f"m{i}"
        rows.append(trade(i * DAY, c, 0, "BUY", cost, cost * 2))
        markets[c] = (i * DAY + 3600, [1.0 if win else 0.0, 0.0 if win else 1.0])
        cost = 10 if win else cost * 2
    p = profile(rows, markets, {}, since=0, now=30 * DAY)
    assert p["sizing"]["size_after_loss_vs_win"] >= 1.5 and p["sizing"]["longest_doubling_run"] >= 3
    assert p["type"] == "martingale"


def test_anti_martingale_chain_rides_the_payout():
    rows, markets, stake = [], {}, 10.0
    for i in range(12):
        c = f"m{i}"
        rows.append(trade(i * DAY + 100, c, 0, "BUY", stake, stake * 2))  # 50c
        win = i % 4 != 3
        markets[c] = (i * DAY + 3600, [1.0 if win else 0.0, 0.0 if win else 1.0])
        stake = stake * 2 if win else 10.0
    p = profile(rows, markets, {}, since=0, now=30 * DAY)
    assert p["sizing"]["longest_chain"] >= 2 and p["type"] == "anti-martingale"


def test_specialist_and_categories():
    rows, markets, meta = [], {}, {}
    for i in range(20):
        c = f"w{i}"
        rows.append(trade(i * DAY, c, 0, "BUY", 30, 100))
        markets[c] = (i * DAY + 3600, [1.0, 0.0] if i % 2 else [0.0, 1.0])
        meta[c] = ("Highest temperature in NYC on Nov 3?", "", "highest-temperature-in-nyc")
    rows.append(trade(25 * DAY, "s1", 0, "BUY", 30, 100))
    meta["s1"] = ("Lakers vs. Celtics", "nba-lal-bos", "nba-lal-bos")
    p = profile(rows, markets, meta, since=0, now=30 * DAY)
    assert p["specialist"] == "weather" and "specialist:weather" in p["flags"]
    assert p["categories"]["weather"]["positions"] == 20 and p["categories"]["weather"]["edge"] > 0.15
    assert category("bitcoin-up-or-down-nov-3") == "crypto" and category("Will it rain?") == "weather"


def test_95c_buyer_and_phase_window():
    rows = [trade(i * DAY, f"m{i}", 0, "BUY", 97, 100) for i in range(10)]
    rows += [trade(-5 * DAY, "old", 0, "BUY", 40, 100)]  # before the phase: not counted
    rows.sort(key=lambda r: r["ts"])
    p = profile(rows, {}, {}, since=0, now=20 * DAY)
    assert p["type"] == "95c+ buyer" and p["positions"] == 10


def test_switching_sides_is_not_a_hedge():
    """Sells UP, then buys DOWN: never held both, so it is a switch, not a locked pair."""
    rows = []
    for d in range(10):
        c = f"m{d}"
        rows += [trade(d * DAY, c, 0, "BUY", 45, 100), trade(d * DAY + 600, c, 0, "SELL", 50, 100), trade(d * DAY + 900, c, 1, "BUY", 50, 100)]
    p = profile(rows, {}, {}, since=0, now=20 * DAY)
    assert p["hedge"]["pairs"] == 0 and p["hedge"]["side_switches"] == 10 and p["type"] != "hedge"
