"""Stage 3 paper bot: every rule of a copy decision, proportional sells, resolution, pauses, limits and the kill switch."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.bot import PaperBot, set_kill, walk
from wallet_tracker.server import create_app
from wallet_tracker.store import Store

W, W2 = "0x" + "a" * 40, "0x" + "b" * 40
S = {"ratio": 30.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}


class FakeClient:
    def __init__(self):
        self.gamma: dict[str, dict] = {}

    def _fetch(self, url, route, body=None):
        if "clob_token_ids" in url:
            tok = url.split("clob_token_ids=")[1].split("&")[0]
            return [self.gamma[tok]] if tok in self.gamma else []
        return {"asks": []}


class FakeLive:
    def __init__(self):
        self.settings = dict(S)
        self.top = 10.0
        self.targets = {W: {"wallet": W, "why": ["threshold", "top 10%"], "n": 2.0, "exposure": 800.0, "safety": 40.0},
                        W2: {"wallet": W2, "why": ["top 10%"], "n": 1.0, "exposure": 100.0, "safety": 29.0}}
        self.books = {"t1": {"bids": {0.49: 1000.0, 0.47: 1000.0}, "asks": {0.50: 100.0, 0.51: 100.0, 0.60: 10_000.0}, "ts": 0}}
        self.meta = {"t1": {"cid": "m1", "title": "Rain?", "outcome": "Yes"}, "t1n": {"cid": "m1", "title": "Rain?", "outcome": "No"}}
        self.client = FakeClient()
        self.lock = threading.RLock()


def fill(side="BUY", usdc=200.0, price=0.5, token="t1", wallet=W, fid="f1", role="taker", fee=0.0):
    return {"id": fid, "wallet": wallet, "token": token, "side": side, "usdc": usdc, "shares": usdc / price, "price": price, "fee": fee, "role": role,
            "title": "Rain?", "outcome": "Yes", "block_ts": 1_800_000_000}


@pytest.fixture
def bot(tmp_path):
    (tmp_path / "m0112.db").touch()
    import sqlite3

    c = sqlite3.connect(tmp_path / "m0112.db")
    c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    c.commit()
    c.close()
    b = PaperBot(FakeLive(), tmp_path)
    return b


def last(b):
    r = b.db.execute("SELECT decision FROM bot_decisions ORDER BY rowid DESC LIMIT 1").fetchone()
    return json.loads(r[0])


def test_walk_the_book():
    assert walk([(0.5, 100), (0.6, 100)], usd=80, limit=0.55) == pytest.approx((100, 50))
    assert walk([(0.5, 100), (0.4, 100)], shares=150, limit=0.45, buy=False) == pytest.approx((100, 50))


def test_buy_is_sized_by_the_equal_split_and_filled_against_the_asks(bot):
    # threshold mode selects only W: its share is the whole $1,000; peak exposure $800 -> ratio max(2, 1) = 2
    bot.on_fill(fill(usdc=200.0, price=0.5, fee=4.0))  # $100 copy, cap 53c: $50 at 50c + $50 at 51c
    d = last(bot)
    assert d["action"] == "buy" and d["ratio"] == 2 and d["want"] == pytest.approx(100)
    assert d["usd"] == pytest.approx(100) and d["shares"] == pytest.approx(100 + 50 / 0.51) and d["fee"] == pytest.approx(2.0)  # 2% taker fee, like theirs
    assert bot.account()["cash"] == pytest.approx(1000 - 102)
    (p,) = bot.positions()
    assert p["their_shares"] == pytest.approx(400) and p["cid"] == "m1"
    bot.on_fill(fill(fid="f1"))  # the same fill again: decided once
    assert bot.db.execute("SELECT COUNT(*) FROM bot_decisions").fetchone()[0] == 1


def test_rank_mode_splits_the_bankroll_between_the_selected_wallets(bot):
    bot.set_settings({"select": "rank"})
    bot.on_fill(fill(usdc=200.0))
    assert last(bot)["ratio"] == 2  # $500 share each; W's $800 peak -> 1:2
    bot.on_fill(fill(usdc=900.0, fid="f2"))  # wants $450, but only $500 - $100 of W's share is left
    d = last(bot)
    assert d["action"] == "buy" and d["trimmed_from"] == pytest.approx(450) and d["want"] == pytest.approx(400)


def test_skip_reasons(bot):
    cases = [
        (dict(wallet=W2, fid="a"), "not a Copy wallet now"),
        (dict(price=0.96, fid="b"), "bought at 95¢"),
        (dict(usdc=1.0, fid="c"), "under the $1 minimum"),
        (dict(price=0.40, fid="d"), "nothing offered at or under"),  # cap 43c, asks start at 50c
    ]
    for kw, why in cases:
        bot.on_fill(fill(**kw))
        assert last(bot)["action"] == "skip" and why in last(bot)["reason"], (kw, last(bot))
    bot.kill(True)
    bot.on_fill(fill(fid="e"))
    assert last(bot)["reason"] == "kill switch on"
    bot.kill(False)
    bot.pause(W, "test")
    bot.on_fill(fill(fid="g"))
    assert last(bot)["reason"].startswith("wallet paused")
    bot.resume(W)
    bot.on_fill(fill(fid="h"))
    assert last(bot)["action"] == "buy"


def test_hedge_is_not_copied_and_pauses_the_wallet(bot):
    bot.on_fill(fill())
    bot.on_fill(fill(token="t1n", fid="f2"))
    assert "hedge" in last(bot)["reason"] and "hedged" in bot.paused()[W]["reason"]


def test_sells_follow_in_proportion_and_an_early_sell_pauses(bot):
    bot.on_fill(fill(usdc=200.0, price=0.5))  # they hold 400 shares, the copy ~198
    held = bot.positions()[0]["shares"]
    bot.on_fill(fill(side="SELL", usdc=50.0, price=0.5, fid="s1"))  # they sell 100 of 400 = 25%, at 50c; floor 47c, bids 49c
    d = last(bot)
    assert d["action"] == "sell" and d["fraction"] == pytest.approx(0.25) and d["shares"] == pytest.approx(held / 4) and d["avg_price"] == pytest.approx(0.49)
    assert "sold before resolution" in bot.paused()[W]["reason"]
    p = bot.positions()[0]
    assert p["shares"] == pytest.approx(held * 0.75) and p["their_shares"] == pytest.approx(300)
    bot.on_fill(fill(side="SELL", usdc=150.0, price=0.5, fid="s2"))  # the rest
    (c,) = bot.positions("closed")
    assert c["pnl"] == pytest.approx(held * 0.49 - 100)


def test_resolution_settles_and_four_losses_in_a_row_pause(bot):
    for i in range(4):
        tok = f"x{i}"
        bot.live.books[tok] = {"bids": {}, "asks": {0.5: 1000.0}, "ts": 0}
        bot.live.meta[tok] = {"cid": f"c{i}"}
        bot.on_fill(fill(token=tok, fid=f"b{i}", usdc=20.0))
        bot.live.client.gamma[tok] = {"clobTokenIds": json.dumps([tok, "other"]), "outcomePrices": json.dumps(["0", "1"]), "closed": True}
    bot.settle()
    closed = bot.positions("closed")
    assert len(closed) == 4 and all(c["pnl"] == pytest.approx(-10) for c in closed)
    assert "4 losing copy positions" in bot.paused()[W]["reason"]
    assert bot.account()["cash"] == pytest.approx(960)


def test_daily_loss_stop(bot):
    bot.on_fill(fill(usdc=200.0))
    bot.live.books["t1"]["bids"] = {0.01: 1e6}  # marked near zero: down ~$98 today, past the 5% stop
    bot.tick()
    assert bot.account()["day_stopped"]
    bot.on_fill(fill(fid="f9"))
    assert "daily loss stop" in last(bot)["reason"]


def test_kill_switch_from_the_command_line(bot, tmp_path):
    set_kill(tmp_path, True)
    bot.on_fill(fill())
    assert last(bot)["reason"] == "kill switch on"
    set_kill(tmp_path, False)
    bot.on_fill(fill(fid="f2"))
    assert last(bot)["action"] == "buy"


def test_bot_api(bot, tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    live = bot.live
    live.bot = bot
    c = TestClient(create_app(db, live=live))
    bot.on_fill(fill())
    s = c.get("/api/bot").json()
    assert s["mode"] == "paper" and len(s["open"]) == 1 and s["counts"] == {"buy": 1} and s["wallets"][0]["ratio"] == 2
    assert c.post("/api/bot/kill", json={"on": True}).json() == {"killed": True}
    assert c.put("/api/bot/settings", json={"daily_stop": 5}).status_code == 400
    assert c.put("/api/bot/settings", json={"select": "rank", "daily_stop": 0.03}).json()["settings"]["daily_stop"] == 0.03
    assert c.post("/api/bot/reset", json={}).status_code == 400
    assert c.post("/api/bot/reset", json={"confirm": "reset"}).json()["account"]["cash"] == 1000
    assert TestClient(create_app(db)).get("/api/bot").status_code == 503
