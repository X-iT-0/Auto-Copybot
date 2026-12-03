"""refresh: the wallets whose history gained rows are recalculated from snapshot plus new rows, and only those."""
import json
import sqlite3
import time

from wallet_tracker.history.delta import DELTA_FILE, Delta, HistoryReader, stamps
from wallet_tracker.history.refresh import Refresher
from wallet_tracker.history.universe import History

A, B = "0x" + "a" * 40, "0x" + "b" * 40
CID = "0x" + "11" * 32


def act(ts, tx, side="BUY", price=0.4, size=100.0):
    return {"timestamp": ts, "type": "TRADE", "side": side, "price": price, "size": size, "usdc_size": price * size,
            "condition_id": CID, "outcome_index": 0, "transaction_hash": tx, "token_id": "tok", "title": "", "slug": "", "event_slug": ""}


def setup(tmp_path):
    now = int(time.time())
    h = History(tmp_path / "history_full.db")
    h.save(A, [act(now - 5 * 86400 + i, f"0xa{i}") for i in range(3)], capped=False, now=now - 4 * 86400)
    h.save(B, [act(now - 5 * 86400, "0xb1")], capped=False, now=now - 4 * 86400)
    h.db.close()
    for name in ("m0112.db", "tracker.db", "resolutions.db"):
        c = sqlite3.connect(tmp_path / name)
        c.execute("CREATE TABLE markets (condition_id TEXT PRIMARY KEY, closed_ts INTEGER, prices TEXT)")
        c.commit()
        c.close()
    (tmp_path / "copy_weights.json").write_text(json.dumps({"fitted_at": 1, "picks": 10, "base": 0.0, "weights": {}}))
    d = Delta(tmp_path / DELTA_FILE)
    d.append(A, [act(now - 3600, "0xnew1"), act(now - 1800, "0xnew2")], now - 60)
    d.append(B, [], now - 60)  # pulled, nothing new: not changed
    return d, now


def test_one_round_recalculates_only_the_changed_wallets_from_snapshot_plus_new_rows(tmp_path):
    d, now = setup(tmp_path)
    changed = d.changed_since(0)
    assert [w for w, _ in changed] == [A]
    ver = HistoryReader(tmp_path / "history_full.db").version(A)
    assert ver == changed[0][1] and stamps(tmp_path)[A] == ver
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})  # only the 15-minute part in this test
    stats = r.round(now)
    assert stats["wallets"] == 1 and stats["built"] == 1 and stats["errors"] == 0
    b = sqlite3.connect(tmp_path / "brackets.db")
    (orders, hist_at), = b.execute("SELECT orders, hist_at FROM brackets WHERE wallet=?", (A,))
    assert orders == 5 and hist_at == ver  # 3 snapshot buys + 2 new ones, stamped with the new version
    assert b.execute("SELECT COUNT(*) FROM brackets WHERE wallet=?", (B,)).fetchone()[0] == 0
    t = sqlite3.connect(tmp_path / "timeline.db")
    assert t.execute("SELECT hist_at FROM timeline WHERE wallet=?", (A,)).fetchone()[0] == ver
    c = sqlite3.connect(tmp_path / "candidates.db")
    assert c.execute("SELECT value FROM meta WHERE key='refreshed_at'").fetchone()[0] == str(now)
    # the next round has nothing to do until a pull stores rows again
    assert r.round(now + 900)["wallets"] == 0
    d.append(A, [act(now + 100, "0xnew3")], now + 200)
    with d.db:  # the rounds above ran on a test clock ahead of the wall clock: stamp the change after them
        d.db.execute("UPDATE sync SET changed_at = ? WHERE wallet=?", (now + 1000, A))
    assert r.round(now + 1800)["wallets"] == 1
    for con in (b, t, c):
        con.close()


def test_a_full_brackets_run_afterwards_skips_what_refresh_built(tmp_path):
    from wallet_tracker.history import brackets

    d, now = setup(tmp_path)
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})
    r.round(now)
    assert brackets.run(tmp_path, procs=1)["todo"] == 1  # only B, which refresh had no reason to build


CID2 = "0x" + "22" * 32


def resolve(tmp_path, cid, prices):
    """A result as the tracker stores it (copy checks and the model write resolved markets to their markets tables)."""
    c = sqlite3.connect(tmp_path / "tracker.db")
    with c:
        c.execute("INSERT OR REPLACE INTO markets VALUES (?,?,?)", (cid, int(time.time()), json.dumps(prices)))
    c.close()


