from wallet_tracker.history.timeline import DAY, build, current_phase, positions

NOW = 200 * DAY


def trade(ts, cid, o, side, usdc, size):
    return {"ts": ts, "type": "TRADE", "side": side, "price": usdc / size, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def test_positions_settle_by_market_redeem_and_exit():
    rows = [
        trade(1 * DAY, "m1", 0, "BUY", 40, 100),       # market table: outcome 0 paid $1 -> +60
        trade(2 * DAY, "m2", 1, "BUY", 30, 100),       # redeemed for $100 -> +70
        {"ts": 5 * DAY, "type": "REDEEM", "side": "", "price": 0, "size": 100, "usdc": 100, "condition_id": "m2", "outcome_index": 1},
        trade(3 * DAY, "m3", 0, "BUY", 50, 100),       # sold all at 0.40 -> -10
        trade(4 * DAY, "m3", 0, "SELL", 40, 100),
        trade(3 * DAY, "m4", 0, "BUY", 20, 100),       # still open -> no PnL
        trade(3 * DAY, "m2", 0, "BUY", 10, 100),       # other side of m2, never redeemed -> lost
    ]
    rows.sort(key=lambda r: r["ts"])
    pos, _ = positions(rows, {"m1": (6 * DAY, [1.0, 0.0])})
    by = {(p["cid"], p["outcome"]): p for p in pos}
    assert by[("m1", 0)]["pnl"] == 60 and by[("m1", 0)]["settled"] == "market"
    assert by[("m2", 1)]["pnl"] == 70 and by[("m2", 1)]["settled"] == "redeem"
    assert by[("m2", 0)]["pnl"] == -10
    assert by[("m3", 0)]["pnl"] == -10 and by[("m3", 0)]["settled"] == "exit"
    assert by[("m4", 0)]["pnl"] is None


def test_phase_finds_the_turn_from_losing_to_steady_profit():
    weeks = [-300, -200, -150, -80, 20, 50, -10, 60, 80, 70]
    ph = current_phase(weeks)
    assert ph["weeks"] == 6 and ph["pnl"] == 270 and ph["pre_pnl"] == -730
    assert current_phase([-5, -5, -5])["weeks"] == 0


def test_build_learning_wallet_has_a_phase_and_windows():
    """Loses for 6 weeks, then wins every week: the phase covers the winning weeks; all-time PnL stays small."""
    rows = []
    for d in range(60, 190):
        win = d >= 102
        cid = f"m{d}"
        rows.append(trade(d * DAY + 100, cid, 0, "BUY", 50, 100))
        rows.append({"ts": d * DAY + 5000, "type": "REDEEM", "side": "", "price": 0, "size": 100, "usdc": 100 if win else 0, "condition_id": cid, "outcome_index": 0})
    r = build("0xw", rows, {}, now=NOW, created_ts=20 * DAY)
    assert r["wait_created_to_first_trade_days"] == 40.0
    assert r["phase"]["weeks"] >= 10 and r["phase"]["pre_pnl"] < 0 and r["phase"]["win_rate"] == 1.0
    assert r["windows"]["30d"]["win_rate"] == 1.0 and r["windows"]["all"]["win_rate"] < 0.8
    assert r["activity"]["active_days_30"] >= 19  # trading stopped on day 189; today is day 200
    assert r["settled_share"] == 1.0
