"""history_delta.db: rows after the snapshot, stored once, merged with the snapshot (docs/WALLET-TRACKER-DOCS.md, Part 5, step 1)."""
import sqlite3

import pytest

from wallet_tracker.history.delta import OVERLAP, Delta, HistoryReader, is_combo, merge
from wallet_tracker.history.universe import History, decode_rows

W = "0x" + "ab" * 20
CID = "0x" + "11" * 32
COMBO = "0x033c1f73976165d037ad8a71146348a68f" + "0" * 30


def act(ts, tx, side="BUY", price=0.5, size=10.0, cid=CID, o=0, typ="TRADE", token="t0"):
    """One raw /activity row, as the API returns it."""
    return {"timestamp": ts, "type": typ, "side": side, "price": price, "size": size, "usdc_size": round(price * size, 6),
            "condition_id": cid, "outcome_index": o, "transaction_hash": tx, "token_id": token, "title": "x", "slug": "x", "event_slug": "x"}


def test_overlapping_pulls_store_each_row_once(tmp_path):
    d = Delta(tmp_path / "d.db")
    assert d.append(W, [act(100, "0x1"), act(200, "0x2")], pulled_to=250) == 2
    # the next pull starts OVERLAP before synced_to, so it returns 0x2 again, plus one new row
    assert d.append(W, [act(200, "0x2"), act(300, "0x3")], pulled_to=350) == 1
    assert [r["tx_hash"] for r in d.rows(W)] == ["0x1", "0x2", "0x3"]


def test_identical_fills_in_one_transaction_are_all_kept_and_not_doubled_by_a_repeat_pull(tmp_path):
    d = Delta(tmp_path / "d.db")
    same = [act(100, "0xf"), act(100, "0xf"), act(100, "0xf")]
    assert d.append(W, same, pulled_to=150) == 3
    assert d.append(W, same + [act(120, "0xg")], pulled_to=200) == 1
    assert d.count(W) == 4


def test_synced_to_only_moves_forward(tmp_path):
    d = Delta(tmp_path / "d.db")
    assert d.synced_to(W) is None
    assert d.start_for(W, fetched_at=1000) == 1000 - OVERLAP  # no pull yet: from the snapshot
    d.append(W, [], pulled_to=2000)  # an empty pull still proves the history complete to 2000
    assert d.synced_to(W) == 2000 and d.start_for(W, 1000) == 2000 - OVERLAP
    d.append(W, [act(1500, "0x1")], pulled_to=1800)  # an older pull finishing late never moves it back
    assert d.synced_to(W) == 2000
    assert d.start_for(W, fetched_at=5000) == 5000 - OVERLAP  # a newer snapshot wins


def test_a_failed_pull_stores_nothing_and_keeps_synced_to(tmp_path):
    d = Delta(tmp_path / "d.db")
    d.append(W, [act(100, "0x1")], pulled_to=200)
    bad = act(300, "0x3")
    del bad["timestamp"]
    with pytest.raises(KeyError):
        d.append(W, [act(250, "0x2"), bad], pulled_to=400)
    assert d.synced_to(W) == 200 and d.count(W) == 1
    # a database error inside the transaction rolls back too, market ids included
    d.db.execute("CREATE TRIGGER boom BEFORE INSERT ON delta WHEN NEW.ts = 999 BEGIN SELECT RAISE(ABORT, 'boom'); END")
    with pytest.raises(sqlite3.IntegrityError):
        d.append(W, [act(500, "0x5", cid="0x" + "22" * 32), act(999, "0x9")], pulled_to=1000)
    assert d.synced_to(W) == 200 and d.count(W) == 1
    assert d.db.execute("SELECT COUNT(*) FROM market_ids").fetchone()[0] == 1
    d.db.execute("DROP TRIGGER boom")
    assert d.append(W, [act(500, "0x5", cid="0x" + "22" * 32)], pulled_to=1000) == 1
    assert d.rows(W)[-1]["condition_id"] == "0x" + "22" * 32


def test_markets_are_shared_and_tokens_map_stream_rows_to_an_outcome(tmp_path):
    d = Delta(tmp_path / "d.db")
    d.append(W, [act(100, "0x1", token="tokA", o=1)], pulled_to=200)
    d.append("0x" + "cd" * 20, [act(100, "0x2", token="tokB", o=0), act(110, "0x3", cid=COMBO, token="tokC", o=1)], pulled_to=200)
    assert d.db.execute("SELECT COUNT(*) FROM market_ids").fetchone()[0] == 2
    assert d.token("tokA") == (CID, 1) and d.token("tokB") == (CID, 0) and d.token("nope") is None
    assert d.db.execute("SELECT is_combo FROM market_ids WHERE condition_id=?", (COMBO,)).fetchone()[0] == 1
    assert is_combo(COMBO) and not is_combo(CID)


