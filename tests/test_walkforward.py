import pytest

from wallet_tracker.copycheck.walkforward import DAY, evidence, kept, ratio_for, score
from wallet_tracker.history.timeline import positions

T = 100 * DAY


def t(ts, cid, o, side, usdc, size):
    return {"ts": ts, "type": "TRADE", "side": side, "price": usdc / size, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def wallet_rows(n_won, n_lost, resolve_ts, price=0.4, first=T - 5 * DAY):
    """n_won + n_lost bets of $40 at `price`, each in its own market, resolved at resolve_ts."""
    rows, mk = [], {}
    for i in range(n_won + n_lost):
        cid = f"m{i}"
        rows.append(t(first + i * 60, cid, 0, "BUY", 100 * price, 100))
        mk[cid] = (resolve_ts, [1.0, 0.0] if i < n_won else [0.0, 1.0])
    return rows, mk


def ev(rows, mk, at=T):
    pos, _ = positions(rows, mk)
    buys = sorted((r["ts"], r["usdc"], r["price"]) for r in rows if r["side"] == "BUY")
    return evidence(pos, mk, buys, rows[0]["ts"], at)


def test_a_young_wallet_with_strong_evidence_is_kept():
    rows, mk = wallet_rows(30, 10, T - DAY)  # 5 days old: 40 bets at 40c, 75% won
    e = ev(rows, mk)
    assert e["held"] == 40 and e["edge"] == pytest.approx(0.35) and e["z"] > 4 and e["age_days"] == pytest.approx(5, abs=0.1)
    assert kept(e)


def test_nothing_known_after_the_date_is_used():
    rows, mk = wallet_rows(30, 10, T + DAY)  # the same bets, resolved only after T
    e = ev(rows, mk)
    assert e["held"] == 0 and e["pnl"] == 0 and not kept(e)
    rows2 = rows + [t(T + 2 * DAY, "late", 0, "BUY", 50, 100)]  # a buy after T does not count as recent activity
    assert ev(rows2, mk)["buy_money"] == ev(rows, mk)["buy_money"]


def test_ratio_is_the_lowest_that_fits_the_last_30_days():
    peak = {d: 0.0 for d in range(70, 100)}
    peak[90] = 4500.0  # the wallet once had $4,500 open
    assert ratio_for(peak, 95) == 5 and ratio_for(peak, 121) == 1  # out of the 30-day window: back to 1:1
    assert ratio_for({95: 1e9}, 96) == 100


def test_score_copies_the_next_14_days_only():
    rows = [t(T + DAY, "a", 0, "BUY", 40, 100), t(T + 20 * DAY, "b", 0, "BUY", 40, 100)]
    mk = {"a": (T + 3 * DAY, [1.0, 0.0]), "b": (T + 25 * DAY, [1.0, 0.0])}
    s = score(rows, mk, T, T + 30 * DAY)
    assert s["trades"] == 1 and s["own_pnl"] == pytest.approx(60) and s["copy_pnl"] == pytest.approx(40 / 0.41 - 40, abs=0.01)


def test_status_ignores_age_and_needs_strong_evidence():
    from wallet_tracker.copycheck.walkforward import status

    base = {"held": 40, "edge": 0.2, "z": 6.0, "money_z": 1.0, "finished": 45, "pnl": 900, "pnl_30": 900, "share_95": 0.1,
            "last_buy_gap_days": 1, "age_days": 3}
    assert status(base) == "copy"  # 3 days old, strong evidence
    assert status({**base, "age_days": 400}) == "copy"
    assert status({**base, "z": 4.0}) == "observe" and status({**base, "held": 20}) == "observe"
    assert status({**base, "share_95": 0.8}) == "observe"  # mostly 95c+ buys: not copied
    assert status({**base, "last_buy_gap_days": 40, "pnl_30": 0}) == "copy"  # paused: stays on the list
    assert status({**base, "pnl_30": -50}) == "observe" and status({**base, "pnl": -5}) is None
    # a reseller: negative held edge, steady money
    seller = {**base, "z": -15.0, "edge": -0.3, "money_z": 7.0, "finished": 400}
    assert status(seller) == "copy" and status({**seller, "money_z": 4.0}) == "observe"


def test_money_evidence_covers_a_reseller():
    # 40 positions bought at 40c and sold at 50c before resolution: no held bets, but steady money
    rows, mk = [], {}
    for i in range(40):
        rows += [t(T - 5 * DAY + i * 60, f"r{i}", 0, "BUY", 40, 100), t(T - 4 * DAY + i * 60, f"r{i}", 0, "SELL", 50 if i % 8 else 30, 100)]
    rows.sort(key=lambda r: r["ts"])
    e = ev(rows, mk)
    assert e["held"] == 0 and e["finished"] == 40 and e["money_z"] > 3 and kept(e)


def test_resume_picks_are_buys_after_a_pause_in_the_window():
    from wallet_tracker.copycheck.walkforward import resumes

    now = 200 * DAY
    buys = [(now - 100 * DAY, 1, .5), (now - 60 * DAY, 1, .5), (now - 59 * DAY, 1, .5), (now - 30 * DAY, 1, .5), (now - 5 * DAY, 1, .5)]
    # -60d ends a 40-day pause (in the window), -59d is no pause, -30d ends a 29-day pause, -5d is too late to score 14 days
    assert resumes(buys, now) == [(now - 60 * DAY, now - 100 * DAY), (now - 30 * DAY, now - 59 * DAY)]


MODEL = {"base": 0.0, "weights": {
    "pattern": {"label": "Profit by timeframe", "points": {"none": 0, "mixed": 5, "fading": 5, "recovering": 10, "dip": 20, "all": 30},
                "n": {"none": 1, "mixed": 1, "fading": 1, "recovering": 1, "dip": 1, "all": 1}},
    "evidence": {"label": "Evidence (z)", "points": {"z under 3": 0, "z 3-5": 10, "z 5-10": 20, "z 10+": 30},
                 "n": {"z under 3": 1, "z 3-5": 1, "z 5-10": 1, "z 10+": 1}},
}}


def test_judge_copies_a_high_score_that_passes_both_gates():
    from wallet_tracker.copycheck.walkforward import checks, judge

    e = {"held": 40, "edge": 0.2, "z": 6.0, "money_z": 1.0, "finished": 45, "pnl": 900, "pnl_30": 5, "share_95": 0.1}
    top = {"pattern": "all", "evidence": "z 5-10"}  # 30 + 20 = 50 points
    assert judge(e, top, MODEL) == ("copy", 50.0)
    assert judge({**e, "pnl_30": -5}, top, MODEL)[0] == "observe"  # gate: losing over 30 days
    assert judge({**e, "share_95": 0.15}, top, MODEL)[0] == "observe"  # gate: 15%+ of buy money at 95c+
    assert judge(e, {"pattern": "mixed", "evidence": "z 5-10"}, MODEL) == ("observe", 25.0)
    assert judge(e, {"pattern": "none", "evidence": "z 3-5"}, MODEL) == (None, 10.0)
    assert judge({**e, "held": 5, "finished": 5}, top, MODEL)[0] is None  # too little evidence for the weights
    c = checks({**e, "pnl_30": -5}, top, MODEL)
    assert [g["passed"] for g in c["gates"]] == [False, True]
    assert [(m["id"], m["class"], m["points"], m["max"]) for m in c["measures"]] == [("pattern", "all", 30, 30), ("evidence", "z 5-10", 20, 30)]
