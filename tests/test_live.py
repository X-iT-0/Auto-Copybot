"""Stage 2 live view: fill decoding (checked against a real Polymarket trade), copy estimates, order books, the API."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.live import EXCHANGES, apply_book_msg, book_view, copy_estimate, decode_fill, merge_fills, topic_of
from wallet_tracker.server import create_app
from wallet_tracker.store import Store

TOKEN = 59929562306527997551901668713877862538151988055726801917969917898401687352194
USER = "0x5ca9ff4872da90ced8e5d300a20b2abbbcd4f479"
S = {"ratio": 30.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}


def log(words, maker=USER, taker=EXCHANGES[0], tx="0x6c17", idx=1):
    return {"topics": ["0xd543", "0xhash", topic_of(maker), topic_of(taker)], "data": "0x" + "".join(f"{w:064x}" for w in words),
            "transactionHash": tx, "logIndex": hex(idx), "blockNumber": hex(97985910), "blockTimestamp": hex(1795684335)}


def test_decode_a_real_taker_buy():
    # tx 0x6c17c529…: the Data API reports BUY 4583.605385 shares, $611.94 including a $25.57 fee, price 0.1279
    f = decode_fill(log([0, TOKEN, 586_370_000, 4_583_605_385, 25_567_850, 0, 0]))
    assert f["wallet"] == USER and f["side"] == "BUY" and f["token"] == str(TOKEN) and f["role"] == "taker"
    assert f["usdc"] == pytest.approx(586.37) and f["shares"] == pytest.approx(4583.605385) and f["usdc"] + f["fee"] == pytest.approx(611.93785)
    s = decode_fill(log([1, TOKEN, 50_870_000, 6_104_400, 0, 0, 0], maker="0xf1f2b3c6c5bea42a6664fe3a8395addc1ab28c8d", taker=USER))
    assert s["side"] == "SELL" and s["shares"] == pytest.approx(50.87) and s["usdc"] == pytest.approx(6.1044) and s["role"] == "maker"


def test_one_order_against_several_makers_is_one_fill():
    parts = [decode_fill(log([0, TOKEN, 100_000_000, 200_000_000, 0, 0, 0], idx=i)) for i in range(3)]
    (f,) = merge_fills(parts)
    assert f["usdc"] == pytest.approx(300) and f["shares"] == pytest.approx(600) and f["price"] == pytest.approx(0.5) and f["parts"] == 3


def test_copy_estimate_walks_the_asks_up_to_the_cap():
    asks = [(0.50, 20), (0.52, 20), (0.54, 1000), (0.60, 1000)]
    e = copy_estimate(asks, 0.50, 900.0, 30, S)  # wants $30; cap 53c: $10 at 50c + $10.40 at 52c, the rest unfilled
    assert e["cap"] == pytest.approx(0.53) and e["filled_usd"] == pytest.approx(20.4) and e["unfilled_usd"] == pytest.approx(9.6)
    assert e["avg_price"] == pytest.approx(20.4 / 40) and e["vs_theirs"] == pytest.approx(0.01)
    assert copy_estimate(asks, 0.96, 900.0, 30, S)["skip"].startswith("bought at 95¢")
    assert "minimum" in copy_estimate(asks, 0.5, 20.0, 30, S)["skip"]
    assert copy_estimate(asks, 0.79, 900.0, 30, S)["cap"] == pytest.approx(0.80)  # 79c + 3c is capped at 80c


def test_order_book_from_snapshot_and_changes():
    books = {}
    apply_book_msg(books, {"event_type": "book", "asset_id": "t", "timestamp": "1000", "bids": [{"price": "0.75", "size": "10"}, {"price": "0.76", "size": "5"}],
                           "asks": [{"price": "0.78", "size": "7"}, {"price": "0.77", "size": "3"}]})
    changed = apply_book_msg(books, {"event_type": "price_change", "timestamp": "2000", "price_changes": [
        {"asset_id": "t", "price": "0.76", "size": "0", "side": "BUY"}, {"asset_id": "t", "price": "0.765", "size": "9", "side": "SELL"},
        {"asset_id": "other", "price": "0.1", "size": "1", "side": "BUY"}]})
    assert changed == {"t"}
    v = book_view(books["t"])
    assert v["bids"] == [(0.75, 10.0)] and v["asks"][0] == (0.765, 9.0) and v["best_ask"] == 0.765 and v["ts"] == 2.0


class StubLive:
    def __init__(self):
        self.lock = threading.RLock()
        self.focus, self.book_ver, self.seq, self.fills = {}, {"t": 1}, 1, [{"id": "f1", "seq": 1, "wallet": USER}]
        self.pins_set = []

    def snapshot(self):
        return {"targets": [], "fills": self.fills, "seq": self.seq}

    def set_pin(self, w, pinned):
        self.pins_set = [w] if pinned else []
        return self.pins_set

    def delays(self):
        return {"chain_median_s": 2.0}

    def token_view(self, token):
        return {"token": token, "book": {"bids": [], "asks": []}, "tape": [], "ver": 1}


def test_live_api_and_websocket(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    assert TestClient(create_app(db)).get("/api/live").status_code == 503
    stub = StubLive()
    c = TestClient(create_app(db, live=stub))
    assert c.get("/api/live").json()["seq"] == 1
    assert c.put("/api/live/pins", json={"wallet": USER.upper().replace("0X", "0x"), "pinned": True}).json() == {"pins": [USER]}
    assert c.put("/api/live/pins", json={"wallet": "nope"}).status_code == 400
    with c.websocket_connect("/ws/live") as ws:
        ws.send_json({"token": "t"})
        stub.seq = 2
        stub.fills.append({"id": "f2", "seq": 2, "wallet": USER})
        got = [ws.receive_json() for _ in range(2)]
        kinds = {m["type"] for m in got}
        assert kinds == {"fills", "token"}
        fills = next(m for m in got if m["type"] == "fills")
        assert [f["id"] for f in fills["fills"]] == ["f2"] and fills["delays"]["chain_median_s"] == 2.0
