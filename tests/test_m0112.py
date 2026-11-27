"""COPY-M0112: exclusions, per-wallet ratio, labels without look-ahead, the learned weights, storage and the API."""

from __future__ import annotations

import json
import random

import pytest
from fastapi.testclient import TestClient

from wallet_tracker import m0112 as M
from wallet_tracker.copytrade import Fill, Market
from wallet_tracker.m0112_job import ModelStore, decode, encode, fills_from_rows, model_settings, skey_of
from wallet_tracker.server import create_app
from wallet_tracker.store import Store

DAY = 86_400
NOW = 1_800_000_000
S = {"ratio": 1.0, "min_order": 1.0, "slippage": 0.03, "bankroll": 1000.0}


def buy(ts, usd, price, cid, outcome=0):
    return Fill(ts, "BUY", price, usd, usd / price, f"{cid}:{outcome}", cid, outcome)


def sell(ts, shares, price, cid, outcome=0):
    return Fill(ts, "SELL", price, shares * price, shares, f"{cid}:{outcome}", cid, outcome)


def resolved(cid, winner, ts, neg=None):
    return Market(cid, True, ts, [1.0, 0.0] if winner == 0 else [0.0, 1.0], neg)


def wallet(days=60, per_day=2, price=0.5, usd=50.0, lose_every=4, start=NOW - 60 * DAY):
    """Steady trader: `per_day` buys a day at `price`, each market resolving 6 h later; every `lose_every`-th loses."""
    fills, mk, i = [], {}, 0
    for d in range(days):
        for k in range(per_day):
            ts = start + d * DAY + k * 3600
            cid = f"m{i}"
            fills.append(buy(ts, usd, price, cid))
            mk[cid] = resolved(cid, 1 if i % lose_every == 0 else 0, ts + 6 * 3600)
            i += 1
    return fills, mk


def ex(a):
    return {x["id"]: x for x in a["exclusions"]}


def test_steady_wallet_passes_every_exclusion():
    fills, mk = wallet()
    a = M.assess("0xa", fills, [], 0.0, mk, S, NOW)
    assert all(x["passed"] for x in a["exclusions"]), [(x["id"], x["shown"]) for x in a["exclusions"]]
    assert a["sample"] >= 50 and a["ratio"]["copyable"]
    assert a["summary"]["active_days"] == 30
    assert a["features"]["slope30"] > 0 and a["features"]["r2_30"] > 0.9  # steady climb
    assert M.status_of(a, 80.0) == "target" and M.status_of(a, 25.0) == "watch" and M.status_of(a, None) == "unscored"


def test_hedging_early_sells_high_prices_and_inactivity_are_excluded():
    fills, mk = wallet()
    t = NOW - 2 * DAY
    hedge = fills + [buy(t, 50, 0.5, "h"), buy(t + 60, 50, 0.5, "h", 1)]
    assert ex(M.assess("0xa", hedge, [], 0.0, {**mk, "h": resolved("h", 0, t + 3600)}, S, NOW))["X1"]["passed"] is False

    early = list(fills)
    for i in range(0, 60, 10):  # 6 of 120 positions sold at 60c before resolving: 5% > 2%
        f = early[-1 - i]
        early.append(sell(f.ts + 60, f.shares, 0.6, f.cid))
    assert ex(M.assess("0xa", sorted(early, key=lambda f: f.ts), [], 0.0, mk, S, NOW))["X2"]["passed"] is False
    late = list(fills)
    for i in range(0, 60, 10):  # the same sells at 98c are as good as waiting for resolution
        f = late[-1 - i]
        late.append(sell(f.ts + 60, f.shares, 0.98, f.cid))
    assert ex(M.assess("0xa", sorted(late, key=lambda f: f.ts), [], 0.0, mk, S, NOW))["X2"]["passed"] is True

    some = [Fill(f.ts, f.side, 0.96 if i % 10 == 0 else f.price, f.usdc, f.shares, f.token, f.cid, f.outcome) for i, f in enumerate(fills)]
    assert ex(M.assess("0xa", some, [], 0.0, mk, S, NOW))["X3"]["passed"] is True  # 10% at 95c+: allowed (limit 15%)
    pricey = [Fill(f.ts, f.side, 0.96 if i % 5 == 0 else f.price, f.usdc, f.shares, f.token, f.cid, f.outcome) for i, f in enumerate(fills)]
    assert ex(M.assess("0xa", pricey, [], 0.0, mk, S, NOW))["X3"]["passed"] is False  # 20%

    idle = [f for f in fills if f.ts < NOW - 20 * DAY]  # nothing in the last 20 days
    assert ex(M.assess("0xa", idle, [], 0.0, mk, S, NOW))["X6"]["passed"] is False


