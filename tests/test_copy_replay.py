"""Copy-trading check: the copier replay, the checks, the stage-1 queue and the API, on synthetic fills."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.copycheck.replay import (
    DEFAULT_SETTINGS,
    Fill,
    Market,
    build_positions,
    evaluate,
    loss_streaks,
    market_from_gamma,
    settings_key,
    wilson_lower,
)
from wallet_tracker.server.app import create_app
from wallet_tracker.tracker.metrics import WalletMetrics
from wallet_tracker.tracker.store import Store

NOW = 1_800_000_000
DAY = 86_400
S = {"ratio": 10.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}


def buy(ts, usd, price, token="t1", cid="m1", outcome=0):
    return Fill(ts, "BUY", price, usd, usd / price, token, cid, outcome)


def sell(ts, shares, price, token="t1", cid="m1", outcome=0):
    return Fill(ts, "SELL", price, shares * price, shares, token, cid, outcome)


def resolved(cid, winner, ts, neg=None):
    return Market(cid, True, ts, [1.0, 0.0] if winner == 0 else [0.0, 1.0], neg)


def by_token(ps):
    return {p.token: p for p in ps}


def test_copy_replay_win_loss_and_skip():
    t = NOW - 5 * DAY
    fills = [buy(t, 100, 0.5, "w", "m1"), buy(t, 100, 0.5, "l", "m2"), buy(t, 5, 0.5, "s", "m3")]
    mk = {"m1": resolved("m1", 0, t + 3600), "m2": resolved("m2", 1, t + 3600), "m3": resolved("m3", 0, t + 3600)}
    p = by_token(build_positions(fills, mk, S))
    assert p["w"].pnl == pytest.approx(100) and p["w"].copy_pnl == pytest.approx(10 / 0.53 - 10)  # $10 copy filled at 53c
    assert p["l"].pnl == pytest.approx(-100) and p["l"].copy_pnl == pytest.approx(-10)
    assert p["s"].copy_skipped == 5 and p["s"].copy_cost == 0 and p["s"].copy_pnl == 0  # $0.50 copy is under $1
    assert p["w"].finished_ts == t + 3600


def test_partial_sell_follows_the_wallet():
    t = NOW - 5 * DAY
    fills = [buy(t, 50, 0.5), sell(t + 60, 50, 0.6)]  # bought 100 shares, sold half early
    p = build_positions(fills, {"m1": resolved("m1", 0, t + 3600)}, S)[0]
    assert p.pnl == pytest.approx(30 + 50 - 50)
    shares = 5 / 0.53
    assert p.copy_pnl == pytest.approx(shares / 2 * 0.57 + shares / 2 - 5)
    assert p.early_exit and p.partial_exit


def test_full_exit_finishes_unresolved_position_and_sell_first_is_ignored():
    t = NOW - 5 * DAY
    fills = [buy(t, 50, 0.5), sell(t + 60, 100, 0.4), sell(t, 10, 0.5, "old", "m9")]
    ps = build_positions(fills, {}, S)
    assert [p.token for p in ps] == ["t1"]  # "old" started before the window
    assert ps[0].pnl == pytest.approx(-10) and ps[0].finished_ts == t + 60 and not ps[0].partial_exit


def test_averaging_down_flag():
    t = NOW - DAY
    p = build_positions([buy(t, 50, 0.5), buy(t + 60, 50, 0.45)], {}, S)[0]
    assert p.averaged_down and p.pnl is None  # unresolved: no result yet


def test_helpers():
    assert wilson_lower(7, 10) == pytest.approx(0.3968, abs=1e-3)
    assert wilson_lower(0, 0) is None
    m = market_from_gamma({"conditionId": "c", "closed": True, "closedTime": "2026-06-14 06:38:22+00", "outcomePrices": '["1", "0"]',
                           "negRisk": True, "negRiskMarketID": "g"})
    assert m.closed and m.closed_ts == 1781419102 and m.prices == [1.0, 0.0] and m.neg_risk_id == "g"
    assert not market_from_gamma({"conditionId": "c", "closed": False, "outcomePrices": '["0.4", "0.6"]'}).closed

    class P:
        def __init__(self, pnl):
            self.pnl = pnl
    runs = loss_streaks([P(-1), P(-2), P(3), P(-1), P(0), P(-5), P(-5), P(-5)])
    assert [len(r) for r in runs] == [2, 1, 3]


def steady_wallet(n=40, price=0.45, usd=100.0):
    """n positions over 28 days, one market each, 3 wins in every 5, resolved an hour after entry."""
    fills, mk = [], {}
    for i in range(n):
        t = NOW - int((i * 0.7 + 0.5) * DAY)
        cid = f"m{i}"
        fills.append(buy(t, usd, price, f"t{i}", cid))
        mk[cid] = resolved(cid, 0 if i % 5 < 3 else 1, t + 3600)
    fills.sort(key=lambda f: f.ts)
    return fills, mk


def test_evaluate_steady_wallet():
    fills, mk = steady_wallet()
    rep = evaluate("0xw", fills, 0, {"all_time_pnl": {"realized_pnl": 1000}}, mk, S, NOW)
    c = {x["id"]: x for x in rep["checks"]}
    sm = rep["summary"]
    assert sm["positions"] == 40 and sm["win_rate"] == pytest.approx(0.6) and sm["streak"] == 2
    assert sm["avg_entry"] == pytest.approx(0.45) and sm["edge"] == pytest.approx(0.6 - 0.48)
    for ok in ("active_days", "last_buy", "fills_per_day", "rebates", "pairs", "sample", "smallest", "spread", "skipped",
               "max_entry", "above_70", "avg_entry", "edge", "copy_pnl", "streak30", "hedging", "early_exit", "all_in", "lottery"):
        assert c[ok]["passed"] is True, (ok, c[ok])
    assert c["win_rate"]["passed"] is False  # 24 of 40 is not enough evidence for a 55% lower bound
    assert sm["failed"] == sum(x["passed"] is False for x in rep["checks"])


def test_evaluate_flags_hedging_high_prices_and_bots():
    fills, mk = steady_wallet(10)  # one hedged market in 11 is 9%, over the 5% limit
    t = NOW - 2 * DAY
    fills += [buy(t, 100, 0.85, "y", "mh", 0), buy(t + 5, 100, 0.10, "n", "mh", 1)]  # both sides of one market
    mk["mh"] = resolved("mh", 0, t + 3600)
    rep = evaluate("0xw", sorted(fills, key=lambda f: f.ts), 3, {"all_time_pnl": {"realized_pnl": 100, "maker_rebate": 900}}, mk, S, NOW)
    c = {x["id"]: x for x in rep["checks"]}
    assert c["hedging"]["passed"] is False and c["max_entry"]["passed"] is False
    assert c["pairs"]["passed"] is False and c["rebates"]["passed"] is False


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def metrics(w, **kw):
    base = dict(created_ts=NOW - 100 * DAY, age_days=100.0, last_trade_ts=NOW - 3600, trade_count=500, avg_bet=200.0, pnl=500.0, win_rate=0.6)
    return WalletMetrics(w, NOW, **{**base, **kw})


def test_copy_due_stage1_and_settings_change(store):
    store.save_metrics(metrics("0xgood"), None)
    store.save_metrics(metrics("0xidle", last_trade_ts=NOW - 5 * DAY), None)
    store.save_metrics(metrics("0xloser", pnl=-10.0), None)
    store.save_metrics(metrics("0xtiny", avg_bet=5.0), None)
    store.save_metrics(metrics("0xbot", trade_count=100_000), None)
    s = dict(DEFAULT_SETTINGS)
    key = settings_key(s)
    assert store.copy_due(NOW, 10, set(), s, key) == ["0xgood"]
    fills, mk = steady_wallet()
    store.save_copy(evaluate("0xgood", fills, 0, {}, mk, s, NOW), key, NOW + DAY)
    assert store.copy_due(NOW, 10, set(), s, key) == []  # checked today
    s2 = {**s, "ratio": 20.0}
    assert store.copy_due(NOW, 10, set(), s2, settings_key(s2)) == ["0xgood"]  # new settings: check again
    store.save_copy_error("0xgood", "boom", NOW, settings_key(s2), NOW + 3600)
    assert store.copy_due(NOW, 10, set(), s2, settings_key(s2)) == []  # an error waits for its retry time, no tight loop
    row = store.db.execute("SELECT failed, report FROM copy_checks").fetchone()
    assert row["failed"] is None and row["report"] is None  # the old-settings result is not shown as current


def test_market_cache_round_trip(store):
    store.save_markets([resolved("c1", 1, NOW, "g")])
    m = store.markets(["c1", "c2"])
    assert list(m) == ["c1"] and m["c1"].prices == [0.0, 1.0] and m["c1"].neg_risk_id == "g"


def test_copy_api(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    s = Store(path)
    for w in ("0xa", "0xb"):
        s.save_metrics(metrics(w), None)
    key = settings_key(s.copy_settings())
    fills, mk = steady_wallet()
    good = evaluate("0xa", fills, 0, {}, mk, s.copy_settings(), NOW)
    bad = evaluate("0xb", fills, 5, {}, mk, s.copy_settings(), NOW)
    s.save_copy(good, key, NOW + DAY)
    s.save_copy(bad, key, NOW + DAY)
    s.close()
    monkeypatch.setattr("time.time", lambda: NOW)
    api = TestClient(create_app(path, auth=False))
    r = api.get("/api/copy", params={"max_failed": good["summary"]["failed"]}).json()
    assert [x["wallet"] for x in r["rows"]] == ["0xa"] and r["checked"] == 2 and r["candidates"] == 2
    every = api.get("/api/copy", params={"max_failed": 99, "sort": "failed", "desc": False}).json()["rows"]
    assert [x["wallet"] for x in every] == ["0xa", "0xb"] and "Merges / splits / converts in 90 days" in every[1]["failed_checks"]
    assert api.get("/api/copy/0xa").json()["summary"]["positions"] == 40
    assert api.get("/api/copy/0xzz").status_code == 404
    assert api.get("/api/copy", params={"sort": "nope"}).status_code == 400
    assert api.put("/api/copy-settings", json={"ratio": 0, "min_order": 1, "slippage": 0.03, "bankroll": 1000}).status_code == 400
    assert api.put("/api/copy-settings", json={"ratio": 20, "min_order": 1, "slippage": 0.02, "bankroll": 500}).status_code == 200
    assert api.get("/api/copy-settings").json()["settings"]["ratio"] == 20
    assert api.get("/api/copy").json()["checked"] == 0  # results under the old settings are hidden until re-checked


def test_no_record_means_no_free_passes():
    rep = evaluate("0xw", [], 0, {}, {}, S, NOW)
    assert rep["summary"]["na"] == 0
    assert rep["summary"]["failed"] >= 25  # nothing to judge is not "nearly a target"
    fills, mk = steady_wallet(10)  # 10 positions: under the 30 needed, so its n/a checks fail too
    assert evaluate("0xw", fills, 0, {}, mk, S, NOW)["summary"]["na"] == 0
    fills, mk = steady_wallet(40)  # enough record: judged on its results, not penalised
    assert evaluate("0xw", fills, 0, {}, mk, S, NOW)["summary"]["failed"] <= 3


def test_peak_exposure_counts_overlapping_copies():
    from wallet_tracker.copycheck.replay import peak_exposure
    t = NOW - 5 * DAY
    fills = [buy(t, 300, 0.5, "a", "m1"), buy(t + 10, 300, 0.5, "b", "m2"), buy(t + 7200, 300, 0.5, "c", "m3")]
    mk = {"m1": resolved("m1", 0, t + 3600), "m2": resolved("m2", 0, t + 3600), "m3": resolved("m3", 0, t + 9000)}
    ps = build_positions(fills, mk, S)  # $30 copies: a and b overlap, c starts after both finished
    assert peak_exposure(ps, NOW) == pytest.approx(60)