def test_rows_without_a_market_or_outcome(tmp_path):
    d = Delta(tmp_path / "d.db")
    d.append(W, [act(100, "0xy", typ="YIELD", side="", cid="", o=None, token="")], pulled_to=200)
    (r,) = d.rows(W)
    assert r["type"] == "YIELD" and r["side"] == "" and r["condition_id"] == "" and r["outcome_index"] is None
    assert d.db.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 0


def snap(ts, side="BUY", price=0.5, size=10.0, o=0):
    return {"ts": ts, "type": "TRADE", "side": side, "price": price, "size": size, "usdc": round(price * size, 4), "condition_id": CID, "outcome_index": o}


def drow(ts, tx, **kw):
    r = snap(ts, **kw)
    r["tx_hash"] = tx
    return r


def test_merge_drops_the_overlap_once_and_keeps_late_rows_and_identical_fills():
    snapshot = [snap(100), snap(900), snap(900)]  # two identical fills at 900
    delta = [drow(900, "0xa"), drow(900, "0xa"), drow(900, "0xa"),  # the overlap returns three: one is new
             drow(950, "0xb", price=0.7),  # indexed late: before fetched_at, not in the snapshot
             drow(1100, "0xc")]  # after the snapshot
    out = merge(snapshot, 1000, delta)
    assert [(r["ts"], r["price"]) for r in out] == [(100, 0.5), (900, 0.5), (900, 0.5), (900, 0.5), (950, 0.7), (1100, 0.5)]
    assert merge(snapshot, 1000, []) is snapshot
    assert merge([], None, [drow(5, "0x5")])[0]["ts"] == 5  # no snapshot at all (a new wallet)


def test_reader_merges_snapshot_and_delta_and_works_without_the_delta_file(tmp_path):
    h = History(tmp_path / "history_full.db")
    h.save(W, [act(100, "0x1"), act(200, "0x2", side="SELL", price=0.6)], capped=False, now=300)
    h.db.close()
    reader = HistoryReader(tmp_path / "history_full.db")  # no delta file yet
    assert reader.delta is None and len(reader.rows(W)) == 2 and reader.as_of(W) == 300
    assert reader.rows("0x" + "99" * 20) is None

    d = Delta(tmp_path / "history_delta.db")
    d.append(W, [act(200, "0x2", side="SELL", price=0.6), act(400, "0x4")], pulled_to=500)  # pulled from 300 - OVERLAP
    d.append("0x" + "ee" * 20, [act(450, "0x9")], pulled_to=500)  # a wallet with no snapshot
    reader = HistoryReader(tmp_path / "history_full.db")
    rows = reader.rows(W.upper().replace("0X", "0x"))
    assert [(r["ts"], r["side"]) for r in rows] == [(100, "BUY"), (200, "SELL"), (400, "BUY")]
    assert set(rows[0]) >= set(decode_rows(h_blob(tmp_path))[0])  # same row format as the snapshot
    assert reader.as_of(W) == 500
    assert len(reader.rows("0x" + "ee" * 20)) == 1


def h_blob(tmp_path):
    c = sqlite3.connect(tmp_path / "history_full.db")
    return c.execute("SELECT data FROM hist").fetchone()[0]


def test_values_are_stored_exactly_so_the_overlap_matches_the_snapshot(tmp_path):
    """Real case, 2 Dec 2026: price 0.1312499992 rounds to 0.1312 in the snapshot; rounding to 6 decimals first gave 0.1313."""
    h = History(tmp_path / "history_full.db")
    row = act(100, "0x1", price=0.1312499992, size=22.857143)
    h.save(W, [row], capped=False, now=150)
    h.db.close()
    Delta(tmp_path / "history_delta.db").append(W, [row], pulled_to=200)  # the first pull overlaps the snapshot
    assert len(HistoryReader(tmp_path / "history_full.db").rows(W)) == 1


def test_one_connection_shared_by_many_threads(tmp_path):
    """Real case, 2 Dec 2026: sync threads reading synced_to while another stored a pull hit 'bad parameter or other API misuse'."""
    import threading

    d = Delta(tmp_path / "d.db")
    errors = []

    def writer(k):
        try:
            for i in range(60):
                d.append(f"0x{k:040x}", [act(i, f"0x{k}-{i}", token=f"t{k}-{i}")], pulled_to=i + 1)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def reader(k):
        try:
            for i in range(300):
                d.synced_to(f"0x{k:040x}")
                d.rows(f"0x{k:040x}")
                d.token(f"t{k}-{i % 60}")
                d.get_meta("x")
                d.count(f"0x{k:040x}")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=f, args=(k,)) for k in range(4) for f in (writer, reader)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == [] and sum(d.count(f"0x{k:040x}") for k in range(4)) == 240