def test_losing_streak_on_record_and_frequent_short_streaks():
    fills, mk = wallet(days=120, lose_every=1000, start=NOW - 120 * DAY)
    for f in fills[10:16]:  # six losses in a row 115 days ago: outside the 90-day record
        mk[f.cid] = resolved(f.cid, 1, f.ts + 3600)
    assert ex(M.assess("0xa", fills, [], 0.0, mk, S, NOW))["X4"]["passed"] is True
    for f in fills[100:106]:  # and 70 days ago: inside it
        mk[f.cid] = resolved(f.cid, 1, f.ts + 3600)
    x = ex(M.assess("0xa", fills, [], 0.0, mk, S, NOW))["X4"]
    assert x["passed"] is False and x["value"] == 6
    fills, mk = wallet(lose_every=1000)
    for start in (20, 40):  # two runs of four
        for f in fills[start : start + 4]:
            mk[f.cid] = resolved(f.cid, 1, f.ts + 3600)
    assert ex(M.assess("0xa", fills, [], 0.0, mk, S, NOW))["X4"]["passed"] is False


def test_ratio_follows_the_bankroll_and_the_minimum_order():
    fills, mk = wallet(usd=5000.0)  # $5k bets, two open at once ($10k): 1:10 fits $1,000
    rr = M.ratio_range([f for f in fills if f.ts > NOW - 90 * DAY], mk, S, NOW)
    assert rr["n"] == 10 and rr["n_max"] == pytest.approx(5000) and rr["copyable"]
    small, mk2 = wallet(usd=3.0)
    rr = M.ratio_range(small, mk2, {**S, "min_order": 5.0}, NOW)
    assert rr["n"] == 1 and not rr["copyable"]  # $3 bets can't be copied at a $5 minimum
    a = M.assess("0xa", small, [], 0.0, mk2, {**S, "min_order": 5.0}, NOW)
    assert M.status_of({**a, "exclusions": []}, 90.0) == "too_big"  # (exclusions, when any, take precedence)


def test_features_do_not_see_later_resolutions_and_label_reads_the_next_two_weeks():
    fills, mk = wallet()
    t = NOW - 30 * DAY
    late = {cid: Market(cid, True, t + DAY, m.prices, None) for cid, m in mk.items()}  # every market resolves after t
    a = M.assess("0xa", fills, [], 0.0, M.as_of(late, t), S, t)
    assert a["sample"] == 0  # nothing was finished yet at t
    lb = M.label(fills, mk, S, 1.0, t)
    assert lb["entered"] == 28 and lb["done"] == 28 and lb["safe"] is True and lb["pnl"] > 0
    loser = {cid: resolved(cid, 1, m.closed_ts) for cid, m in mk.items()}
    assert M.label(fills, loser, S, 1.0, t)["safe"] is False
    unresolved = {cid: Market(cid, False, None, [], None) for cid in mk}
    assert M.label(fills, unresolved, S, 1.0, t) is None  # nothing finished: no outcome to learn from
    assert M.label(fills, mk, S, 1.0, NOW + DAY)["safe"] is False  # stopped trading: nothing to copy


def test_snapshot_dates_are_weekly_and_need_history():
    ds = M.snapshot_dates(NOW - 100 * DAY, NOW)
    assert all(d % M.GRID == 0 for d in ds) and ds[0] >= NOW - 40 * DAY and ds[-1] <= NOW


def synthetic_rows(n_wallets=120, weeks=10, seed=1):
    """Snapshots where 'good' predicts a safe fortnight and 'noise' does not."""
    rnd = random.Random(seed)
    rows = []
    for w in range(n_wallets):
        skill = rnd.gauss(0, 1)
        for k in range(weeks):
            good = skill + rnd.gauss(0, 0.5)
            safe = rnd.random() < 1 / (1 + pow(2.718, -2 * skill))
            rows.append({"t": k * M.GRID, "features": {"good": good, "noise": rnd.gauss(0, 1), "gappy": None if k % 2 else good, "x3": good}, "safe": safe})
    return rows


