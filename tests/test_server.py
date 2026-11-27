"""API tests on a temporary store holding a few wallets with metrics."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from wallet_tracker.metrics import WalletMetrics
from wallet_tracker.server import create_app
from wallet_tracker.store import Store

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
    return TestClient(create_app(path))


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
