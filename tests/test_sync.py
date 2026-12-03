"""The sync process: trades seen by the tracker pull a wallet's new rows; unknown wallets get their whole history."""
import collections
import sqlite3

from wallet_tracker.history.delta import OVERLAP, HistoryReader
from wallet_tracker.history.sync import DELAY_TRADE, LEASE, PRI_NEW, Syncer
from wallet_tracker.history.universe import History

A, B, NEW, REB, EMPTY, FAIL = ("0x" + c * 40 for c in "abcdef")
CID = "0x" + "11" * 32


def act(ts, tx, price=0.5, size=10.0):
    return {"timestamp": ts, "type": "TRADE", "side": "BUY", "price": price, "size": size, "usdc_size": price * size,
            "condition_id": CID, "outcome_index": 0, "transaction_hash": tx, "token_id": "tok", "title": "", "slug": "", "event_slug": ""}


class FakeApi:
    """/activity per wallet, newest first, cursor-paged; rebate shares for rule R."""

    def __init__(self, rows: dict, page=2, rebate=None, fail=()):
        self.rows, self.page, self.rebate, self.fail = rows, page, rebate or {}, set(fail)
        self.calls = []

    def pages(self, path, user, start=1, end=None):
        self.calls.append((user, start, end))
        if user in self.fail:
            raise RuntimeError("api down")
        rs = sorted((r for r in self.rows.get(user, []) if r["timestamp"] >= start and (end is None or r["timestamp"] <= end)),
                    key=lambda r: -r["timestamp"])
        for i in range(0, max(len(rs), 1), self.page):
            yield rs[i:i + self.page]

    def user_stats(self, user):
        share = self.rebate.get(user, 0.0)
        return {"all_time_pnl": {"maker_rebate": share * 100, "taker_rebate": 0, "realized_pnl": (1 - share) * 100}}


def setup(tmp_path, api_rows, trades, **kw):
    h = History(tmp_path / "history_full.db")
    h.save(A, [act(100, "0x1"), act(200, "0x2")], capped=False, now=1000)
    h.save(B, [act(150, "0xb1")], capped=False, now=1000)
    h.skip(REB, "rebate earner (9% of PnL)", 1000)
    h.save(EMPTY, [], capped=False, now=1000)
    h.fail(FAIL, "gave up", 1000)
    h.db.close()
    t = sqlite3.connect(tmp_path / "tracker.db")
    t.execute("CREATE TABLE wallets (wallet TEXT PRIMARY KEY, last_trade_ts INTEGER)")
    t.executemany("INSERT INTO wallets VALUES (?,?)", trades.items())
    t.commit()
    t.close()
    api = FakeApi(api_rows, **kw)
    return Syncer(tmp_path, api, threads=2), api


def due(s, w):
    return s.delta.db.execute("SELECT next_due, reason, priority FROM sync WHERE wallet=?", (w,)).fetchone()


def test_scan_queues_trades_after_the_snapshot_and_unknown_wallets(tmp_path):
    s, _ = setup(tmp_path, {}, {A: 1500, B: 900, NEW: 1600, REB: 1700})
    found = s.scan_trades(now=2000)
    assert found == {"trade": 1, "current": 1, "new": 1, "skipped": 1}
    assert due(s, A) == (2000 + DELAY_TRADE, "trade", 1)
    assert due(s, B) is None  # its trade at 900 is inside the snapshot of 1000
    assert due(s, NEW) == (2000, "new", PRI_NEW)
    assert due(s, REB) is None  # rule R
    assert s.delta.get_meta("trade_watermark") == 1700
    # a later trade never pushes a queued pull back: a busy wallet is pulled once per DELAY_TRADE
    t = sqlite3.connect(tmp_path / "tracker.db")
    t.execute("UPDATE wallets SET last_trade_ts = 1900 WHERE wallet=?", (A,))
    t.commit()
    s.scan_trades(now=2050)
    assert due(s, A)[0] == 2000 + DELAY_TRADE


def run_due(s, now):
    for row in s.claim(now, 50):
        s.work(row, now + LEASE)


def test_pulls_store_new_rows_once_and_new_wallets_get_their_whole_history(tmp_path):
    api_a = [act(100, "0x1"), act(200, "0x2"), act(990, "0x3"), act(1400, "0x4"), act(1500, "0x5")]
    api_new = [act(10, "0xn1"), act(20, "0xn2"), act(1600, "0xn3")]
    s, api = setup(tmp_path, {A: api_a, NEW: api_new}, {A: 1500, NEW: 1600})
    s.scan_trades(now=2000)
    run_due(s, now=2000 + DELAY_TRADE)
    assert (A, 1000 - OVERLAP, None) in api.calls  # from the snapshot, minus the overlap
    assert (NEW, 1, None) in api.calls  # the whole history
    r = HistoryReader(tmp_path / "history_full.db")
    assert [x["ts"] for x in r.rows(A)] == [100, 200, 990, 1400, 1500]  # 990 was late-indexed: kept, nothing doubled
    assert [x["ts"] for x in r.rows(NEW)] == [10, 20, 1600]
    assert due(s, A)[0] is None and due(s, NEW)[0] is None
    # the next pull of A starts at its last pull, minus the overlap
    t = sqlite3.connect(tmp_path / "tracker.db")
    t.execute("UPDATE wallets SET last_trade_ts = 99999999999 WHERE wallet=?", (A,))
    t.commit()
    api.calls.clear()
    prev = s.delta.synced_to(A)
    s.scan_trades(now=3000)
    run_due(s, now=3000 + DELAY_TRADE)
    assert api.calls[0][1] == prev - OVERLAP  # no longer from the snapshot: from the last pull, minus the overlap
    assert len(r.rows(A)) == 5


