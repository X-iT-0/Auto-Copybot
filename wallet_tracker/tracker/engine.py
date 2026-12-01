"""The live tracker: poll the global trade feed, queue every wallet seen, load its dashboard metrics.

Threads:
- feed poller   reads /v2/trades (takers and makers) every few seconds and walks back with
                the cursor until it meets the last trade it has seen, so there are no gaps.
- dispatcher    hands due wallets (the store is the queue) to a pool of workers.
- workers       load every metric for a wallet (tracker/metrics.py) and store it; for wallets that pass the
                cheap stage-1 filter, also run the daily copy-trading check (copycheck/replay.py).
- reporter      prints and stores a status line.

Refresh policy: a wallet's numbers are reloaded when it trades again (at most every 6 hours),
and every 3 days regardless, so resolved markets and cash changes show up for idle wallets too.
"""

from __future__ import annotations

import collections
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from ..copycheck.replay import MarketCache, check_wallet, settings_key
from ..polymarket.client import Client
from .metrics import METRICS_VERSION, CategoryCache, load_metrics
from .store import Store

REFRESH_ON_TRADE = 6 * 3600
REFRESH_IDLE = 3 * 86_400
COPY_REFRESH = 86_400  # copy checks are redone daily (their windows are 10-30 days)
FEED_OVERLAP = 60  # seconds of feed re-read each poll, to catch late rows


def trade_key(r: dict) -> tuple:
    return (r.get("transaction_hash"), r.get("proxy_wallet"), r.get("token_id"), r.get("side"), r.get("size"), r.get("price"))


