"""The copy profile (copycheck/profile.py) and the weighted score's classes (copycheck/weights.py)."""
import pytest

from wallet_tracker.copycheck.profile import DAY, Profile, pause_class, profit_pattern, vol_class, windows
from wallet_tracker.copycheck.weights import CLASSES, classes_of, score
from wallet_tracker.history.timeline import positions

NOW = 400 * DAY


def test_windows_scale_with_age():
    assert windows(120) == [3, 7, 14, 30, 120]
    assert windows(12) == pytest.approx([2, 4, 7, 10, 12])  # the example of the rule


def test_profit_pattern_classes():
    up, r = [10, 10, 10, 10, 10], [0.1] * 5
    assert profit_pattern(up, r) == "all"
    assert profit_pattern([-1, 10, 10, 10, 10], r) == "dip"
    assert profit_pattern([10, 10, 10, 10, -500], [0.1, 0.1, 0.1, 0.1, -0.2]) == "recovering"
    assert profit_pattern([10, 10, 10, 10, 10], [0.1, 0.1, 0.1, 0.1, 0.01]) == "recovering"  # whole history low
    assert profit_pattern([10, 10, 10, 1, 10], [0.1, 0.1, 0.1, 0.005, 0.1]) == "fading"
    assert profit_pattern([-1, -1, None, -1, -1], r) == "none"
    assert profit_pattern([10, -1, 10, -1, 10], r) == "mixed"


def test_vol_class_spans():
    assert vol_class([0.2, 0.2, 0.2, 0.2, 0.2]) == "10_5"
    assert vol_class([0.2, 0.2, 0.2, 0.2, 0.01]) == "10_4"
    assert vol_class([0.2, 0.2, 0.2, 0.07, 0.07]) == "5_5"
    assert vol_class([0.2, 0.2, 0.06, 0.01, 0.01]) == "5_3"
    assert vol_class([0.2, None, 0.2, 0.2, 0.2]) == "below"


def test_pause_classes():
    assert [pause_class(d) for d in (None, 2, 3, 8, 20, 45)] == ["none", "none", "3-7", "7-14", "14-30", "30+"]


def t(ts, cid, o, side, usdc, size):
    return {"ts": ts, "type": "TRADE", "side": side, "price": usdc / size, "size": size, "usdc": usdc, "condition_id": cid, "outcome_index": o}


def test_profile_streaks_hedges_and_early_exits():
    rows, mk = [], {}
    # 6 losses in a row, then 4 wins, one bet a day, each resolved the next day
    for i in range(10):
        cid = f"m{i}"
        ts = NOW - 20 * DAY + i * DAY
        rows.append(t(ts, cid, 0, "BUY", 50, 100))
        mk[cid] = (ts + DAY // 2, [0.0, 1.0] if i < 6 else [1.0, 0.0])
    # a hedge: both outcomes of one market; and a sale at 1c above the buy price (does not pay a copy)
    rows += [t(NOW - 5 * DAY, "h", 0, "BUY", 30, 100), t(NOW - 5 * DAY, "h", 1, "BUY", 30, 100),
             t(NOW - 4 * DAY, "x", 0, "BUY", 50, 100), t(NOW - 3 * DAY, "x", 0, "SELL", 51, 100)]
    rows.sort(key=lambda r: r["ts"])
    pos, _ = positions(rows, mk)
    buys = sorted((r["ts"], r["usdc"], r["price"], r["condition_id"], r["outcome_index"]) for r in rows if r["side"] == "BUY")
    p = Profile(pos, mk, buys, rows[0]["ts"]).at(NOW)
    assert p["streak5"] == 1 and p["streak_max"] == 6
    assert p["hedge_90"] == pytest.approx(60 / 610, abs=1e-4)
    assert p["bad_exit_90"] == pytest.approx(1 / 11, abs=1e-4)
    assert p["win_rate"] == pytest.approx(5 / 11, abs=1e-4)  # 4 wins + the $1 sale
    assert p["dd_bets"] == pytest.approx(6.0)  # six $50 losses / a typical $50 bet


def test_score_adds_the_points_of_each_class():
    model = {"base": -10.0, "weights": {"pattern": {"points": {"all": 30.0}}, "streak": {"points": {"2 or less": 5.0}}}}
    assert score({"pattern": "all", "streak": "2 or less", "age": "90+ days"}, model) == 25.0


def test_every_profile_falls_in_a_listed_class():
    e = {"z": None, "money_z": 7.0, "finished": 80, "age_days": 20, "share_95": 0.1}
    prof = {"pnl_w": [-1, 5, 5, 5, 5], "ret_w": [-0.01, 0.06, 0.06, 0.06, 0.03], "ret_last25": 0.07, "active_w": [1, 1, 1, 0.6, 0.5], "win_rate": 0.65, "dd_bets": 4,
            "hedge_90": 0.0, "bad_exit_90": None, "streak5": 0, "streak_max": 3, "pause_class": "7-14"}
    cls = classes_of(e, prof)
    assert all(cls[m] in CLASSES[m][2] for m in CLASSES)
    assert cls["pattern"] == "dip" and cls["vol"] == "below"
    assert cls["evidence"] == "z 5-10" and cls["exits"] == "n/a" and cls["streak"] == "3"
