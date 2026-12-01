"""Tracker logic without the network: feed de-duplication and gaps, refresh policy, store."""

from __future__ import annotations

import pytest

from wallet_tracker.tracker.engine import REFRESH_IDLE, REFRESH_ON_TRADE, Tracker
from wallet_tracker.tracker.metrics import CategoryCache, WalletMetrics
from wallet_tracker.tracker.pnl import DAY
from wallet_tracker.tracker.store import Store

NOW = 1_800_000_000


class FakeClient:
    """Serves scripted feed pages: pages[i] is a list of rows, newest first; cursor = next index."""

    def __init__(self):
        self.polls: list[list[list[dict]]] = []
        self.calls = 0

    def get(self, path, **params):
        self.calls += 1
        assert path == "trades" and params["taker_only"] == "false"
        pages = self.polls[0]
        i = int(params.get("cursor") or 0)
        nxt = str(i + 1) if i + 1 < len(pages) else None
        if nxt is None:
            self.polls.pop(0)
        return {"data": pages[i], "pagination": {"next_cursor": nxt}}


def tr(ts: int, wallet: str = "0xa", tx: str | None = None, size: float = 1.0) -> dict:
    return {"timestamp": ts, "proxy_wallet": wallet, "transaction_hash": tx or f"tx{ts}{wallet}", "token_id": "t", "side": "BUY", "size": size, "price": 0.4}


@pytest.fixture
def tracker(tmp_path):
    t = Tracker(Store(tmp_path / "t.db"), client=FakeClient(), max_feed_pages=3)
    yield t
    t.store.close()


def test_overlap_rows_not_counted_twice(tracker):
    tracker.client.polls = [[[tr(100), tr(99), tr(98)]], [[tr(102), tr(101), tr(100), tr(99)]]]
    assert len(tracker.read_feed()) == 3
    assert [r["timestamp"] for r in tracker.read_feed()] == [101, 102]


def test_identical_fills_in_one_transaction_kept(tracker):
    twin = tr(100, tx="same")
    tracker.client.polls = [[[twin, dict(twin)]], [[tr(101), twin, dict(twin), dict(twin)]]]
    assert len(tracker.read_feed()) == 2
    fresh = tracker.read_feed()
    assert len(fresh) == 2  # the new trade and the third identical fill


def test_walks_back_with_cursor_until_it_meets_seen_trades(tracker):
    tracker.client.polls = [[[tr(1_000)]], [[tr(1_200), tr(1_150)], [tr(1_100), tr(1_050)], [tr(1_000), tr(900)]]]
    tracker.read_feed()
    assert [r["timestamp"] for r in tracker.read_feed()] == [1_050, 1_100, 1_150, 1_200]
    assert tracker.stats["feed_gaps"] == 0


def test_gap_counted_when_page_cap_reached(tracker):
    tracker.client.polls = [[[tr(1_000)]], [[tr(5_000)], [tr(4_000)], [tr(3_000)], [tr(2_000)]]]
    tracker.read_feed()
    tracker.read_feed()
    assert tracker.stats["feed_gaps"] == 1


# ---- on_trade and store transitions


def metrics(wallet: str, **kw) -> WalletMetrics:
    base = dict(created_ts=NOW - 20 * DAY, age_days=20.0, last_trade_ts=NOW - 100, cash=50.0, open_value=10.0, volume_usdc=1000.0, trade_count=40,
                market_count=12, closed_count=10, open_count=2, avg_bet=25.0, pnl=300.0, win_rate=0.7, max_drawdown=40.0, categories={"sports": 8, "politics": 4})
    return WalletMetrics(wallet, NOW, **{**base, **kw})


def test_new_wallet_queued_then_refreshed_only_after_six_hours(tracker):
    s = tracker.store
    tracker.on_trade(tr(NOW, wallet="0xQ"), NOW)
    assert s.due(NOW, 10, set())[0]["wallet"] == "0xq"
    s.save_metrics(metrics("0xq"), NOW + REFRESH_IDLE)
    assert s.due(NOW, 10, set()) == []
    tracker.on_trade(tr(NOW + 60, wallet="0xq"), NOW + 60)
    assert s.due(NOW + 60, 10, set()) == []  # fresh numbers: no reload
    later = NOW + REFRESH_ON_TRADE
    tracker.on_trade(tr(later, wallet="0xq"), later)
    assert [r["wallet"] for r in s.due(later, 10, set())] == ["0xq"]


