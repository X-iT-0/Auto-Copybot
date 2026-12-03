"""The drawer's Wallet tab: open positions, closed positions cut at the period's start, the 5,000 cap and the cache."""

import time

from wallet_tracker.server import wallet_page as wp


class FakeClient:
    def __init__(self, pages):
        self._pages = pages
        self.calls = []

    def pages(self, path, **params):
        self.calls.append((path, params))
        yield from self._pages[params["status"]]


def row(ts, pnl=1.0):
    return {"condition_id": f"c{ts}", "title": "m", "outcome": "Yes", "avg_price": 0.5, "total_size": 10, "realized_pnl": pnl,
            "last_event_at": ts, "icon": "x", "proxy_wallet": "dropped"}


def test_closed_stops_at_the_periods_start_and_keeps_only_the_needed_fields():
    now = int(time.time())
    newest_first = [[row(now - 100), row(now - 3_600)], [row(now - 2 * 86_400), row(now - 3 * 86_400)]]
    c = FakeClient({"CLOSED": newest_first})
    out = wp.WalletPage(c).closed_positions("0xabc", "1d")
    assert [r["last_event_at"] for r in out["rows"]] == [now - 100, now - 3_600]
    assert out["truncated"] is False and "proxy_wallet" not in out["rows"][0]
    assert c.calls[0][1]["sort_by"] == "TIMESTAMP" and c.calls[0][1]["sort_direction"] == "DESC"


def test_open_positions_cap_and_cache(monkeypatch):
    monkeypatch.setattr(wp, "MAX_ROWS", 3)
    c = FakeClient({"OPEN": [[row(i) for i in range(5)]]})
    page = wp.WalletPage(c)
    out = page.open_positions("0xabc")
    assert len(out["rows"]) == 3 and out["truncated"] is True
    page.open_positions("0xabc")
    assert len(c.calls) == 1  # the second answer came from the cache
