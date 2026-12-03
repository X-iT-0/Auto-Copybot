"""API tests on a temporary store holding a few wallets with metrics."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.server.app import create_app
from wallet_tracker.tracker.metrics import WalletMetrics
from wallet_tracker.tracker.store import Store

NOW = 1_800_000_000
A, B, C, D = ("0x" + ch * 40 for ch in "abcd")


def m(wallet: str, **kw) -> WalletMetrics:
    base = dict(created_ts=NOW - 20 * 86400, age_days=20.0, last_trade_ts=NOW - 100, cash=50.0, open_value=10.0, volume_usdc=1000.0, trade_count=40,
                market_count=12, closed_count=10, open_count=2, avg_bet=25.0, pnl=300.0, win_rate=0.7, max_drawdown=40.0, categories={"sports": 8})
    return WalletMetrics(wallet, NOW, **{**base, **kw})


@pytest.fixture
def api(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    s = Store(path)
    s.save_metrics(m(A), None)
    s.save_metrics(m(B, age_days=2.0, pnl=-50.0, win_rate=0.4, cash=None, categories={"politics": 3, "mention-markets": 1}), None)
    s.save_metrics(m(C, age_days=90.0, pnl=9000.0, win_rate=0.65, max_drawdown=7000.0, volume_usdc=50_000.0, categories={"sports": 1, "crypto": 5}), None)
    s.see_wallet(D, "feed", NOW, NOW)  # seen, metrics not loaded yet: never listed
    s.set_meta("feed", {"watermark": NOW - 5, "polled_at": NOW - 2})
    s.close()
    monkeypatch.setattr("time.time", lambda: NOW)
    return TestClient(create_app(path, auth=False))


def wallets(api, **params) -> list[str]:
    r = api.get("/api/wallets", params=params)
    assert r.status_code == 200, r.text
    return [w["wallet"] for w in r.json()["rows"]]


def test_status(api):
    s = api.get("/api/status").json()
    assert s["wallets_known"] == 4 and s["wallets_with_metrics"] == 3
    assert s["tracker_running"] and s["feed_lag_s"] == 5
    assert s["categories"]["pop-culture"] == "Culture"


def test_all_wallets_sorted_by_pnl(api):
    r = api.get("/api/wallets").json()
    assert r["total"] == 3
    assert [w["wallet"] for w in r["rows"]] == [C, A, B]
    row = r["rows"][1]
    assert row["pnl"] == 300.0 and row["categories"] == {"sports": 8} and row["truncated"] is False


def test_range_filters(api):
    assert wallets(api, age_min=3) == [C, A]
    assert wallets(api, age_min=3, age_max=30) == [A]
    assert wallets(api, win_rate_min=60, drawdown_max=6000) == [A]  # win rate in percent
    assert wallets(api, pnl_max=0) == [B]
    assert wallets(api, volume_min=10_000) == [C]
    assert wallets(api, cash_min=1) == [C, A]  # unknown cash never matches a cash filter


def test_category_filter_matches_any(api):
    assert wallets(api, category="sports") == [C, A]
    assert wallets(api, category="mention-markets,crypto") == [C, B]
    assert api.get("/api/wallets", params={"category": "nope"}).status_code == 400


def test_sort_and_paging(api):
    assert wallets(api, sort="age", desc="false") == [B, A, C]
    assert wallets(api, sort="cash") == [A, C, B]  # ties by address, unknown last
    r = api.get("/api/wallets", params={"limit": 1, "offset": 1}).json()
    assert r["total"] == 3 and [w["wallet"] for w in r["rows"]] == [A]
    assert api.get("/api/wallets", params={"sort": "drop table"}).status_code == 400


def test_brackets_endpoints(api, tmp_path):
    import json
    import sqlite3
    import zlib

    from wallet_tracker.history.brackets import SCHEMA, overall

    assert api.get(f"/api/brackets/{A}").status_code == 503  # not built yet
    con = sqlite3.connect(tmp_path / "brackets.db")
    con.executescript(SCHEMA)
    data = {"30d": {"2,3": [15, 1000, -150, 10, 5, 0, 1000, 1400, 8, 4, 700, 1000]}, "all": {"2,3": [15, 1000, -150, 10, 5, 0, 1000, 1400, 8, 4, 700, 1000], "1,0": [5, 20, 30, 2, 3, 0, 20, 400, 1, 2, 10, 200]}}
    with con:
        con.execute("INSERT INTO brackets VALUES (?,?,?,?,?,?)", (A, NOW, NOW, 20, -120, zlib.compress(json.dumps(data).encode())))
    overall(con)
    con.close()
    r = api.get(f"/api/brackets/{A.upper().replace('0X', '0x')}").json()
    assert r["verdicts"]["all"]["cells"]["2,3"]["v"] in ("copy", "reduce", "skip", "few")
    assert r["windows"]["30d"]["2,3"][2] == -150 and r["size_bands"][2] == "$10–100" and r["price_bands"][3] == "60–85¢"
    assert api.get(f"/api/brackets/{B}").status_code == 404
    o = api.get("/api/brackets-overall").json()
    assert o["wallets"] == 1 and o["windows"]["all"]["2,3"] == {"sum": [15, 1000, -150, 10, 5, 0, 1000, 1400, 8, 4, 700, 1000], "wallets": 1, "leaking": 1}


def test_band_verdicts_endpoint(api, tmp_path):
    import sqlite3

    from wallet_tracker.history.verdicts import SCHEMA

    assert api.get("/api/band-verdicts").status_code == 503  # not built yet
    con = sqlite3.connect(tmp_path / "verdicts.db")
    con.executescript(SCHEMA)
    with con:
        con.executemany("INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (A, "all", 1, "directional", 500, 9000, 1200, 2000, 800, 4000, 1, 2, 1, 3, 0, "2,2", "3,3", "copy", 0.5, 2.0, 12.0, "half size"),
            (B, "all", 0, None, 50, 900, -100, 50, 150, 300, 0, 1, 1, 1, 0, None, "3,3", None, None, 40.0, None, None),
        ])
        con.execute("INSERT INTO meta VALUES ('built_at', '123')")
    con.close()
    r = api.get("/api/band-verdicts").json()
    assert [x["wallet"] for x in r["rows"]] == [A] and r["total"]["wallets"] == 1 and r["built_at"] == 123
    assert r["rows"][0]["size"] == 0.5 and r["rows"][0]["pause_days"] == 12
    assert [x["wallet"] for x in api.get("/api/band-verdicts?scope=all&sort=gap").json()["rows"]] == [B, A]
    r = api.get("/api/band-verdicts?scope=all&sort=gain&desc=false").json()
    assert [x["wallet"] for x in r["rows"]] == [B, A] and r["total"]["with_skip"] == 2
    assert api.get("/api/band-verdicts?sort=nope").status_code == 400


def test_candidates_endpoints(api, tmp_path):
    import json
    import sqlite3

    from wallet_tracker.copycheck.walkforward import CANDIDATES_SCHEMA

    assert api.get("/api/candidates").status_code == 503  # not built yet
    assert api.get("/api/copy-weights").status_code == 503
    (tmp_path / "copy_weights.json").write_text(json.dumps({"fitted_at": 1, "picks": 10, "base": -5.0, "weights": {
        "pattern": {"label": "Profit by timeframe", "points": {"none": 0, "mixed": 5, "fading": 2, "recovering": 0, "dip": 10, "all": 20},
                    "n": {"none": 0, "mixed": 3, "fading": 1, "recovering": 1, "dip": 2, "all": 3}}}}))
    C = "0x" + "c" * 40
    con = sqlite3.connect(tmp_path / "candidates.db")
    con.executescript(CANDIDATES_SCHEMA)
    ev = lambda pnl30, active, z, s95: (40, 0.1, z, 2.0, 0.1, 5000, pnl30, 0.2, 50, 100, active, 1.0, s95, 9000)  # noqa: E731
    prof = json.dumps({"pnl_w": [1, 2, 3, 4, 5]})
    with con:
        con.executemany("INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (A, "copy", 61.0, json.dumps({"pattern": "all"}), prof, *ev(900, 25, 7.0, 0.1), 2_000_000, 1_990_000, 0.05),  # judged again by refresh
            (B, "copy", 55.0, json.dumps({"pattern": "dip"}), prof, *ev(100, 5, 6.0, 0.1), None, None, 0.9),  # mostly combo markets
            (C, "observe", 52.0, json.dumps({"pattern": "all"}), prof, *ev(-40, 10, 4.0, 0.3), None, None, None),
        ])
        con.execute("INSERT INTO meta VALUES ('built_at', '1000000')")
        con.execute("INSERT INTO meta VALUES ('excluded', ?)", (json.dumps({"scanned": 10, "loss": 3, "few": 2, "weak": 1, "low": 1, "empty": 0}),))
    con.close()
    r = api.get("/api/candidates").json()
    assert r["counts"] == {"copy": 2, "observe": 1} and r["excluded"]["low"] == 1
    assert [x["wallet"] for x in r["rows"]] == [A, B]  # by score
    a = r["rows"][0]
    # the last buy counts from when the wallet was judged: refresh's time for A, the nightly build's for B
    assert a["calc_at"] == 2_000_000 and a["last_buy"] == 2_000_000 - 86400 and r["rows"][1]["last_buy"] == 1_000_000 - 86400
    # no history files in this test: the time the history is complete to is unknown
    assert a["as_of"] is None
    assert a["combo_share"] == 0.05 and [x["wallet"] for x in api.get("/api/candidates?sort=combo").json()["rows"]] == [B, A]
    assert a["missing"] == [] and [g["id"] for g in a["gates"]] == ["recent", "price95"]
    assert a["measures"][0]["class"] == "all" and a["measures"][0]["points"] == 20 and a["profile"]["pnl_w"][4] == 5
    o = api.get("/api/candidates?show=observe").json()
    assert o["rows"][0]["missing"] == ["recent", "price95"] and o["missing"] == {"recent": 1, "price95": 1, "score": 0}
    assert api.get(f"/api/candidates/{A.upper()}").json()["list"] == "copy"
    assert api.get("/api/candidates/0x" + "e" * 40).status_code == 404
    assert api.get("/api/candidates?show=half").status_code == 400  # the half-size list is gone (pause is a weighted measure)
    w = api.get("/api/copy-weights").json()
    assert w["copy_min"] == 50 and w["measures"][0]["classes"][0] == {"class": "mixed", "points": 5, "picks": 3}
