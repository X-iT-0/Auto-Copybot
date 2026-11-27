"""Polymarket Data API v2 client: public routes, no keys, rate-limited and retried.

Limits from docs.polymarket.com/api-reference/rate-limits (per IP, 10-second windows):
all /v2 800, /v2/trades 300, /v2/positions 200, /v2/activity 200. We stay at 80% of each.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Iterator

BASE = "https://data-api.polymarket.com/v2"
GAMMA = "https://gamma-api.polymarket.com"
POLYGON_RPC = "https://polygon-bor-rpc.publicnode.com"
USER_AGENT = "wallet-tracker/0.1"
WINDOW = 10.0
# Gamma (market metadata) and the public Polygon RPC have their own budgets, kept well under their limits.
LIMITS = {"_all": 640, "trades": 240, "positions": 160, "activity": 160, "gamma": 600, "rpc": 100}

# Collateral a Polymarket wallet can hold as cash: pUSD (current) and USDC.e (before pUSD). Both 6 decimals.
CASH_TOKENS = ("0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb", "0x2791bca1f2de4661ed88a30c99a7a9449aa84174")


class ApiError(RuntimeError):
    pass


class RateLimiter:
    """Sliding-window limiter shared by all threads."""

    def __init__(self, limits: dict[str, int] = LIMITS, window: float = WINDOW):
        self.limits, self.window = limits, window
        self.calls: dict[str, deque[float]] = {k: deque() for k in limits}
        self.lock = threading.Lock()

    def acquire(self, route: str) -> None:
        keys = ([] if route in ("gamma", "rpc") else ["_all"]) + ([route] if route in self.limits else [])
        while True:
            with self.lock:
                now = time.monotonic()
                wait = 0.0
                for k in keys:
                    q = self.calls[k]
                    while q and now - q[0] >= self.window:
                        q.popleft()
                    if len(q) >= self.limits[k]:
                        wait = max(wait, self.window - (now - q[0]))
                if wait <= 0:
                    for k in keys:
                        self.calls[k].append(now)
                    return
            time.sleep(wait)


class Client:
    def __init__(self, limiter: RateLimiter | None = None, timeout: float = 30.0, retries: int = 6):
        self.limiter = limiter or RateLimiter()
        self.timeout, self.retries = timeout, retries
        self.calls = 0
        self._count_lock = threading.Lock()

    def get(self, path: str, **params) -> dict:
        params = {k: v for k, v in params.items() if v is not None}
        return self._fetch(f"{BASE}/{path}?{urllib.parse.urlencode(params)}", path.split("/")[0])

    def _fetch(self, url: str, route: str, body: bytes | None = None):
        delay = 1.0
        for _ in range(self.retries):
            self.limiter.acquire(route)
            with self._count_lock:
                self.calls += 1
            try:
                headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
                if body is not None:
                    headers["Content-Type"] = "application/json"
                req = urllib.request.Request(url, data=body, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504):
                    time.sleep(float(e.headers.get("Retry-After") or delay))
                    delay = min(delay * 2, 30)
                    continue
                body = e.read()[:300].decode(errors="replace")
                raise ApiError(f"{e.code} {url}: {body}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                time.sleep(delay)
                delay = min(delay * 2, 30)
                last = e
                continue
        raise ApiError(f"gave up after {self.retries} tries: {url}" + (f" ({last})" if "last" in locals() else ""))

    def pages(self, path: str, **params) -> Iterator[list[dict]]:
        """Walk a cursor-paged route; yields one page of rows at a time. Filters are re-sent on every page."""
        cursor = None
        while True:
            d = self.get(path, **params, limit=1000, cursor=cursor)
            yield d.get("data") or []
            cursor = (d.get("pagination") or {}).get("next_cursor")
            if not cursor:
                return

    # -------------------------------------------------- named routes

    def user_stats(self, user: str) -> dict | None:
        return self.get("user-stats", user=user).get("data")

    def user_volume(self, user: str) -> dict | None:
        return self.get("user-volume", user=user).get("data")

    def activity_edge(self, user: str, first: bool, trades_only: bool = False) -> dict | None:
        """The wallet's first (first=True) or latest activity row.

        `trades_only` limits it to BUY/SELL fills. The latest-activity check (C2) must use it:
        Polymarket pays YIELD to holders every 24 hours, so "any activity" is always recent for a
        wallet that holds positions, even one that stopped trading months ago (found 25 Nov 2026).
        """
        rows = self.get("activity", user=user, start=1, limit=1, sort_direction="ASC" if first else "DESC", type="TRADE" if trades_only else None).get("data") or []
        return rows[0] if rows else None

    def user_pnl(self, user: str) -> list[dict]:
        """Polymarket's own daily PnL curve for the wallet since it joined (one point per day), oldest first.
        Each point carries realized_pnl, economic_pnl and the rest of the user-stats breakdown, as of that day."""
        return (self.get("user-pnl", user=user, interval="all", fidelity="1d").get("data") or {}).get("points") or []

    def portfolio_value(self, user: str) -> float | None:
        """Current value of the wallet's open positions, USD."""
        return (self.get("value", user=user).get("data") or {}).get("value")

    def event_tags(self, event_id: str) -> list[str]:
        """Tag slugs of a Gamma event (open or closed); [] for an event Gamma does not know.

        The tags route answers in under 1 KB; /events?id= returns every market's full text (about 14 MB per 50 events).
        """
        try:
            return [t["slug"] for t in self._fetch(f"{GAMMA}/events/{urllib.parse.quote(str(event_id))}/tags", "gamma") or [] if t.get("slug")]
        except ApiError as e:
            if str(e).startswith("404"):
                return []
            raise

    def gamma_markets(self, condition_ids: list[str], closed: bool) -> list[dict]:
        """Gamma market rows for up to ~25 condition ids (about 6 KB each). Gamma returns resolved markets
        only with closed=true and open ones only without it, so callers ask both ways."""
        q = [("condition_ids", c) for c in condition_ids] + [("limit", str(len(condition_ids) + 5))] + ([("closed", "true")] if closed else [])
        return self._fetch(f"{GAMMA}/markets?{urllib.parse.urlencode(q)}", "gamma") or []

    def cash(self, user: str) -> float:
        """Collateral held in the wallet (pUSD + USDC.e), read on chain with one batched balanceOf call."""
        calldata = "0x70a08231" + user.lower().removeprefix("0x").rjust(64, "0")
        batch = [{"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": [{"to": tok, "data": calldata}, "latest"]} for i, tok in enumerate(CASH_TOKENS)]
        out = self._fetch(POLYGON_RPC, "rpc", json.dumps(batch).encode())
        if not isinstance(out, list) or any("result" not in r for r in out):
            raise ApiError(f"balance lookup failed: {str(out)[:200]}")
        return sum(int(r["result"], 16) for r in out) / 1e6

    def recent_trades(self, limit: int = 1000) -> list[dict]:
        """The global trade feed, newest first."""
        return self.get("trades", limit=limit).get("data") or []