def test_a_trade_during_a_pull_keeps_the_wallet_due_and_an_unfinished_pull_comes_back(tmp_path):
    s, _ = setup(tmp_path, {A: [act(1500, "0x5")]}, {A: 1500})
    s.scan_trades(now=2000)
    t = 2000 + DELAY_TRADE
    (row,) = s.claim(t, 10)
    assert due(s, A)[0] == t + LEASE  # booked, not cleared
    s.schedule(A, t + 100, 1, "trade", 1000)  # the tracker saw another trade meanwhile
    s.work(row, t + LEASE)
    assert due(s, A)[0] == t + 100  # still due
    (row,) = s.claim(t + 100, 10)  # this time the process "stops" mid-pull: never finished
    assert s.claim(t + 100 + LEASE - 1, 10) == []
    assert [r["wallet"] for r in s.claim(t + 100 + LEASE, 10)] == [A]


NOW = 1_900_000_000  # backoff runs on the wall clock (a test time in the future)


def test_a_failed_pull_backs_off_and_keeps_what_was_stored(tmp_path):
    s, api = setup(tmp_path, {A: [act(1500, "0x5")]}, {A: 1500}, fail={A})
    s.scan_trades(now=2000)
    run_due(s, now=NOW)
    r = s.sync_row(A)
    assert r["tries"] == 1 and "api down" in r["last_error"] and NOW + 60 <= r["next_due"] <= NOW + 61 and r["pulled_at"] is None
    assert s.delta.synced_to(A) == 1000 and not s.inflight
    api.fail.clear()
    run_due(s, now=r["next_due"])
    r = s.sync_row(A)
    assert r["tries"] == 0 and r["last_error"] is None and s.delta.count(A) == 1


def test_failed_and_empty_downloads_are_retried_in_full_once(tmp_path):
    s, api = setup(tmp_path, {EMPTY: [act(500, "0xe")], FAIL: [act(10, "0xf1"), act(20, "0xf2")]}, {})
    assert s.seed_retries(now=2000) == {"retry": 1, "empty": 1}
    assert s.seed_retries(now=2001) == {}
    run_due(s, now=2000)
    assert {(w, st) for w, st, _ in api.calls} == {(EMPTY, 1), (FAIL, 1)}
    r = HistoryReader(tmp_path / "history_full.db")
    assert len(r.rows(FAIL)) == 2 and len(r.rows(EMPTY)) == 1


def test_rule_r_marks_a_new_rebate_earner_skipped(tmp_path):
    rows = [act(i, f"0x{i}") for i in range(1, 20)]
    s, _ = setup(tmp_path, {NEW: rows}, {NEW: 50}, page=2, rebate={NEW: 0.3})
    s.scan_trades(now=2000)
    run_due(s, now=2000)
    assert s.sync_row(NEW)["skipped"].startswith("rebate earner") and s.delta.count(NEW) == 0
    assert s.scan_trades(now=3000) == {"skipped": 1}


def test_backfill_loads_the_missing_old_rows_of_a_capped_snapshot_page_by_page(tmp_path):
    s, api = setup(tmp_path, {}, {})
    h = History(tmp_path / "history_full.db")
    h.save(A, [act(500, "0x500"), act(600, "0x600")], capped=True, now=1000)  # the oldest rows are missing
    h.db.close()
    # three identical fills at 300 split across two pages, plus the boundary second 500 (already in the snapshot)
    api.rows[A] = [act(100, "0x100"), act(300, "0xs"), act(300, "0xs"), act(300, "0xs"), act(500, "0x500"), act(600, "0x600")]
    api.page = 2
    assert s.backfill_capped() == {"wallets": 1}
    assert api.calls[-1][2] == 500  # end = the snapshot's first row
    r = HistoryReader(tmp_path / "history_full.db")
    assert [x["ts"] for x in r.rows(A)] == [100, 300, 300, 300, 500, 600]
    assert s.delta.synced_to(A) == 1000  # unchanged: the snapshot time
    assert s.backfill_capped() == {"wallets": 0}  # done once