def test_idle_wallet_refreshed_every_three_days(tracker):
    s = tracker.store
    tracker.on_trade(tr(NOW, wallet="0xi"), NOW)
    s.save_metrics(metrics("0xi"), NOW + REFRESH_IDLE)
    assert s.due(NOW + REFRESH_IDLE - 1, 10, set()) == []
    assert [r["wallet"] for r in s.due(NOW + REFRESH_IDLE, 10, set())] == ["0xi"]


def test_metrics_saved_with_category_list(tracker):
    s = tracker.store
    s.save_metrics(metrics("0xm", categories={"sports": 3, "mention-markets": 1}), None)  # unseen wallet gets a row
    r = s.db.execute("SELECT status, categories, cat_json, total_pnl, market_count FROM wallets WHERE wallet='0xm'").fetchone()
    assert r["status"] == "scored" and r["categories"] == ",sports,mention-markets,"
    assert r["total_pnl"] == 300.0 and r["market_count"] == 12


def test_refresh_error_keeps_scored_wallet_listed(tracker):
    s = tracker.store
    s.save_metrics(metrics("0xe"), None)
    s.save_error("0xe", "timeout", NOW + 600)
    assert s.db.execute("SELECT status FROM wallets WHERE wallet='0xe'").fetchone()[0] == "scored"


def test_wallets_without_metrics_queued_on_start(tracker):
    s = tracker.store
    s.see_wallet("0xold", "feed", NOW, NOW)
    s.db.execute("UPDATE wallets SET next_check_at=NULL WHERE wallet='0xold'")
    s.save_metrics(metrics("0xnew"), NOW + REFRESH_IDLE)
    assert s.schedule_unscored(NOW) == 1
    assert [r["wallet"] for r in s.due(NOW, 10, set())] == ["0xold"]


def test_event_categories_cached_and_capped(tracker):
    class Gamma:
        def __init__(self):
            self.asked: list[str] = []

        def event_tags(self, event_id):
            self.asked.append(event_id)
            return ["sports", "soccer"] if event_id == "1" else []

    g = Gamma()
    assert CategoryCache(tracker.store).resolve(g, ["1", "2", "3"], max_new=2) == {"1": ("sports",), "2": ()}  # "3" over the cap
    assert CategoryCache(tracker.store).resolve(g, ["1", "2", "3"]) == {"1": ("sports",), "2": (), "3": ()}  # 1, 2 from the store
    assert g.asked == ["1", "2", "3"]


OLD_SCHEMA = (
    "CREATE TABLE wallets (wallet TEXT PRIMARY KEY, source TEXT NOT NULL, first_seen INTEGER NOT NULL, last_trade_ts INTEGER, status TEXT NOT NULL, "
    "permanent INTEGER NOT NULL DEFAULT 0, priority INTEGER NOT NULL DEFAULT 2, next_check_at INTEGER, evaluated_at INTEGER, complete INTEGER, "
    "failed TEXT, grp TEXT, created_ts INTEGER, age_days REAL, closed_count INTEGER, total_pnl REAL, win_rate REAL, max_drawdown REAL, "
    "pnl_per_volume REAL, volume_usdc REAL, max_buy REAL, losing_streak INTEGER, results_json TEXT, positions_json TEXT, qualified_since INTEGER, "
    "errors INTEGER NOT NULL DEFAULT 0, last_error TEXT)"
)


def test_old_database_gains_new_columns(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.execute(OLD_SCHEMA)
    con.commit()
    con.close()
    s = Store(p)
    cols = {r[1] for r in s.db.execute("PRAGMA table_info(wallets)")}
    assert {"day_run", "days_30", "metrics_at", "cash", "categories"} <= cols
    s.close()


def test_stale_metrics_requeued_once_per_version(tracker):
    s = tracker.store
    s.save_metrics(metrics("0xloaded"), NOW + REFRESH_IDLE)
    s.see_wallet("0xnew", "feed", NOW, NOW)
    s.db.execute("UPDATE wallets SET next_check_at=NULL WHERE wallet='0xnew'")
    assert s.schedule_stale_metrics(NOW, 3) == 1
    assert [r["wallet"] for r in s.due(NOW, 10, set())] == ["0xloaded"]
    assert s.schedule_stale_metrics(NOW, 3) == 0  # already done for this version


def test_curve_drawdown():
    from wallet_tracker.tracker.metrics import curve_drawdown
    pts = [{"realized_pnl": v} for v in (-50, 100, 40, 160, 20, 90)] + [{"realized_pnl": None}]
    assert curve_drawdown(pts) == 140  # peak 160 -> 20
    assert curve_drawdown([{"realized_pnl": -30}]) == 30  # a fall from the starting 0 counts
    assert curve_drawdown([]) == 0