def test_training_learns_the_predictive_indicator_and_tests_on_unseen_weeks():
    rows = synthetic_rows()
    m = M.train(rows, ["good", "noise", "gappy", "x3"])
    f = {x["name"]: x for x in m["features"]}
    assert f["good"]["rho"] > 0.3 and f["good"]["kept"] and f["good"]["w_ridge"] > 0
    assert abs(f["noise"]["w_corr"]) < 0.1
    assert not f["noise"]["kept"] or abs(f["noise"]["w_ridge"]) < 0.2
    assert "x3" not in f  # exclusions are gates, not inputs
    wf = m["walk_forward"]
    assert wf["folds"] and wf["folds"][0]["t"] == 2 * M.GRID + M.SETTLE  # first test week: three earlier weeks whose labels were known by then
    assert wf["corr"]["auc"] > 0.7 and wf["ridge"]["auc"] > 0.7
    assert m["method"] in ("corr", "ridge")
    for x in m["features"]:  # every ridge weight points the same way as its indicator's correlation
        assert x["w_ridge"] == 0 or (x["w_ridge"] > 0) == (x["rho"] > 0)
    p_hi, contrib = M.predict(m, {"good": 2.0, "noise": 0.0})
    import math as _m
    base = M.baseline(m)  # the breakdown adds up: average wallet + every push = the wallet's safety
    logit = _m.log(base / (1 - base)) + sum(c["effect"] for c in contrib)
    assert 1 / (1 + _m.exp(-logit)) == pytest.approx(p_hi)
    p_lo, _ = M.predict(m, {"good": -2.0, "noise": 0.0})
    assert p_hi > 0.8 > 0.2 > p_lo and contrib[0]["name"] in ("good", "gappy")
    cal = wf[m["method"]]["calibration"]
    assert sum(b["n"] for b in cal) == wf[m["method"]]["n"]


def test_fill_storage_round_trip_and_activity_rows():
    fills = [buy(NOW, 10, 0.5, "0xc1"), sell(NOW + 5, 4, 0.7, "0xc1"), buy(NOW + 9, 3, 0.25, "0xc2", 1)]
    assert decode(encode(fills)) == fills
    rows = [
        {"type": "TRADE", "side": "BUY", "timestamp": NOW, "price": 0.5, "usdc_size": 10, "size": 20, "condition_id": "0xc1", "outcome_index": 0, "token_id": "123"},
        {"type": "MERGE", "timestamp": NOW + 1}, {"type": "YIELD", "timestamp": NOW + 2},
    ]
    fs, pairs = fills_from_rows(rows)
    assert len(fs) == 1 and fs[0].token == "0xc1:0" and pairs == [NOW + 1]


