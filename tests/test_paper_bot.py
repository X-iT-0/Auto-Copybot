"""Stage 3 paper bots: copy lists, every rule of a copy decision, the never-all-in limits, proportional sells, resolution,
pauses, the kill switch for all bots, the model's suggestions per bot, and the API."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.bots.live import suggest
from wallet_tracker.bots.paper import NAMES, PaperBot, set_kill, walk
from wallet_tracker.server.app import create_app
from wallet_tracker.tracker.store import Store

W, W2 = "0x" + "a" * 40, "0x" + "b" * 40
S = {"ratio": 30.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}
WIDE = {"max_trade": 0.5, "max_market": 0.5, "reserve": 0.0}  # the never-all-in limits out of the way, to test the rest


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
        self.targets = {W: {"wallet": W, "why": ["suggested a"], "n": 2.0, "exposure": 800.0, "exp_ret": 0.05, "excluded": []},
                        W2: {"wallet": W2, "why": ["pinned"], "n": 1.0, "exposure": 100.0, "exp_ret": 0.02, "excluded": []}}
        self.scored = dict(self.targets)
        self.suggestions = {k: [] for k in NAMES}
        self.cash = {W: {"usd": 1234.5}}
        self.books = {"t1": {"bids": {0.49: 1000.0, 0.47: 1000.0}, "asks": {0.50: 100.0, 0.51: 100.0, 0.60: 10_000.0}, "ts": 0}}
        self.meta = {"t1": {"cid": "m1", "title": "Rain?", "outcome": "Yes"}, "t1n": {"cid": "m1", "title": "Rain?", "outcome": "No"}}
        self.client = FakeClient()
        self.lock = threading.RLock()

    def refresh_targets(self):
        pass


def fill(side="BUY", usdc=200.0, price=0.5, token="t1", wallet=W, fid="f1", role="taker", fee=0.0):
    return {"id": fid, "wallet": wallet, "token": token, "side": side, "usdc": usdc, "shares": usdc / price, "price": price, "fee": fee, "role": role,
            "title": "Rain?", "outcome": "Yes", "block_ts": 1_800_000_000}


def make(tmp_path, name="b", live=None, wide=True):
    b = PaperBot(live or FakeLive(), tmp_path, name)
    b.set_list([W], True)
    if wide:
        b.set_settings(WIDE)
    return b


@pytest.fixture
def bot(tmp_path):
    return make(tmp_path)


def last(b):
    r = b.db.execute(f"SELECT decision FROM {b.p}_decisions ORDER BY rowid DESC LIMIT 1").fetchone()
    return json.loads(r[0]) if r else None


def test_walk_the_book():
    assert walk([(0.5, 100), (0.6, 100)], usd=80, limit=0.55) == pytest.approx((100, 50))
    assert walk([(0.5, 100), (0.4, 100)], shares=150, limit=0.45, buy=False) == pytest.approx((100, 50))


def test_buy_is_sized_by_the_equal_split_and_filled_against_the_asks(bot):
    # one listed wallet: its share is the whole $1,000; peak exposure $800 -> ratio max(2, 1) = 2
    bot.on_fill(fill(usdc=200.0, price=0.5, fee=4.0))  # $100 copy, cap 53c: $50 at 50c + $50 at 51c
    d = last(bot)
    assert d["action"] == "buy" and d["ratio"] == 2 and d["want"] == pytest.approx(100)
    assert d["usd"] == pytest.approx(100) and d["shares"] == pytest.approx(100 + 50 / 0.51) and d["fee"] == pytest.approx(2.0)  # 2% taker fee, like theirs
    assert bot.account()["cash"] == pytest.approx(1000 - 102)
    (p,) = bot.positions()
    assert p["their_shares"] == pytest.approx(400) and p["cid"] == "m1"
    bot.on_fill(fill(fid="f1"))  # the same fill again: decided once
    assert bot.db.execute(f"SELECT COUNT(*) FROM {bot.p}_decisions").fetchone()[0] == 1


def test_only_listed_wallets_are_copied_and_each_has_its_own_1000(bot):
    bot.on_fill(fill(wallet=W2, fid="y"))
    assert last(bot) is None  # W2 is not on this bot's list: no decision at all
    bot.on_fill(fill(usdc=200.0, fid="w"))
    bot.set_list([W2], True)  # deposits W2's own $1,000
    assert bot.account()["bankroll"] == 2000 and bot.account()["cash"] == pytest.approx(2000 - 100)
    bot.set_list([W2], False)
    bot.set_list([W2], True)  # coming back is not a second deposit
    assert bot.account()["bankroll"] == 2000
    bot.on_fill(fill(usdc=1900.0, fid="z"))  # W wants $950 at 1:2; its own $1,000 - $100 open = $900 left
    d = last(bot)
    assert d["action"] == "buy" and d["trimmed_from"] == pytest.approx(950) and d["want"] == pytest.approx(900, abs=2)  # (marked a little under cost)


def test_ratios_above_the_limit_are_not_copied_and_under_1_is_measured(bot):
    bot.on_fill(fill(usdc=200.0, fid="ok"))  # $100 copied at 1:2
    bot.on_fill(fill(usdc=1.5, fid="tiny"))  # $0.75 at 1:2: under the $1 minimum
    bot.live.targets[W]["n"] = 150.0  # its peak open money now needs 1:150 to fit $1,000
    bot.on_fill(fill(fid="big"))
    assert last(bot)["action"] == "skip" and "over the 1:100 limit" in last(bot)["reason"]
    (wb,) = [w for w in bot.snapshot()["wallets"] if w["wallet"] == W]
    assert wb["their_buys"] == 3 and wb["under_min"] == 1
    assert wb["copied_share"] == pytest.approx(200 / 401.5) and wb["under_min_share"] == pytest.approx(1.5 / 401.5)
    rows = [{"wallet": "w1", "status": "target", "exp_ret": 0.1, "n": 150.0}, {"wallet": "w2", "status": "target", "exp_ret": 0.05, "n": 100.0}]
    assert [r["wallet"] for r in suggest(rows, "a", max_ratio=100)] == ["w2"]


def test_never_all_in(tmp_path):
    b = make(tmp_path, wide=False)  # defaults: 5% of equity per buy, 10% in one market, 20% kept in cash
    b.on_fill(fill(usdc=400.0, fid="a1"))  # wants $200 at 1:2
    d = last(b)
    assert d["want"] == pytest.approx(50) and d["trimmed_from"] == pytest.approx(200) and "per buy" in d["trimmed_by"]
    b.on_fill(fill(usdc=400.0, fid="a2"))  # same market: $100 cap per market, $50 already in it
    assert last(b)["usd"] == pytest.approx(50, abs=1.0)
    b.on_fill(fill(usdc=400.0, fid="a3"))
    assert last(b)["action"] == "skip" and "one market" in last(b)["reason"]
    b.set_settings({"max_market": 0.5, "reserve": 0.9})  # now cash is the limit: $1,000 equity, 90% must stay
    b.on_fill(fill(usdc=400.0, fid="a4"))  # ~$995 equity, $900 cash: only ~$4 may be spent
    assert last(b)["action"] == "buy" and last(b)["usd"] < 5 and "kept in cash" in last(b)["trimmed_by"]
    with pytest.raises(ValueError):
        b.set_settings({"max_trade": 0.9})


def test_skip_reasons(bot):
    bot.live.targets[W]["excluded"] = ["X"]
    bot.on_fill(fill(fid="r"))
    assert "fails hard rule X" in last(bot)["reason"]
    bot.live.targets[W]["excluded"] = []
    cases = [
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


def test_hedge_is_not_copied(bot):
    bot.on_fill(fill())
    bot.on_fill(fill(token="t1n", fid="f2"))
    assert "hedge" in last(bot)["reason"] and W not in bot.paused()


def test_sells_follow_in_proportion_even_after_the_wallet_leaves_the_list(bot):
    bot.on_fill(fill(usdc=200.0, price=0.5))  # they hold 400 shares, the copy ~198
    held = bot.positions()[0]["shares"]
    bot.on_fill(fill(side="SELL", usdc=50.0, price=0.5, fid="s1"))  # they sell 100 of 400 = 25%, at 50c; floor 47c, bids 49c
    d = last(bot)
    assert d["action"] == "sell" and d["fraction"] == pytest.approx(0.25) and d["shares"] == pytest.approx(held / 4) and d["avg_price"] == pytest.approx(0.49)
    assert W not in bot.paused()  # an early sell is followed, not punished (the per-style rules judge it daily)
    bot.set_list([W], False)
    bot.on_fill(fill(side="SELL", usdc=150.0, price=0.5, fid="s2"))  # the rest
    (c,) = bot.positions("closed")
    assert c["pnl"] == pytest.approx(held * 0.49 - 100)


def test_resolution_settles_and_losing_streaks_pause_except_on_bot_a(tmp_path):
    for name, paused in (("b", True), ("a", False)):
        (tmp_path / name).mkdir()
        b = make(tmp_path / name, name)
        for i in range(4):
            tok = f"x{i}"
            b.live.books[tok] = {"bids": {}, "asks": {0.5: 1000.0}, "ts": 0}
            b.live.meta[tok] = {"cid": f"c{i}"}
            b.on_fill(fill(token=tok, fid=f"b{i}", usdc=20.0))
            b.live.client.gamma[tok] = {"clobTokenIds": json.dumps([tok, "other"]), "outcomePrices": json.dumps(["0", "1"]), "closed": True}
        b.settle()
        closed = b.positions("closed")
        assert len(closed) == 4 and all(c["pnl"] == pytest.approx(-10) for c in closed)
        assert (W in b.paused()) is paused
        assert b.account()["cash"] == pytest.approx(960)


def test_daily_loss_stop(bot):
    bot.on_fill(fill(usdc=200.0))
    bot.live.books["t1"]["bids"] = {0.01: 1e6}  # marked near zero: down ~$98 today, past the 5% stop
    bot.tick()
    assert bot.account()["day_stopped"]
    bot.on_fill(fill(fid="f9"))
    assert "daily loss stop" in last(bot)["reason"]


def test_an_empty_account_does_not_trip_the_daily_stop(tmp_path):
    b = PaperBot(FakeLive(), tmp_path, "a")  # no wallets yet: $0, the clock ticks before the list is seeded
    b.tick()
    b.seed_list([{"wallet": W}])
    assert b.account()["bankroll"] == 1000 and not b.account()["day_stopped"]


def test_kill_switch_from_the_command_line_stops_every_bot(tmp_path):
    live = FakeLive()
    bots = [make(tmp_path, n, live) for n in NAMES]
    set_kill(tmp_path, True)
    for b in bots:
        b.on_fill(fill())
        assert last(b)["reason"] == "kill switch on"
    set_kill(tmp_path, False)
    bots[0].on_fill(fill(fid="f2"))
    assert last(bots[0])["action"] == "buy"


def test_the_list_starts_with_the_first_suggestions_only_once(tmp_path):
    b = PaperBot(FakeLive(), tmp_path, "c")
    b.seed_list([{"wallet": W}, {"wallet": W2}])
    assert b.copy_list() == [W, W2]
    b.set_list([W2], False)
    b.seed_list([{"wallet": W2}])
    assert b.copy_list() == [W]  # your edits stay
    with pytest.raises(ValueError):
        b.set_list(["nope"], True)


def test_each_bot_gets_its_own_suggestions():
    rows = [
        {"wallet": "w1", "status": "target", "exp_ret": 0.10, "p_safe": 20, "win_rate90": 0.40, "mdd": 0.30},  # big, bumpy
        {"wallet": "w2", "status": "target", "exp_ret": 0.05, "p_safe": 40, "win_rate90": 0.60, "mdd": 0.05},  # good and steady
        {"wallet": "w3", "status": "watch", "exp_ret": -0.01, "p_safe": 90, "win_rate90": 0.90, "mdd": 0.01},  # smooth, earns nothing
        {"wallet": "w4", "status": "excluded", "exp_ret": 0.50, "p_safe": 99, "win_rate90": 0.9, "mdd": 0.0},  # fails a hard rule
    ]
    assert [r["wallet"] for r in suggest(rows, "a")] == ["w1", "w2"]
    assert [r["wallet"] for r in suggest(rows, "b")] == ["w2"]
    assert [r["wallet"] for r in suggest(rows, "c")] == ["w3", "w2", "w1"]
    assert len(suggest(rows, "c", k=1)) == 1
    assert len(suggest(rows, "c", k=None)) == 3  # the full recommendation list


def test_bot_api(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    live = FakeLive()
    live.bots = {n: make(tmp_path, n, live) for n in NAMES}
    live.suggestions["a"] = [{"wallet": W2, "exp_ret": 0.02}]
    c = TestClient(create_app(db, live=live, auth=False))
    live.bots["a"].on_fill(fill())
    s = c.get("/api/bot/a").json()
    assert s["mode"] == "paper" and s["name"] == "a" and s["counts"] == {"buy": 1}
    (wb,) = [w for w in s["wallets"] if w["wallet"] == W]
    assert wb["ratio"] == 2 and wb["open_n"] == 1 and wb["buys"] == 1 and wb["cash"] == 1234.5 and len(wb["decisions"]) == 1
    assert s["suggestions"][0]["listed"] is False
    assert c.post("/api/bot/a/list", json={"wallets": [W2], "on": True}).json()["list"] == [W, W2]
    assert c.get("/api/bot/a").json()["suggestions"][0]["listed"] is True
    # the full recommendation list, in priority order (falls back to the watched suggestions)
    rec = c.get("/api/bot/a/recommended").json()
    assert rec["total"] == 1 and rec["rows"][0] | {} == {**rec["rows"][0], "wallet": W2, "listed": True, "priority": 1}
    live.recommended = {"a": [{"wallet": W2, "exp_ret": 0.02}, {"wallet": W, "exp_ret": 0.01}, {"wallet": "0x" + "9" * 40, "exp_ret": 0.005}]}
    rec = c.get("/api/bot/a/recommended?limit=2").json()
    assert rec["total"] == 3 and [r["priority"] for r in rec["rows"]] == [1, 2]
    assert c.post("/api/bot/a/list", json={"wallets": "x"}).status_code == 400
    assert [b["name"] for b in c.get("/api/bots").json()["bots"]] == list(NAMES)
    assert c.post("/api/bot/kill", json={"on": True}).json() == {"killed": True}
    assert all(b.killed() for b in live.bots.values())
    assert c.put("/api/bot/b/settings", json={"daily_stop": 5}).status_code == 400
    assert c.put("/api/bot/b/settings", json={"daily_stop": 0.03}).json()["settings"]["daily_stop"] == 0.03
    assert c.post("/api/bot/c/reset", json={}).status_code == 400
    assert c.post("/api/bot/c/reset", json={"confirm": "reset"}).json()["account"]["cash"] == 1000
    assert c.get("/api/bot/z").status_code == 404
    assert TestClient(create_app(db, auth=False)).get("/api/bot/a").status_code == 503
