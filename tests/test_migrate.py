"""Export / restore for a server move (wallet_tracker/migrate.py): every kept file comes back identical, the histories
decode to the same rows, and nothing in the source folder is changed."""
import json
import sqlite3
import zlib

import pytest

from wallet_tracker.history.delta import Delta
from wallet_tracker.history.universe import History, decode_rows
from wallet_tracker.migrate import export, pack_blob, restore, unpack_blob

CID_A = "0x" + "a1" * 32
CID_B = "0x" + "b2" * 32


def act(ts, cid, typ="TRADE", side="BUY", price=0.5312, size=10.0, usdc=5.312, o=0):
    return {"timestamp": ts, "type": typ, "side": side, "price": price, "size": size, "usdc_size": usdc, "condition_id": cid,
            "outcome_index": o, "title": f"T {cid[:6]}", "slug": "s", "event_slug": "e"}


def make_data(d):
    h = History(d / "history_full.db")
    h.save("0x" + "1" * 40, [act(100, CID_A), act(200, CID_B, side="SELL"), act(300, "", typ="REFERRAL_REWARD", side="", o=None),
                             act(400, CID_A, typ="REDEEM", side="", price=0, o=None)], capped=False, now=1000)
    h.save("0x" + "2" * 40, [act(150, CID_B, price=0.12345678)], capped=True, now=1100)
    h.save("0x" + "3" * 40, [act(160, "", typ="YIELD", side="", o=None)], capped=False, now=1200)  # no markets at all
    h.skip("0x" + "4" * 40, "rebate earner (42% of PnL)", 1300)
    h.fail("0x" + "5" * 40, "HTTP 500", 1300)
    h.db.close()
    dl = Delta(d / "history_delta.db")
    dl.db.execute("INSERT INTO sync (wallet, synced_to, changed_at) VALUES (?,?,?)", ("0x" + "1" * 40, 5000, 4000))
    dl.db.execute("INSERT INTO market_ids VALUES (1, ?, 0)", (CID_A,))
    dl.db.execute("INSERT INTO delta VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", ("0x" + "1" * 40, 4500, "TRADE", "BUY", 0.4, 2, 0.8, 1, 0, "0xtx", "tok", 0))
    dl.db.commit()
    dl.db.close()
    for name in ("tracker.db", "m0112.db", "resolutions.db"):
        c = sqlite3.connect(d / name)
        c.execute("CREATE TABLE markets (condition_id TEXT PRIMARY KEY, closed_ts INTEGER, prices TEXT)")
        c.execute("INSERT INTO markets VALUES (?, 10, '[1,0]')", (CID_A,))
        c.commit()
        c.close()
    (d / "refresh_state.json").write_text(json.dumps({"watermark": 3999}))
    (d / "proxy.txt").write_text("host:1:user:secret")
    (d / "timeline.db").write_bytes(b"")


def table(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def test_pack_blob_round_trip_keeps_the_json_and_unknown_markets():
    from compression import zstd

    raw = json.dumps({"cids": [CID_A, CID_B], "r": [[1, 0, 1, 0.5, 2.0, 1.0, 0, 0], [2, "REFERRAL_REWARD", -1, 0, 0, 3.0, -1, None]]},
                     separators=(",", ":")).encode()
    packed = pack_blob(zlib.compress(raw, 6), {CID_A: 7}, zstd.ZstdCompressor(level=9))  # CID_B is not in the table
    assert zlib.decompress(unpack_blob(packed, {7: CID_A}.__getitem__)) == raw
    assert pack_blob(b"", {}, None) == b"" and unpack_blob(b"", None) == b""


def test_export_then_restore_gives_back_every_kept_file(tmp_path):
    src, bundle, dst = tmp_path / "data", tmp_path / "bundle", tmp_path / "new" / "data"
    src.mkdir()
    make_data(src)
    before = {p.name: p.read_bytes() for p in src.iterdir() if p.is_file() and not p.name.endswith(("-wal", "-shm"))}
    man = export(src, bundle, procs=2, log=lambda *a: None)
    # the source is only read
    assert {p.name: p.read_bytes() for p in src.iterdir() if p.is_file() and not p.name.endswith(("-wal", "-shm"))} == before
    assert "proxy.txt" in man["skipped"] and not (bundle / "proxy.txt").exists()
    assert "timeline.db" in man["skipped"]
    assert man["files"]["history_full.db"]["wallets"] == 5 and man["files"]["history_full.db"]["rows"] == 6

    restore(bundle, dst, procs=2, log=lambda *a: None)
    q = "SELECT wallet, fetched_at, first_ts, last_ts, rows, capped, counts, error, skipped FROM hist ORDER BY wallet"
    assert table(dst / "history_full.db", q) == table(src / "history_full.db", q)
    a = dict(table(src / "history_full.db", "SELECT wallet, data FROM hist"))
    b = dict(table(dst / "history_full.db", "SELECT wallet, data FROM hist"))
    for w, blob in a.items():
        assert (decode_rows(b[w]) if b[w] else []) == (decode_rows(blob) if blob else []), w
    m = "SELECT * FROM market_meta ORDER BY condition_id"
    assert table(dst / "history_full.db", m) == table(src / "history_full.db", m)
    for name, sql in [("history_delta.db", "SELECT * FROM delta"), ("history_delta.db", "SELECT * FROM sync"),
                      ("tracker.db", "SELECT * FROM markets"), ("m0112.db", "SELECT * FROM markets")]:
        assert table(dst / name, sql) == table(src / name, sql)
    assert json.loads((dst / "refresh_state.json").read_text()) == {"watermark": 3999}
    # the dropped index comes back when the sync process opens the file
    Delta(dst / "history_delta.db").db.close()
    assert table(dst / "history_delta.db", "SELECT name FROM sqlite_master WHERE name='delta_ts'")

    with pytest.raises(SystemExit):  # never overwrites
        restore(bundle, dst, procs=1, log=lambda *a: None)
