"""The live engine: fill decoding (checked against a real Polymarket trade) and the order books the paper bots price against."""

from __future__ import annotations

import pytest

from wallet_tracker.bots.live import EXCHANGES, apply_book_msg, decode_fill, merge_fills, topic_of

TOKEN = 59929562306527997551901668713877862538151988055726801917969917898401687352194
USER = "0x5ca9ff4872da90ced8e5d300a20b2abbbcd4f479"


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


def test_order_book_from_snapshot_and_changes():
    books = {}
    apply_book_msg(books, {"event_type": "book", "asset_id": "t", "timestamp": "1000", "bids": [{"price": "0.75", "size": "10"}, {"price": "0.76", "size": "5"}],
                           "asks": [{"price": "0.78", "size": "7"}, {"price": "0.77", "size": "3"}]})
    changed = apply_book_msg(books, {"event_type": "price_change", "timestamp": "2000", "price_changes": [
        {"asset_id": "t", "price": "0.76", "size": "0", "side": "BUY"}, {"asset_id": "t", "price": "0.765", "size": "9", "side": "SELL"},
        {"asset_id": "other", "price": "0.1", "size": "1", "side": "BUY"}]})
    assert changed == {"t"}
    b = books["t"]
    assert b["bids"] == {0.75: 10.0} and min(b["asks"]) == 0.765 and b["asks"][0.765] == 9.0 and b["ts"] == 2.0


def test_price_change_prunes_stale_levels():
    books: dict = {}
    apply_book_msg(books, {"event_type": "book", "asset_id": "t", "timestamp": "1000",
                           "bids": [{"price": "0.505", "size": "10"}, {"price": "0.01", "size": "50"}], "asks": [{"price": "0.02", "size": "9"}, {"price": "0.6", "size": "3"}]})
    apply_book_msg(books, {"event_type": "price_change", "timestamp": "2000", "price_changes": [
        {"asset_id": "t", "price": "0.01", "size": "60", "side": "BUY", "best_bid": "0.01", "best_ask": "0.02"}]})
    assert books["t"]["bids"] == {0.01: 60.0}  # the 50.5¢ bid was stale
    assert books["t"]["asks"] == {0.02: 9.0, 0.6: 3.0}
