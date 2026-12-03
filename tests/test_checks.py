"""The daily data checks (step 6): each finds what it is meant to find, and the results reach /api/health."""
import json
import sqlite3

from fastapi.testclient import TestClient

from wallet_tracker.history.checks import Checks, check_counters, check_rows, check_staleness, check_stream, run_all
from wallet_tracker.history.delta import DELTA_FILE, Delta
from wallet_tracker.history.universe import History
from wallet_tracker.server.app import create_app

A, B, C, R = ("0x" + c * 40 for c in "abcd")
CID = "0x" + "11" * 32
NOW = 23 * 86400 + 8000  # the midnight before NOW - 7000 (the downloads) comes after every trade


def act(ts, tx, side="BUY", size=10.0):
    return {"timestamp": ts, "type": "TRADE", "side": side, "price": 0.5, "size": size, "usdc_size": 0.5 * size,
            "condition_id": CID, "outcome_index": 0, "transaction_hash": tx, "token_id": "tok", "title": "", "slug": "", "event_slug": ""}


API = {A: [act(NOW - 9000, "0x1"), act(NOW - 8100, "0x2")], B: [act(NOW - 9000, "0xb1"), act(NOW - 8500, "0xb2")], C: [act(NOW - 9000, "0xc1")]}


class FakeApi:
    def pages(self, path, user, start=1, end=None):
        yield sorted(API.get(user, []), key=lambda r: -r["timestamp"])

    def user_pnl(self, user):
        day = (NOW - 7000) // 86400 * 86400
        n = {A: 2, B: 3, C: 1}[user]  # B: Polymarket counts 3 trades, we hold 2
        return [{"timestamp": day, "trade_count": n, "volume_usdc": 5.0 * n}]


def setup(tmp_path):
    h = History(tmp_path / "history_full.db")
    h.save(A, API[A], capped=False, now=NOW - 7000)
    h.save(B, API[B][:1], capped=False, now=NOW - 8800)  # B's second trade came after the download
    h.save(C, API[C], capped=False, now=NOW - 7000)
    h.skip(R, "rebate earner (9% of PnL)", NOW - 7000)
    h.db.close()
    d = Delta(tmp_path / DELTA_FILE)
    d.append(B, API[B][1:], NOW - 7000)  # sync brought B up to date
    t = sqlite3.connect(tmp_path / "tracker.db")
    t.execute("CREATE TABLE wallets (wallet TEXT PRIMARY KEY, last_trade_ts INTEGER)")
    t.executemany("INSERT INTO wallets VALUES (?,?)", [(A, NOW - 8000), (B, NOW - 8500), (C, NOW - 4000), (R, NOW - 4000)])
    t.commit()
    t.close()
    c = sqlite3.connect(tmp_path / "candidates.db")
    c.execute("CREATE TABLE candidates (wallet TEXT PRIMARY KEY, status TEXT)")
    c.executemany("INSERT INTO candidates VALUES (?,?)", [(A, "copy"), (C, "observe")])
    c.commit()
    c.close()
    return d


def test_rows_match_the_api_for_snapshot_plus_sync_rows(tmp_path):
    setup(tmp_path)
    r = check_rows(tmp_path, FakeApi(), n=10, seed=1)
    assert r["ok"] and r["wallets"] == 3 and r["missing"] == 0 and r["extra"] == 0 and r["rows"] == 5
    API[C].append(act(NOW - 8000, "0xc2"))  # a row the stored history lacks
    try:
        r = check_rows(tmp_path, FakeApi(), n=10, seed=1)
    finally:
        API[C].pop()
    assert not r["ok"] and r["missing"] == 1 and [m["wallet"] for m in r["mismatched"]] == [C]


def test_counters_list_the_wallets_with_fewer_trades_than_polymarket_counts(tmp_path):
    setup(tmp_path)
    r = check_counters(tmp_path, FakeApi(), n=10, seed=1)
    assert r["bands"] == {"exact": 2, "fewer": 1}
    assert [f["wallet"] for f in r["fewer"]] == [B] and r["ok"]  # one is within the allowance (a counting difference)


def test_stream_finds_a_trade_sync_has_not_reached_and_leaves_out_rule_r(tmp_path):
    setup(tmp_path)
    r = check_stream(tmp_path, NOW)
    assert r["wallets"] == 3 and r["missed"] == 1 and r["examples"][0]["wallet"] == C  # C traded after its download


def test_staleness_flags_only_a_list_wallet_behind_a_trade(tmp_path):
    setup(tmp_path)
    r = check_staleness(tmp_path, NOW)
    assert r["list_wallets"] == 2 and r["ages"]["1h_to_1d"] == 2
    assert r["behind_trade"] == [C] and not r["ok"]


def test_results_are_stored_and_served(tmp_path):
    setup(tmp_path)
    run_all(tmp_path, client=FakeApi(), log=lambda *a, **k: None)
    ck = Checks(tmp_path)
    assert ck.last_at() > 0 and set(ck.latest()) == {"rows", "counters", "staleness", "stream"}
    ck.close()
    site = tmp_path / "site"  # the app opens its own tracker.db; give it a folder holding only the results
    site.mkdir()
    (site / "checks.db").write_bytes((tmp_path / "checks.db").read_bytes())
    api = TestClient(create_app(site / "tracker.db", auth=False))
    h = api.get("/api/health").json()
    assert h["checks"]["rows"]["ok"] is True and "summary" in h["checks"]["stream"]  # run_all uses the real clock
    assert h["sync"] is None and h["checks"]["counters"]["result"]["fewer"][0]["wallet"] == B
    json.dumps(h)
