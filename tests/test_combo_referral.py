"""Step 7: combo (parlay) markets are measured per wallet (G9); referral rewards count in no figure at all (G8, user's
rule of 2 Dec 2026), and the wallets that have them are recalculated through refresh's queue."""
import json
import sqlite3
import time

from wallet_tracker.copycheck.walkforward import combo_share
from wallet_tracker.history.delta import is_combo
from wallet_tracker.history.positions import Positions
from wallet_tracker.history.refresh import Refresher, wallets_with_type
from wallet_tracker.history.timeline import build, positions

DAY = 86400
PLAIN = "0x" + "12" * 32
COMBO = "0x" + "34" * 22 + "0" * 20  # combo markets' condition ids end in a long run of zeros


def buy(ts, cid, usdc):
    return {"ts": ts, "type": "TRADE", "side": "BUY", "price": 0.5, "size": usdc * 2, "usdc": usdc, "condition_id": cid, "outcome_index": 0}


def test_combo_share_is_the_share_of_buy_money_in_combo_markets_over_the_last_30_days():
    assert is_combo(COMBO) and not is_combo(PLAIN)
    now = 100 * DAY
    rows = [buy(now - 60 * DAY, COMBO, 1000), buy(now - 5 * DAY, PLAIN, 300), buy(now - 2 * DAY, COMBO, 100)]
    assert combo_share(rows, now) == 0.25  # the old combo buy is outside the window
    assert combo_share(rows[:1], now) == 1.0  # nothing in 30 days: all its buys
    assert combo_share([], now) is None


def test_referral_rewards_count_in_no_figure():
    ref = {"ts": 2 * DAY, "type": "REFERRAL_REWARD", "side": "", "price": 0, "size": 0, "usdc": 7.5, "condition_id": "", "outcome_index": None}
    rewd = {**ref, "ts": 3 * DAY, "type": "REWARD", "usdc": 1.25}
    rows = [buy(DAY, PLAIN, 10), ref, rewd]
    pos, other = positions(rows, {})
    assert other == {3: 1.25}  # rewards stay other income; referral rewards are dropped
    rep = build("0x" + "c" * 40, rows, {}, now=10 * DAY)
    assert rep["windows"]["all"]["other_income"] == 1.25 and rep["windows"]["all"]["pnl"] == 0


def test_a_queued_wallet_is_recalculated_once_although_its_history_did_not_change(tmp_path):
    from wallet_tracker.history.universe import History

    w, other = "0x" + "a" * 40, "0x" + "b" * 40
    now = int(time.time())
    h = History(tmp_path / "history_full.db")
    h.save(w, [{"timestamp": now - 5 * DAY, "type": "TRADE", "side": "BUY", "price": 0.5, "size": 20, "usdc_size": 10, "condition_id": PLAIN,
                "outcome_index": 0, "transaction_hash": "0x1", "token_id": "t", "title": "", "slug": "", "event_slug": ""},
               {"timestamp": now - 4 * DAY, "type": "REFERRAL_REWARD", "usdc_size": 7.5, "transaction_hash": "0x2"}], capped=False, now=now - 3 * DAY)
    h.save(other, [{"timestamp": now - 5 * DAY, "type": "TRADE", "side": "BUY", "price": 0.5, "size": 20, "usdc_size": 10, "condition_id": PLAIN,
                    "outcome_index": 0, "transaction_hash": "0x3", "token_id": "t", "title": "", "slug": "", "event_slug": ""}], capped=False, now=now - 3 * DAY)
    h.db.close()
    for name in ("m0112.db", "tracker.db", "resolutions.db"):
        c = sqlite3.connect(tmp_path / name)
        c.execute("CREATE TABLE markets (condition_id TEXT PRIMARY KEY, closed_ts INTEGER, prices TEXT)")
        c.commit()
        c.close()
    (tmp_path / "copy_weights.json").write_text(json.dumps({"fitted_at": 1, "picks": 10, "base": 0.0, "weights": {}}))
    assert wallets_with_type(tmp_path, "REFERRAL_REWARD") == [w]
    px = Positions(tmp_path)
    assert px.queue([w], "type REFERRAL_REWARD") == 1
    px.close()
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})
    stats = r.round(now)
    assert stats["queued"] == 1 and stats["built"] == 1
    t = sqlite3.connect(tmp_path / "timeline.db")
    (rep,) = t.execute("SELECT report FROM timeline WHERE wallet=?", (w,)).fetchone()
    t.close()
    assert json.loads(rep)["windows"]["all"]["other_income"] == 0  # the referral reward counts nowhere
    assert r.round(now + 900)["wallets"] == 0  # taken off the queue
