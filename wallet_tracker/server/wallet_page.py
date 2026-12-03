"""One wallet's page, read live from the Polymarket Data API: its stats and profit/loss curve, the positions it holds now,
and the positions it closed in the last 1 day, 7 days, 30 days or 1 year. Answers are cached for a minute per wallet."""

from __future__ import annotations

import re
import threading
import time

from ..polymarket.client import Client

ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
CLOSED_PERIODS = {"1d": 86_400, "7d": 7 * 86_400, "30d": 30 * 86_400, "1y": 365 * 86_400}
MAX_ROWS = 5_000  # a wallet with more open or closed positions in the period shows its latest 5,000 (flagged as truncated)
TTL = 60.0
KEEP = ("condition_id", "title", "slug", "event_slug", "icon", "outcome", "avg_price", "current_price", "total_size", "current_size",
        "current_value", "realized_pnl", "unrealized_pnl", "total_pnl", "redeemable", "end_date", "first_entry_at", "last_event_at")


class WalletPage:
    def __init__(self, client: Client | None = None):
        self._client = client
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._lock = threading.Lock()

    @property
    def client(self) -> Client:
        if self._client is None:
            self._client = Client(retries=3, timeout=20.0)
        return self._client

    def _cached(self, key: tuple, fn):
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < TTL:
                return hit[1]
        out = fn()
        with self._lock:
            if len(self._cache) > 500:
                self._cache = {k: v for k, v in self._cache.items() if now - v[0] < TTL}
            self._cache[key] = (now, out)
        return out

    # -------------------------------------------------- the three answers

    def summary(self, wallet: str) -> dict:
        def build() -> dict:
            c = self.client
            stats = c.user_stats(wallet) or {}
            pnl = stats.get("all_time_pnl") or {}
            curve = [[p["timestamp"], round(p.get("position_pnl") or 0.0, 2)] for p in c.user_pnl(wallet) if p.get("timestamp")]
            return {
                "wallet": wallet, "joined": stats.get("join_date"), "trades": stats.get("trades"), "biggest_win": stats.get("biggest_win"),
                "value": c.portfolio_value(wallet), "volume": pnl.get("volume_usdc"),
                "pnl": pnl.get("position_pnl"), "realized_pnl": pnl.get("realized_pnl"), "unrealized_pnl": pnl.get("unrealized_pnl"),
                "curve": curve,
            }
        return self._cached(("summary", wallet), build)

    def open_positions(self, wallet: str) -> dict:
        def build() -> dict:
            rows, more = self._walk(wallet, status="OPEN", sort_by="CURRENT_VALUE")
            return {"wallet": wallet, "rows": rows, "truncated": more, "fetched_at": int(time.time())}
        return self._cached(("open", wallet), build)

    def closed_positions(self, wallet: str, period: str) -> dict:
        span = CLOSED_PERIODS[period]
        cutoff = int(time.time()) - span

        def build() -> dict:
            rows, more = self._walk(wallet, status="CLOSED", sort_by="TIMESTAMP", stop_before=cutoff)
            return {"wallet": wallet, "period": period, "since": cutoff, "rows": rows, "truncated": more, "fetched_at": int(time.time())}
        return self._cached(("closed", wallet, period), build)

    def _walk(self, wallet: str, status: str, sort_by: str, stop_before: int | None = None) -> tuple[list[dict], bool]:
        """Page through the wallet's positions; newest first when sorted by TIMESTAMP, stopping at the period's start."""
        out: list[dict] = []
        for page in self.client.pages("positions", user=wallet, status=status, sort_by=sort_by, sort_direction="DESC"):
            for r in page:
                if stop_before is not None and (r.get("last_event_at") or 0) < stop_before:
                    return out, False
                if len(out) >= MAX_ROWS:
                    return out, True
                out.append({k: r.get(k) for k in KEEP})
        return out, False