def test_run_loop_end_to_end(tmp_path):
    s, _ = setup(tmp_path, {A: [act(1500, "0x5")], NEW: [act(5, "0xn")]}, {A: 1500, NEW: 1600})
    import wallet_tracker.history.sync as sync_mod

    old = sync_mod.DELAY_TRADE
    sync_mod.DELAY_TRADE = 0
    try:
        logs = []
        stats = s.run(duration=3, scan_every=0.5, report_every=0.5, log=lambda *a, **k: logs.append(a[0]), sweep=False)
    finally:
        sync_mod.DELAY_TRADE = old
    assert stats["full"] == 2 + 1 and stats["pulls"] == 1  # NEW, EMPTY and FAIL in full; A incrementally
    assert s.status()["pulled_ever"] == 4
    assert any("seeded" in x for x in logs)
    assert collections.Counter(x["ts"] for x in HistoryReader(tmp_path / "history_full.db").rows(A))[1500] == 1


def test_only_one_sync_process_runs_at_a_time(tmp_path):
    import threading

    from wallet_tracker.history.sync import single_instance

    first = single_instance(tmp_path)
    assert first is not None
    logs, stop = [], threading.Event()
    stop.set()  # the second one would wait; stopping it returns None
    assert single_instance(tmp_path, wait=0.01, log=lambda *a, **k: logs.append(a[0]), stop=stop) is None
    assert "another process holds history_delta.lock" in logs[0]
    first.close()
    second = single_instance(tmp_path)
    assert second is not None
    second.close()


def test_catchup_brings_every_other_wallet_up_to_date_most_recent_first_after_the_trades(tmp_path):
    import wallet_tracker.history.sync as sync_mod

    old = sync_mod.FEED_BATCH
    sync_mod.FEED_BATCH = 2
    try:
        rows = {A: [act(100, "0x1"), act(200, "0x2"), act(1500, "0x5")], B: [act(150, "0xb1"), act(1200, "0xb2")]}
        s, api = setup(tmp_path, rows, {})
        assert s.feed_sweep(2000, background=False) == 0  # the first call orders the pass
        st = s.delta.get_meta("sweep")
        assert st["pass"] == 1 and st["total"] == 4  # A, B, EMPTY, FAIL; REB is skipped by rule R
        order = [w for (w,) in s.delta.db.execute("SELECT wallet FROM sweep ORDER BY ord")]
        assert order[:2] == [A, B]  # A last traded at 200, B at 150
        s.schedule(EMPTY, 2000, 1, "trade", 1000)  # plenty due: nothing fed
        s.threads = 0
        assert s.feed_sweep(2000) == 0
        s.threads = 2
        assert s.feed_sweep(2000) == 2
        assert due(s, A) == (2000, "catchup", sync_mod.PRI_SWEEP)
        run_due(s, now=2000)
        assert [x["ts"] for x in HistoryReader(tmp_path / "history_full.db").rows(A)] == [100, 200, 1500]
        assert [x["ts"] for x in HistoryReader(tmp_path / "history_full.db").rows(B)] == [150, 1200]
        # a wallet brought up to date by a trade since the pass started is left out
        s.delta.append(FAIL, [], 2_000_000)
        s.feed_sweep(2001)
        assert s.feed_sweep(2002) == 0 and s.delta.get_meta("sweep")["done_at"] == 2002
        st = s.delta.get_meta("sweep")
        assert st["fed"] == 2 and st["fresh"] == 2  # EMPTY was pulled for its trade, FAIL brought up to date: both left out
        # the next pass starts SWEEP_EVERY after this one started, and is paced
        assert s.feed_sweep(2003) == 0 and s._building is None
        t = st["started"] + sync_mod.SWEEP_EVERY
        s.feed_sweep(t, background=False)
        assert s.delta.get_meta("sweep")["pass"] == 2
    finally:
        sync_mod.FEED_BATCH = old


def test_sweep_after_the_catchup_is_paced(tmp_path):
    import wallet_tracker.history.sync as sync_mod

    s, _ = setup(tmp_path, {}, {})
    s.delta.set_meta("sweep", {"pass": 2, "started": 10_000, "total": 4, "pos": 0, "fed": 0, "fresh": 0, "done_at": None})
    s.build_sweep()
    assert s.feed_sweep(10_000) == 0  # no time elapsed: no budget yet
    assert s.feed_sweep(10_000 + 1) == min(4, int(sync_mod.SWEEP_RATE))
    assert due(s, A)[1] == "sweep"


def test_the_pulls_refresh_asks_for_after_a_resolution_are_queued_once_when_due(tmp_path):
    from wallet_tracker.history.positions import Positions
    from wallet_tracker.history.sync import PRI_RETRY

    s, _ = setup(tmp_path, {}, {})
    px = Positions(tmp_path)
    px.add_followups([A, NEW], 1000)  # due 4600, 87400, 605800
    px.close()
    s.delta.set_meta("followup_watermark", 1000)
    assert s.scan_followups(4000) == 0
    assert s.scan_followups(5000) == 2
    assert due(s, A) == (4600, "resolved", PRI_RETRY)
    assert s.delta.db.execute("SELECT synced_to FROM sync WHERE wallet=?", (NEW,)).fetchone()[0] == 0  # no snapshot
    assert s.scan_followups(6000) == 0  # read once
