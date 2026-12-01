from wallet_tracker.history.resolutions import decide
from wallet_tracker.history.timeline import positions


def test_decide_winner_split_and_unclear():
    assert decide({0: [1.0, 5, 3]}) == [1.0, 0.0]
    assert decide({1: [0.999, 5, 1], 0: [0.0, 6, 2]}) == [0.0, 1.0]
    assert decide({0: [0.5, 5, 1], 1: [0.5, 5, 1]}) == [0.5, 0.5]
    assert decide({0: [0.7, 5, 1]}) is None


def test_loser_that_never_redeemed_is_settled_by_the_resolution_table():
    rows = [{"ts": 1, "type": "TRADE", "side": "BUY", "price": 0.8, "size": 100, "usdc": 80, "condition_id": "m", "outcome_index": 1}]
    pos, _ = positions(rows, {})
    assert pos[0]["pnl"] is None  # without the table: stuck "open"
    pos, _ = positions(rows, {"m": (10, decide({0: [1.0, 10, 4]}))})
    assert pos[0]["pnl"] == -80 and pos[0]["settled"] == "market"
