"""Load the dashboard metrics for one wallet: no rules, no early exit, every wallet gets every number.

Calls per wallet (about 7, more for wallets with thousands of positions):
1. user-stats                      -> join date, USD volume, trade count
2. first activity (if no join date) and latest trade (if the feed has not shown one) -> age, last trade
3. positions CLOSED, then OPEN, newest first -> win rate, market count, avg bet
   (OPEN also returns resolved-but-unredeemed rows, status REDEEMABLE, which count as closed)
4. user-pnl (daily curve)          -> max drawdown
5. value                           -> open position value
6. Polygon RPC balanceOf           -> cash (pUSD + USDC.e)
7. Gamma events, only for events not seen before -> categories (cached in the store)

Definitions:
- PnL: Polymarket's own all-time realized PnL (user-stats `realized_pnl`): trading profit after fees, not counting
  maker/taker rebates, rewards or open positions. Falls back to the sum over closed positions if missing.
- Win rate: share of closed positions (CLOSED + REDEEMABLE) with PnL above 0, over the wallet's whole history.
- Max drawdown: largest peak-to-trough fall of Polymarket's daily realized-PnL curve (user-pnl). Rebuilding it from
  positions is not reliable: an unredeemed losing position has no close time, and the guess moved one test wallet's
  drawdown between $5.9M and $16.2M; the official curve said $4.7M. Falls back to the position estimate if missing.
- Market count: distinct markets (condition ids) the wallet has held, open or closed.
- Avg bet: average amount paid into a position (average entry price x shares bought), over every position.
- Categories: the wallet's markets counted per category, from the Gamma tags of each market's event.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from . import rules
from .api import Client
from .history import position_from_row

# Gamma tag slug -> category label, in the dashboard's order.
CATEGORIES: dict[str, str] = {
    "sports": "Sports",
    "politics": "Politics",
    "crypto": "Crypto",
    "esports": "Esports",
    "iran": "Iran",
    "weather": "Weather",
    "finance": "Finance",
    "pop-culture": "Culture",
    "tech": "Tech",
    "geopolitics": "Geopolitics",
    "economy": "Economy",
    "mention-markets": "Mentions",
}
MAX_POSITION_PAGES = 50  # 50,000 positions per status, newest first; beyond that the numbers cover the newest ones only
# Bump when a change makes stored numbers wrong; the tracker then re-queues the affected wallets once.
METRICS_VERSION = 3  # 2: positions read newest first (the default order kept only winners); 3: official PnL and drawdown
MAX_NEW_EVENTS = 200  # Gamma lookups per wallet load; the cache is shared, so most events are already known


@dataclass
class WalletMetrics:
    wallet: str
    evaluated_at: int
    created_ts: int | None = None
    age_days: float | None = None
    last_trade_ts: int | None = None
    cash: float | None = None
    open_value: float | None = None
    volume_usdc: float | None = None
    trade_count: int | None = None
    market_count: int = 0
    closed_count: int = 0
    open_count: int = 0
    avg_bet: float | None = None
    pnl: float = 0.0
    win_rate: float | None = None
    max_drawdown: float = 0.0
    categories: dict[str, int] = field(default_factory=dict)  # slug -> markets in that category
    truncated: bool = False  # hit MAX_POSITION_PAGES


class CategoryCache:
    """event id -> category slugs, in memory and in the store, filled from Gamma on demand."""

    def __init__(self, store=None):
        self.store = store
        self.known: dict[str, tuple[str, ...]] = {}
        self.lock = threading.Lock()

    def resolve(self, client: Client, event_ids: list[str], max_new: int = MAX_NEW_EVENTS) -> dict[str, tuple[str, ...]]:
        """Categories of each event. Looks up at most `max_new` unknown events, in the order given; the rest stay
        unknown (absent from the result) until a later call, so a very active wallet fills in over a few refreshes."""
        with self.lock:
            missing = [e for e in event_ids if e not in self.known]
        if missing and self.store is not None:
            found = self.store.event_categories(missing)
            with self.lock:
                self.known.update(found)
            missing = [e for e in missing if e not in found]
        fetched: dict[str, tuple[str, ...]] = {}
        for e in missing[:max_new]:
            try:
                fetched[e] = tuple(t for t in client.event_tags(e) if t in CATEGORIES)
            except Exception:  # Gamma busy: keep what we have; the rest are looked up on the next refresh
                break
        if fetched:
            with self.lock:
                self.known.update(fetched)
            if self.store is not None:
                self.store.save_event_categories(fetched)
        with self.lock:
            return {e: self.known[e] for e in event_ids if e in self.known}


def _cost(r: dict) -> float:
    return float(r.get("avg_price") or 0) * float(r.get("total_size") or 0)


def curve_drawdown(points: list[dict], key: str = "realized_pnl") -> float:
    """Largest peak-to-trough fall of a PnL curve, starting from 0 (the wallet starts with no PnL)."""
    peak = dd = 0.0
    for p in points:
        v = p.get(key)
        if v is None:
            continue
        peak = max(peak, v)
        dd = max(dd, peak - v)
    return dd


def load_metrics(client: Client, wallet: str, categories: CategoryCache, now: int | None = None, last_trade_hint: int | None = None) -> WalletMetrics:
    now = int(now or time.time())
    wallet = wallet.lower()
    m = WalletMetrics(wallet, now)

    stats = client.user_stats(wallet) or {}
    pnl_block = stats.get("all_time_pnl") or {}
    m.volume_usdc = pnl_block.get("volume_usdc")
    m.trade_count = pnl_block.get("trade_count") or stats.get("trades")
    join = stats.get("join_date") or None
    first_ts = None
    if join is None:
        first = client.activity_edge(wallet, first=True)
        first_ts = first["timestamp"] if first else None
    m.created_ts = min([t for t in (join, first_ts) if t], default=None)
    m.age_days = round((now - m.created_ts) / rules.DAY, 2) if m.created_ts else None

    # A trade seen in the live feed is exact while the tracker runs; older hints may predate a gap, so ask.
    m.last_trade_ts = last_trade_hint
    if last_trade_hint is None or now - last_trade_hint > rules.DAY:
        # The API's answer wins: an old hint can be wrong (versions before 25 Nov 2026 stored daily YIELD payments
        # as trades), and keeping the larger of the two would keep that error forever.
        last = client.activity_edge(wallet, first=False, trades_only=True)
        m.last_trade_ts = last["timestamp"] if last else None

    # Explicit newest-first order. The API's default order is REALIZED_PNL descending (CLOSED) and
    # CURRENT_VALUE descending (OPEN), so a page cap would keep the biggest wins and drop the losses:
    # found 25 Nov 2026 on a wallet with 18,516 closed positions (win rate 89% shown, 52.7% real).
    rows: list[dict] = []
    for status in ("CLOSED", "OPEN"):
        for n, page in enumerate(client.pages("positions", user=wallet, status=status, sort_by="TIMESTAMP"), 1):
            rows += page
            if n >= MAX_POSITION_PAGES:
                m.truncated = True
                break

    closed = [position_from_row(r, now) for r in rows if r.get("status") in ("CLOSED", "REDEEMABLE")]
    m.closed_count = len(closed)
    m.open_count = len(rows) - len(closed)
    official = pnl_block.get("realized_pnl")
    m.pnl = round(official if official is not None else rules.total_pnl(closed), 2)
    m.win_rate = rules.win_rate(closed)
    try:
        m.max_drawdown = round(curve_drawdown(client.user_pnl(wallet)), 2)
    except Exception:  # keep the wallet listed; the position-based estimate is the fallback
        m.max_drawdown = round(rules.max_drawdown(closed), 2)
    m.market_count = len({r.get("condition_id") for r in rows if r.get("condition_id")})
    m.avg_bet = round(sum(_cost(r) for r in rows) / len(rows), 2) if rows else None

    newest_first = sorted(rows, key=lambda r: r.get("last_event_at") or 0, reverse=True)
    event_of = {r.get("condition_id"): str(r["event_id"]) for r in newest_first if r.get("event_id")}
    cats = categories.resolve(client, list(dict.fromkeys(event_of.values())))
    counts: dict[str, int] = {}
    for ev in event_of.values():
        for slug in cats.get(ev, ()):
            counts[slug] = counts.get(slug, 0) + 1
    m.categories = {k: counts[k] for k in CATEGORIES if k in counts}

    m.open_value = client.portfolio_value(wallet)
    try:
        m.cash = round(client.cash(wallet), 2)
    except Exception:  # the public RPC is best effort; a wallet still lists without its cash
        m.cash = None
    return m