class Tracker:
    def __init__(self, store: Store, client: Client | None = None, workers: int = 32, poll_seconds: float = 5.0, max_feed_pages: int = 20):
        self.store, self.client = store, client or Client()
        self.workers, self.poll_seconds, self.max_feed_pages = workers, poll_seconds, max_feed_pages
        self.stop = threading.Event()
        self.inflight: set[str] = set()
        self.inflight_lock = threading.Lock()
        self.watermark: int | None = None
        self.recent: collections.Counter = collections.Counter()  # trade keys seen in the overlap window
        self.recent_ts: dict[tuple, int] = {}
        self.stats = collections.Counter()
        self.scored_times: collections.deque[float] = collections.deque()
        self.calls_times: collections.deque[tuple[float, int]] = collections.deque()
        self.started = time.time()
        self.categories = CategoryCache(store)
        self.markets = MarketCache(store)
        self.copy_inflight: set[str] = set()
        self.copy_cap = max(2, workers // 4)  # most of the pool keeps loading metrics
        self.copy_times: collections.deque[float] = collections.deque()

    # ------------------------------------------------ feed

    def read_feed(self) -> list[dict]:
        """New feed rows since the last poll, oldest first."""
        rows, cursor, pages = [], None, 0
        floor = (self.watermark - FEED_OVERLAP) if self.watermark else None
        # The feed is served with Cache-Control max-age=300: identical URLs return a stale page for
        # up to 5 minutes. A future `end` that changes every second makes each poll's URL new; it is
        # kept fixed across the pages of one poll, as the keyset cursor requires (Phase 3 finding).
        end = int(time.time()) + 86_400
        while True:
            d = self.client.get("trades", limit=1000, taker_only="false", end=end, cursor=cursor)
            page = d.get("data") or []
            rows += page
            pages += 1
            cursor = (d.get("pagination") or {}).get("next_cursor")
            if not page or floor is None or not cursor or min(r["timestamp"] for r in page) <= floor:
                break
            if pages >= self.max_feed_pages:
                self.stats["feed_gaps"] += 1
                break
        self.stats["feed_pages"] += pages
        if floor is not None:
            rows = [r for r in rows if r["timestamp"] >= floor]
        # Count-based dedupe: one transaction can hold identical fills, so compare counts, not presence.
        batch = collections.Counter(trade_key(r) for r in rows)
        fresh: list[dict] = []
        taken: collections.Counter = collections.Counter()
        for r in sorted(rows, key=lambda r: r["timestamp"]):
            k = trade_key(r)
            if taken[k] < batch[k] - self.recent[k]:
                fresh.append(r)
                taken[k] += 1
        for k, n in batch.items():
            self.recent[k] = max(self.recent[k], n)
        for r in rows:
            self.recent_ts[trade_key(r)] = r["timestamp"]
        if rows:
            self.watermark = max(self.watermark or 0, max(r["timestamp"] for r in rows))
            cut = self.watermark - 2 * FEED_OVERLAP
            for k in [k for k, t in self.recent_ts.items() if t < cut]:
                del self.recent_ts[k]
                self.recent.pop(k, None)
        return fresh

    def on_trade(self, r: dict, now: int) -> None:
        w = r["proxy_wallet"].lower()
        row = self.store.see_wallet(w, "feed", int(r["timestamp"]), now)
        if row is None:
            self.stats["new_wallets"] += 1
        elif row["metrics_at"] and now - row["metrics_at"] >= REFRESH_ON_TRADE:
            self.store.schedule(w, now, 1)

    def feed_loop(self) -> None:
        while not self.stop.is_set():
            t0 = time.time()
            try:
                fresh = self.read_feed()
                now = int(time.time())
                for r in fresh:
                    self.on_trade(r, now)
                self.stats["polls"] += 1
                self.stats["feed_trades"] += len(fresh)
                self.store.set_meta("feed", {"watermark": self.watermark, "polled_at": now})
            except Exception as e:  # keep polling through transient failures
                self.stats["feed_errors"] += 1
                self.last_feed_error = repr(e)[:300]
            self.stop.wait(max(0.0, self.poll_seconds - (time.time() - t0)))

    # ------------------------------------------------ scoring

    def score(self, wallet: str, hint: int | None) -> None:
        now = int(time.time())
        try:
            m = load_metrics(self.client, wallet, self.categories, now=now, last_trade_hint=hint)
            self.store.save_metrics(m, now + REFRESH_IDLE)
            self.stats["scored"] += 1
            self.scored_times.append(time.time())
        except Exception as e:
            self.stats["score_errors"] += 1
            self.store.save_error(wallet, repr(e), now + 600)
        finally:
            with self.inflight_lock:
                self.inflight.discard(wallet)

    def copy_check(self, wallet: str, s: dict, key: str) -> None:
        now = int(time.time())
        try:
            report = check_wallet(self.client, wallet, self.markets, s, now)
            self.store.save_copy(report, key, now + COPY_REFRESH)
            last_buy = next((c for c in report["checks"] if c["id"] == "last_buy"), None)
            if last_buy and last_buy["passed"] is not True:
                self.store.schedule(wallet, now, 1)  # stored "last trade" disagrees with its fills: reload metrics so stage 1 drops it
            self.stats["copy_checked"] += 1
            self.copy_times.append(time.time())
        except Exception as e:
            self.stats["copy_errors"] += 1
            self.store.save_copy_error(wallet, repr(e), now, key, now + 3600)
        finally:
            with self.inflight_lock:
                self.copy_inflight.discard(wallet)

    def dispatch_copy(self, pool: ThreadPoolExecutor) -> None:
        with self.inflight_lock:
            free, busy = self.copy_cap - len(self.copy_inflight), set(self.copy_inflight)
        if free <= 0:
            return
        s = self.store.copy_settings()
        key = settings_key(s)
        for w in self.store.copy_due(int(time.time()), free, busy, s, key):
            with self.inflight_lock:
                self.copy_inflight.add(w)
            pool.submit(self.copy_check, w, s, key)

    def dispatch_loop(self, pool: ThreadPoolExecutor) -> None:
        cap = self.workers * 2
        while not self.stop.is_set():
            try:
                self.dispatch_copy(pool)
            except Exception as e:  # a bad settings row must not stop metric loading
                self.stats["copy_errors"] += 1
                self.last_copy_error = repr(e)[:300]
            with self.inflight_lock:
                free, busy = cap - len(self.inflight), set(self.inflight)
            if free > 0:
                for row in self.store.due(int(time.time()), free, busy):
                    with self.inflight_lock:
                        self.inflight.add(row["wallet"])
                    pool.submit(self.score, row["wallet"], row["last_trade_ts"])
            self.stop.wait(0.5)

    # ------------------------------------------------ seed, status, run

    def seed_leaderboards(self, per_board: int = 1000) -> int:
        """Queue wallets from the PnL leaderboards (week, month, all time) at low priority."""
        now, n = int(time.time()), 0
        for period in ("week", "month", "all"):
            got = 0
            for page in self.client.pages("leaderboard", time_period=period, sort_by="PNL"):
                for r in page:
                    if self.store.see_wallet(r["user_id"].lower(), "leaderboard", None, now) is None:
                        n += 1
                got += len(page)
                if got >= per_board:
                    break
        return n

    def status(self) -> dict:
        now = time.time()
        for q in (self.scored_times, self.copy_times):
            while q and now - q[0] > 60:
                q.popleft()
        self.calls_times.append((now, self.client.calls))
        while len(self.calls_times) > 1 and now - self.calls_times[0][0] > 60:
            self.calls_times.popleft()
        t0, c0 = self.calls_times[0]
        calls_per_min = (self.client.calls - c0) / max(now - t0, 1) * 60
        c = self.store.counts()
        return {
            "at": int(now),
            "uptime_s": int(now - self.started),
            "polls": self.stats["polls"],
            "feed_trades": self.stats["feed_trades"],
            "feed_lag_s": int(now - self.watermark) if self.watermark else None,
            "feed_gaps": self.stats["feed_gaps"],
            "feed_errors": self.stats["feed_errors"],
            "wallets_known": c["total"],
            "backlog": self.store.backlog(int(now)),
            "inflight": len(self.inflight),
            "scored": self.stats["scored"],
            "scored_per_min": len(self.scored_times),
            "api_calls_per_min": round(calls_per_min),
            "score_errors": self.stats["score_errors"],
            "with_metrics": c.get("scored", 0),
            "copy_checked": self.stats["copy_checked"],
            "copy_per_min": len(self.copy_times),
            "copy_errors": self.stats["copy_errors"],
        }

    def report_loop(self, every: float) -> None:
        while not self.stop.wait(every):
            s = self.status()
            self.store.set_meta("status", s)
            print(
                f"{time.strftime('%H:%M:%S')}  feed {s['feed_trades']:,} trades lag {s['feed_lag_s']}s gaps {s['feed_gaps']} err {s['feed_errors']} | "
                f"wallets {s['wallets_known']:,} backlog {s['backlog']:,} | scored {s['scored']:,} ({s['scored_per_min']}/min, {s['api_calls_per_min']} calls/min, err {s['score_errors']}) | "
                f"with metrics {s['with_metrics']:,} | copy checks {s['copy_checked']:,} ({s['copy_per_min']}/min, err {s['copy_errors']})",
                flush=True,
            )

    def run(self, duration: float | None = None, report_every: float = 30.0) -> dict:
        n = self.store.schedule_unscored(int(time.time()))
        if n:
            print(f"queued {n:,} wallets that have no metrics yet", flush=True)
        n = self.store.schedule_stale_metrics(int(time.time()), METRICS_VERSION)
        if n:
            print(f"queued {n:,} wallets to reload with the metrics fix (v{METRICS_VERSION})", flush=True)
        with ThreadPoolExecutor(self.workers, thread_name_prefix="score") as pool:
            threads = [
                threading.Thread(target=self.feed_loop, name="feed", daemon=True),
                threading.Thread(target=self.dispatch_loop, args=(pool,), name="dispatch", daemon=True),
                threading.Thread(target=self.report_loop, args=(report_every,), name="report", daemon=True),
            ]
            for t in threads:
                t.start()
            end = time.time() + duration if duration else None
            try:
                while not self.stop.is_set() and (end is None or time.time() < end):
                    time.sleep(1)  # short sleeps keep Ctrl+C responsive on Windows
            except KeyboardInterrupt:
                print("stopping...", flush=True)
            self.stop.set()
            for t in threads:
                t.join(timeout=10)
            pool.shutdown(wait=True, cancel_futures=True)  # drop queued wallets; only the ones already loading finish
        s = self.status()
        self.store.set_meta("status", s)
        return s