def test_a_resolution_recalculates_the_holders_that_did_not_trade_and_queues_their_redeem_pulls(tmp_path):
    from wallet_tracker.history.positions import FOLLOWUPS, Positions, build

    d, now = setup(tmp_path)
    assert build(tmp_path, procs=1, log=lambda *a, **k: None)["written"] == 2
    px = Positions(tmp_path, readonly=True)
    assert px.holders([CID]) == {A, B}  # both hold the market; B has not traded since its download
    px.close()
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})
    assert r.round(now)["holders"] == 0  # A changed (new rows); no results yet
    b = sqlite3.connect(tmp_path / "brackets.db")
    assert b.execute("SELECT COUNT(*) FROM brackets WHERE wallet=?", (B,)).fetchone()[0] == 0

    resolve(tmp_path, CID, [1.0, 0.0])  # outcome 0 won: B's 100 shares at 0.40 paid $100
    stats = r.round(now + 900)
    assert stats["resolved"] == 1 and stats["holders"] == 2 and stats["built"] == 2
    (pnl,) = b.execute("SELECT pnl FROM brackets WHERE wallet=?", (B,)).fetchone()
    assert abs(pnl - 60.0) < 1e-6  # settled by the new result, with no new row in B's history
    px = Positions(tmp_path, readonly=True)
    assert px.holders([CID]) == set()  # settled: no longer open
    assert sorted(px.due_followups(0, now + 10**7)) == sorted((now + 900 + f, w) for w in (A, B) for f in FOLLOWUPS)
    px.close()
    assert r.round(now + 1800)["holders"] == 0  # acted on once
    b.close()


def test_a_redeem_in_the_new_rows_names_a_result_for_the_markets_tables_and_the_next_round_acts_on_it(tmp_path):
    from wallet_tracker.history.positions import Positions, build

    d, now = setup(tmp_path)
    h = History(tmp_path / "history_full.db")
    c = "0x" + "c" * 40
    h.save(c, [{**act(now - 5 * 86400, "0xc1"), "condition_id": CID2, "outcome_index": 1}], capped=False, now=now - 4 * 86400)
    h.db.close()
    build(tmp_path, procs=1, log=lambda *a, **k: None)
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})
    r.round(now)
    # A redeems outcome 0 of CID2 at $1 a share: the market resolved for outcome 0, so holder c (outcome 1) lost
    d.append(A, [{**act(now - 100, "0xr1"), "type": "REDEEM", "side": "", "price": 0, "size": 50.0, "usdc_size": 50.0,
                  "condition_id": CID2, "outcome_index": 0}], now - 50)
    with d.db:
        d.db.execute("UPDATE sync SET changed_at = ? WHERE wallet=?", (now + 1000, A))
    assert r.round(now + 1800)["learned"] == 1
    rs = sqlite3.connect(tmp_path / "resolutions.db")
    assert json.loads(rs.execute("SELECT prices FROM markets WHERE condition_id=?", (CID2,)).fetchone()[0]) == [1.0, 0.0]
    rs.close()
    stats = r.round(now + 2700)
    assert stats["resolved"] == 1 and stats["holders"] == 1
    b = sqlite3.connect(tmp_path / "brackets.db")
    assert abs(b.execute("SELECT pnl FROM brackets WHERE wallet=?", (c,)).fetchone()[0] + 40.0) < 1e-6
    b.close()
    px = Positions(tmp_path, readonly=True)
    assert px.holders([CID2]) == set()
    px.close()


def test_a_mark_lowered_during_a_round_is_kept(tmp_path):
    from wallet_tracker.history.positions import Positions

    d, now = setup(tmp_path)
    r = Refresher(tmp_path, procs=1, log=lambda *a, **k: None)
    r.save({"ranks_at": now + 10**6, "nightly_at": now + 10**6})
    r.round(now)
    resolve(tmp_path, CID, [1.0, 0.0])
    real = r.recalc

    def recalc(*a, **k):  # a build ends during the round and moves the marks back
        px = Positions(tmp_path)
        px.set_meta("marks", {"tracker.db": -1, "m0112.db": -1, "resolutions.db": -1})
        px.close()
        return real(*a, **k)

    r.recalc = recalc
    r.round(now + 900)
    px = Positions(tmp_path, readonly=True)
    assert px.get_meta("marks")["tracker.db"] == -1
    px.close()