def test_store_and_api(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    ms = ModelStore(tmp_path / "m0112.db", db)
    s = model_settings(ms.settings())
    key = skey_of(s)
    fills, mk = wallet()
    a = M.assess("0xaa", fills, [], 0.0, mk, s, NOW)
    m = M.train(synthetic_rows(), ["good", "noise"])
    v = ms.save_model(m, key)
    import time as _t

    now = int(_t.time())
    ms.save_score("0xaa", now, key, v, True, "target", 88.5, json.loads(json.dumps(a, default=lambda o: None)), [{"name": "good", "value": 1, "effect": 0.4}])
    ms.save_score("0xbb", now, key, v, True, "excluded", 91.0, {**a, "exclusions": [{**a["exclusions"][0], "passed": False}]}, [])
    ms.set_meta("status", {"at": now, "active": 2})
    ms.close()
    c = TestClient(create_app(db))
    r = c.get("/api/m0112").json()
    assert r["total"] == 1 and r["rows"][0]["wallet"] == "0xaa" and r["counts"] == {"target": 1, "excluded": 1}
    assert c.get("/api/m0112?show=all&sort=safety").json()["rows"][0]["wallet"] == "0xbb"
    assert c.get("/api/m0112?show=passing").json()["total"] == 1
    d = c.get("/api/m0112/0xAA").json()
    assert d["safety"] == 88.5 and len(d["exclusions"]) == 6 and d["contributions"][0]["name"] == "good"
    mm = c.get("/api/m0112-model").json()
    assert mm["model"]["version"] == v and mm["job_running"] and mm["threshold"] == M.SAFE_THRESHOLD == 30
    assert c.get("/api/m0112/0xcc").status_code == 404
    rk = c.get("/api/m0112?top=50").json()  # rank mode: 0xbb (91) is top 50% but excluded; 0xaa (88.5) is not inside it
    assert rk["cutoff"] == 91.0 and rk["total"] == 0 and rk["counts"] == {"excluded": 1, "watch": 1}
    rk = c.get("/api/m0112?top=100&show=all").json()
    assert rk["cutoff"] == 88.5 and {r["wallet"]: r["top_pct"] for r in rk["rows"]} == {"0xbb": 50.0, "0xaa": 100.0}
    assert [r["status"] for r in rk["rows"] if r["wallet"] == "0xaa"] == ["target"]
    assert c.get("/api/m0112?sort=bogus").status_code == 400


def test_api_without_the_model_job(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    r = TestClient(create_app(db)).get("/api/m0112")
    assert r.status_code == 503 and "python -m wallet_tracker m0112" in r.json()["detail"]


def test_safe_needs_a_real_return_not_just_no_loss():
    fills, mk = wallet(price=0.96, lose_every=10_000)  # never loses, but 96c + 3c slippage leaves 1% a win
    lb = M.label(fills, mk, S, 1.0, NOW - 30 * DAY)
    assert lb["pnl"] > 0 and lb["streak"] == 0 and lb["safe"] is False
    fills, mk = wallet(price=0.5)
    assert M.label(fills, mk, S, 1.0, NOW - 30 * DAY)["safe"] is True


def test_style_neutral_features_and_style():
    fills, mk = wallet(price=0.5)
    f = M.assess("0xa", fills, [], 0.0, mk, S, NOW)["features"]
    assert M.style_of(f) == "mid" and f["edge90"] == pytest.approx(0.75 - 0.53, abs=0.01)
    assert f["loss_to_win"] == pytest.approx(1 / (1 / 0.53 - 1), rel=0.01)  # one loss wipes ~1.1 wins at 53c
    hi, mk2 = wallet(price=0.85, lose_every=20)
    f2 = M.assess("0xa", hi, [], 0.0, mk2, S, NOW)["features"]
    assert M.style_of(f2) == "high" and f2["loss_to_win"] > 5  # at 88c one loss wipes ~7 wins
    assert "avg_entry" in M.NOT_INPUTS and "style_entry" in M.NOT_INPUTS


def test_weights_are_learned_per_style():
    rnd = random.Random(3)
    rows = []
    for w in range(400):
        st = (0.3, 0.6, 0.85)[w % 3]
        for k in range(8):
            a, b = rnd.gauss(0, 1), rnd.gauss(0, 1)
            # in the low style "a" decides safety; in the high style "b" does
            score = a if st == 0.3 else b if st == 0.85 else (a + b) / 2
            rows.append({"t": k * M.GRID, "features": {"a": a, "b": b, "style_entry": st}, "safe": rnd.random() < 1 / (1 + pow(2.718, -3 * score))})
    m = M.fit(rows, ["a", "b", "style_entry"])
    j = {f["name"]: i for i, f in enumerate(m["features"])}
    g = m["groups"]
    assert set(g) == {"low", "mid", "high"} and "style_entry" not in j
    assert g["low"]["w"][j["a"]] > g["low"]["w"][j["b"]] and g["high"]["w"][j["b"]] > g["high"]["w"][j["a"]]
    p_low, c = M.predict(m, {"a": 2.0, "b": -2.0, "style_entry": 0.3}, "corr")
    p_high, _ = M.predict(m, {"a": 2.0, "b": -2.0, "style_entry": 0.85}, "corr")
    assert p_low > 0.6 > 0.4 > p_high  # the same numbers mean different things in different styles
    import math as _m
    base = M.baseline(m, "corr", group="low")
    assert 1 / (1 + _m.exp(-(_m.log(base / (1 - base)) + sum(x["effect"] for x in c)))) == pytest.approx(p_low)


def test_fill_store_save_load_and_rebuild_marker(tmp_path):
    db = tmp_path / "tracker.db"
    Store(db).close()
    ms = ModelStore(tmp_path / "m0112.db", db)
    fills = [buy(NOW, 10, 0.5, "0xc1")]
    ms.save("0xw", NOW, NOW - DAY, fills, [NOW - 5], 0.1, True)
    d = ms.load("0xw")
    assert d["fills"] == fills and d["pairs"] == [NOW - 5] and d["rebate"] == pytest.approx(0.1)
    assert ms.built()["0xw"] == (NOW, None, True)
    ms.mark_built("0xw", "k1")
    ms.save("0xw", NOW + 1, NOW - DAY, fills, [], 0.0, True)  # a later download keeps the marker
    assert ms.built()["0xw"] == (NOW + 1, "k1", True)
    ms.close()
