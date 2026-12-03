"""The live engine behind the paper bots (COPY-M0112 stage 2; design: docs/WALLET-TRACKER-DOCS.md, Part 1 section 5).

It finds every fill of the watched wallets within seconds and hands each new one to the three paper bots (bots/paper.py),
with the live order books they price their copies against. Nothing here places an order.

What runs (threads of `python -m wallet_tracker live`):
- targets: every 60 s, the wallets to watch: each paper bot's suggestions (a: highest expected copy return; b: the same
  with a win rate of 55%+ and a drawdown cap; c: the smoothest by the old safe-fortnight model) and every wallet on a
  bot's copy list; and their open positions (Data API).
- cash: every 5 min, each watched wallet's cash on the chain (pUSD, Polymarket's collateral since the 2026 exchange).
- chain: every 1.5 s, the fill events of those wallets on Polymarket's exchange contracts (public Polygon node,
  eth_getLogs filtered by the order's maker = the wallet). This is the fast detector; a fill is known a block after it happens.
- api: the Data API's activity for each target, the slower backstop for a fill the chain poll missed.
- books: Polymarket's market websocket for every token a target or a bot holds or just traded: full order books.
- cash / account: each watched wallet's cash, and the user's own account (read-only), for the UI.

Fill event layout (Polymarket exchange, Nov 2026; checked against the Data API on real trades):
topics = [OrderFilled, orderHash, maker, taker]; data = [side (0 buy, 1 sell), tokenId, makerAmount, takerAmount, fee, ...].
Buy: makerAmount = USDC paid, takerAmount = shares; sell: the other way round. 6 decimals. The wallet's own order is
always the "maker" field (for a taker order the "taker" field is the exchange).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
import traceback
import urllib.parse
from collections import deque
from pathlib import Path

from ..copycheck.replay import DEFAULT_SETTINGS
from ..polymarket.client import GAMMA, ApiError, Client, RateLimiter
from . import account

POLYGON_RPC = "https://polygon-bor-rpc.publicnode.com"
EXCHANGES = ["0xe111180000d2663c0091e4f400237545b87b996b", "0xe2222d279d744050d28e00520010520000310f59", "0xe3333700ca9d93003f00f0f71f8515005f6c00aa"]
ORDER_FILLED = "0xd543adfd945773f1a62f74f0ee55a5e3b9b1a28262980ba90b1a89f2ea84d8ee"
CLOB = "https://clob.polymarket.com"
MARKET_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
CAP_MAX, NEVER_AT = 0.80, 0.95  # copy price cap ceiling; no copy of a buy at 95c+ (exclusion X3)
LIMITS = {"_all": 60, "trades": 10, "positions": 20, "activity": 40, "gamma": 60, "rpc": 80}
# the wallet's cash: Polymarket's collateral token (pUSD, found from the exchange's transfers, 27 Nov 2026) plus any USDC.e
CASH_TOKENS = {"pUSD": "0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb", "USDC.e": "0x2791bca1f2de4661ed88a30c99a7a9449aa84174"}
SUGGEST_DEFAULT = 10
B_MIN_WIN, B_MAX_MDD = 0.55, 0.20  # bot b: position win rate 90d at least 55%; copy drawdown 30d at most 20% of bankroll
KINDS = {
    "a": ("Max return", "Highest chance of a profitable copy × typical return, judged on each wallet's whole history (trajectory model)."),
    "b": ("Return, guarded", f"The same ranking among wallets with a 90-day win rate of {B_MIN_WIN * 100:.0f}%+ and a 30-day copy drawdown under {B_MAX_MDD * 100:.0f}% of the bankroll."),
    "c": ("Smooth", "The old safe-fortnight model: wallets that rarely have a losing fortnight, accepting lower returns."),
}


def suggest(scored: list[dict], kind: str, k: int | None = SUGGEST_DEFAULT, max_ratio: float | None = None) -> list[dict]:
    """The model's picks for one bot. scored rows: wallet, status, exp_ret, rank (chance of profit x typical return),
    p_profit, p_safe, win_rate90, mdd (share of bankroll). Only wallets that pass every hard rule, are copyable at the
    bankroll and have enough data (status target/watch); bots a and b take targets only (chance of profit >= 60%)."""
    ok = [r for r in scored if r.get("status") in ("target", "watch") and r.get("exp_ret") is not None
          and (max_ratio is None or (r.get("n") or 1.0) <= max_ratio)]  # copyable at 1:1 to 1:max_ratio
    # the copy model's rank (28 Nov 2026); a score from an older model falls back to its expected return
    best = lambda r: (-(r["rank"] if r.get("rank") is not None else r["exp_ret"]), -(r.get("score") or 0))
    good = lambda r: r["exp_ret"] > 0 and (r.get("p_profit") is None or r.get("status") == "target")
    if kind == "a":
        pool = sorted((r for r in ok if good(r)), key=best)
    elif kind == "b":
        pool = sorted((r for r in ok if good(r) and (r.get("win_rate90") or 0) >= B_MIN_WIN and (r.get("mdd") if r.get("mdd") is not None else 1) <= B_MAX_MDD),
                      key=best)
    elif kind == "c":
        pool = sorted((r for r in ok if r.get("p_safe") is not None), key=lambda r: -r["p_safe"])
    else:
        raise ValueError(kind)
    return pool[:k]


# ------------------------------------------------------------------ pure parts (tested)


def topic_of(wallet: str) -> str:
    return "0x" + wallet.lower().removeprefix("0x").rjust(64, "0")


def decode_fill(log: dict) -> dict:
    """One exchange fill event -> the wallet's side of it."""
    d = [int(log["data"][2 + 64 * i : 66 + 64 * i], 16) for i in range(5)]
    buy = d[0] == 0
    usdc, shares = (d[2], d[3]) if buy else (d[3], d[2])
    return {
        "wallet": "0x" + log["topics"][2][-40:], "side": "BUY" if buy else "SELL", "token": str(d[1]),
        "usdc": usdc / 1e6, "shares": shares / 1e6, "fee": d[4] / 1e6, "tx": log["transactionHash"], "log_index": int(log["logIndex"], 16),
        "block": int(log["blockNumber"], 16), "block_ts": int(log["blockTimestamp"], 16) if log.get("blockTimestamp") else None,
        "role": "taker" if "0x" + log["topics"][3][-40:] in EXCHANGES else "maker",
    }


def merge_fills(parts: list[dict]) -> list[dict]:
    """A wallet's order filled against several others in one transaction: one fill per (tx, wallet, token, side)."""
    out: dict[tuple, dict] = {}
    for p in parts:
        k = (p["tx"], p["wallet"], p["token"], p["side"])
        if k in out:
            o = out[k]
            o["usdc"] += p["usdc"]
            o["shares"] += p["shares"]
            o["fee"] += p["fee"]
            o["parts"] += 1
        else:
            out[k] = {**p, "parts": 1}
    for o in out.values():
        o["price"] = o["usdc"] / o["shares"] if o["shares"] else None
        o["id"] = f"{o['tx']}:{o['wallet']}:{o['token']}:{o['side']}"
    return list(out.values())


def apply_book_msg(books: dict, msg: dict) -> set[str]:
    """Market-websocket message -> books; returns the tokens changed. books[token] = {"bids": {p: s}, "asks": {p: s}, "ts"}."""
    changed = set()
    kind = msg.get("event_type")
    if kind == "book":
        t = msg["asset_id"]
        books[t] = {"bids": {float(x["price"]): float(x["size"]) for x in msg.get("bids", [])},
                    "asks": {float(x["price"]): float(x["size"]) for x in msg.get("asks", [])}, "ts": int(msg.get("timestamp", 0)) / 1000}
        changed.add(t)
    elif kind == "price_change":
        for c in msg.get("price_changes", []):
            b = books.get(c["asset_id"])
            if b is None:
                continue
            side = b["bids"] if c["side"] == "BUY" else b["asks"]
            p, sz = float(c["price"]), float(c["size"])
            if sz <= 0:
                side.pop(p, None)
            else:
                side[p] = sz
            # Each change carries the book's best bid/ask after it. Levels beyond them are stale (consumed or
            # cancelled without their own message): drop them, or a stale bid can mark a 1¢ share at 50¢.
            if c.get("best_bid") not in (None, ""):
                bb = float(c["best_bid"])
                for q in [q for q in b["bids"] if q > bb + 1e-9]:
                    del b["bids"][q]
            if c.get("best_ask") not in (None, ""):
                ba = float(c["best_ask"])
                for q in [q for q in b["asks"] if q < ba - 1e-9]:
                    del b["asks"][q]
            b["ts"] = int(msg.get("timestamp", 0)) / 1000
            changed.add(c["asset_id"])
    return changed


# ------------------------------------------------------------------ the live engine


class Live:
    def __init__(self, data_dir: Path, client: Client | None = None):
        self.m0112 = Path(data_dir) / "m0112.db"
        self.tracker_db = Path(data_dir) / "tracker.db"
        self.client = client or Client(RateLimiter(LIMITS))
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.targets: dict[str, dict] = {}
        self.positions: dict[str, list[dict]] = {}
        self.meta: dict[str, dict] = {}  # token -> title, outcome, condition id
        self.books: dict[str, dict] = {}
        self.fills: deque[dict] = deque(maxlen=500)  # recent fills of watched wallets (their tokens stay subscribed for 6 h)
        self.fill_ids: dict[str, dict] = {}
        self.chain_state = {"block": None, "polled_at": None, "error": None}  # the last block read
        self.settings = dict(DEFAULT_SETTINGS)
        self.bots: dict = {}  # name -> PaperBot (stage 3); each gets every new fill
        self.suggestions: dict[str, list[dict]] = {k: [] for k in KINDS}  # the first `suggest` of each: these are watched
        self.recommended: dict[str, list[dict]] = {k: [] for k in KINDS}  # every recommendation, best first (shown, not watched)
        self.scored: dict[str, dict] = {}
        self.cash: dict[str, dict] = {}  # wallet -> {"usd", "at", "tokens"}
        # the user's own account (address only, read-only): the one linked in the app's account settings, else .env
        self.my_address = self._linked_address() or account.address()
        self.my_account: dict = {"address": self.my_address}
        self._db = sqlite3.connect(self.m0112, check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute("CREATE TABLE IF NOT EXISTS live_fills (id TEXT PRIMARY KEY, wallet TEXT NOT NULL, ts INTEGER NOT NULL, fill TEXT NOT NULL)")
        self._db.execute("CREATE INDEX IF NOT EXISTS live_fills_ts ON live_fills(ts)")
        self._db.commit()
        for r in self._db.execute("SELECT fill FROM live_fills ORDER BY ts DESC LIMIT 300").fetchall()[::-1]:
            f = json.loads(r[0])
            self._add_fill(f, persist=False)

    # ---------------- helpers
    def _meta(self, key: str):
        r = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def _rpc(self, method: str, params: list):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        out = self.client._fetch(POLYGON_RPC, "rpc", body)
        if "error" in out:
            raise ApiError(f"rpc {method}: {out['error']}")
        return out["result"]

    def token_meta(self, token: str) -> dict:
        m = self.meta.get(token)
        if m:
            return m
        q = urllib.parse.urlencode({"clob_token_ids": token})
        try:
            rows = self.client._fetch(f"{GAMMA}/markets?{q}", "gamma") or self.client._fetch(f"{GAMMA}/markets?{q}&closed=true", "gamma") or []
        except ApiError:
            rows = self._clob_market_rows(token)  # Gamma refuses this IP at times
        m = {"title": None, "outcome": None, "cid": None}
        if rows:
            r = rows[0]
            ids = json.loads(r.get("clobTokenIds") or "[]")
            outs = json.loads(r.get("outcomes") or "[]")
            i = ids.index(token) if token in ids else None
            m = {"title": r.get("question"), "outcome": outs[i] if i is not None and i < len(outs) else None, "cid": r.get("conditionId")}
        with self.lock:
            self.meta[token] = m
        return m

    def _clob_market_rows(self, token: str) -> list[dict]:
        """token -> its market from the CLOB API (the book names the market), in Gamma's shape."""
        try:
            book = self.client._fetch(f"{CLOB}/book?token_id={token}", "gamma") or {}
            cid = book.get("market")
            mk = self.client._fetch(f"{CLOB}/markets/{cid}", "gamma") if cid else {}
        except ApiError:
            return []
        toks = (mk or {}).get("tokens") or []
        if not toks:
            return []
        return [{"question": mk.get("question"), "conditionId": cid, "clobTokenIds": json.dumps([str(t["token_id"]) for t in toks]),
                 "outcomes": json.dumps([t.get("outcome") for t in toks])}]

    # ---------------- targets and positions
    def refresh_targets(self) -> None:
        con = sqlite3.connect(f"file:{self.m0112.as_posix()}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        listed = {w for b in self.bots.values() for w in b.copy_list()}
        try:
            now = int(time.time())
            rows = con.execute("SELECT wallet, status, safety, n, excluded, report FROM scores WHERE active = 1 AND scored_at >= ?", (now - 2 * 86_400,)).fetchall()
            seen = {r["wallet"] for r in rows}
            extra = list(listed - seen)
            for i in range(0, len(extra), 500):
                chunk = extra[i : i + 500]
                rows += con.execute(f"SELECT wallet, status, safety, n, excluded, report FROM scores WHERE wallet IN ({','.join('?' * len(chunk))})", chunk).fetchall()
        finally:
            con.close()
        scored = {}
        for r in rows:
            rep = json.loads(r["report"])
            f = rep.get("features") or {}
            scored[r["wallet"]] = {
                "wallet": r["wallet"], "status": r["status"], "n": r["n"], "excluded": json.loads(r["excluded"] or "[]"),
                "exp_ret": rep.get("exp_ret"), "p_safe": rep.get("p_safe"), "score": rep.get("score"), "score_pct": rep.get("score_pct"),
                "p_profit": rep.get("p_profit"), "usd14": rep.get("usd14"), "rank": rep.get("rank"),
                "safety": r["safety"], "style": rep.get("style"), "win_rate90": f.get("win_rate90"), "mdd": f.get("mdd"),
                "copy_pnl30": (rep.get("summary") or {}).get("copy_pnl30"), "exposure": (rep.get("ratio") or {}).get("exposure"),
                "trades_day": f.get("trades_day"), "pnl_per_volume": f.get("pnl_per_volume"), "own_ret90": f.get("own_ret90"),
            }
        sugg, rec = {}, {}
        for k in KINDS:
            b = self.bots.get(k)
            rec[k] = suggest(list(scored.values()), k, None, b.settings()["max_ratio"] if b else None)
            sugg[k] = rec[k][: int(b.settings()["suggest"]) if b else SUGGEST_DEFAULT]
        out = {}

        def tag(w: str, why: str) -> None:
            t = out.get(w)
            if t is None:
                base = scored.get(w) or {"wallet": w, "status": None, "n": 1.0, "safety": None, "exp_ret": None, "excluded": []}
                t = out[w] = {**base, "n": base.get("n") or 1.0, "why": []}
            t["why"].append(why)

        for k, lst in sugg.items():
            for r in lst:
                tag(r["wallet"], f"suggested {k}")
        for k, b in self.bots.items():
            for w in b.copy_list():
                tag(w, f"list {k}")
        try:
            con = sqlite3.connect(f"file:{self.tracker_db.as_posix()}?mode=ro", uri=True, timeout=30)
            r = con.execute("SELECT value FROM meta WHERE key='copy_settings'").fetchone()
            con.close()
            s = {**DEFAULT_SETTINGS, **(json.loads(r[0]) if r else {})}
        except sqlite3.Error:
            s = dict(DEFAULT_SETTINGS)
        with self.lock:
            self.scored = scored
            self.suggestions = sugg
            self.recommended = rec
            self.targets = out
            self.settings = s
        for b in self.bots.values():
            b.seed_list(sugg.get(b.name) or [])

    def refresh_cash(self) -> None:
        """Each watched wallet's cash on the chain (one batched eth_call per 100 wallets)."""
        ws = list(self.targets)
        for i in range(0, len(ws), 50):
            chunk = ws[i : i + 50]
            calls = [{"jsonrpc": "2.0", "id": k, "method": "eth_call", "params": [{"to": tok, "data": "0x70a08231" + w[2:].rjust(64, "0")}, "latest"]}
                     for k, (w, tok) in enumerate((w, tok) for w in chunk for tok in CASH_TOKENS.values())]
            out = self.client._fetch(POLYGON_RPC, "rpc", json.dumps(calls).encode())
            res = {o["id"]: o.get("result") for o in out} if isinstance(out, list) else {}
            now = time.time()
            for n, w in enumerate(chunk):
                parts = {}
                for m, name in enumerate(CASH_TOKENS):
                    v = res.get(n * len(CASH_TOKENS) + m)
                    if v:
                        parts[name] = int(v, 16) / 1e6
                if parts:
                    with self.lock:
                        self.cash[w] = {"usd": sum(parts.values()), "tokens": parts, "at": now}

    def _linked_address(self) -> str | None:
        path = self.tracker_db.parent / "auth.db"
        if not path.exists():
            return None
        try:
            con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                row = con.execute("SELECT settings FROM users ORDER BY id LIMIT 1").fetchone()
            finally:
                con.close()
            return (json.loads(row[0] or "{}").get("polymarket_address") or None) if row else None
        except (sqlite3.Error, ValueError):
            return None

    def set_my_address(self, address: str | None) -> None:
        """Account settings changed the linked address: show that one (or .env's again), refreshed now."""
        a = address or account.address()
        with self.lock:
            self.my_address = a
            self.my_account = {"address": a}
        threading.Thread(target=self.refresh_my_account, name="account", daemon=True).start()

    def refresh_my_account(self) -> None:
        """The user's own account: cash on chain, open positions and all-time results (public data only)."""
        a = self.my_address
        if not a:
            return
        out: dict = {"address": a, "at": time.time()}
        try:
            out["cash"] = self.client.cash(a)
        except ApiError:
            out["cash"] = None
        try:
            rows = self.client.get("positions", user=a, status="OPEN", limit=500).get("data") or []
            live = [r for r in rows if 0 < float(r.get("current_price") or 0) < 1 and r.get("status") != "REDEEMABLE"]
            out["open_n"] = len(live)
            out["open_value"] = sum(float(r.get("current_value") or r.get("currentValue") or 0) for r in live)
        except ApiError:
            out["open_n"] = out["open_value"] = None
        try:
            st = self.client.user_stats(a) or {}
            p = st.get("all_time_pnl") or {}
            out.update(pnl=p.get("realized_pnl"), fees=p.get("fees_paid"), volume=p.get("volume_usdc"), trades=p.get("trade_count"))
        except ApiError:
            pass
        with self.lock:
            self.my_account = out

    def refresh_positions(self) -> None:
        for w in list(self.targets):
            try:
                rows = self.client.get("positions", user=w, status="OPEN", limit=500).get("data") or []
            except ApiError:
                continue
            live = []
            for r in rows:
                if r.get("status") == "REDEEMABLE" or not (0 < float(r.get("current_price") or 0) < 1):
                    continue
                t = str(r["token_id"])
                with self.lock:
                    self.meta.setdefault(t, {"title": r.get("title"), "outcome": r.get("outcome"), "cid": r.get("condition_id")})
                live.append({"token": t, "title": r.get("title"), "outcome": r.get("outcome"), "size": r.get("current_size"), "avg_price": r.get("avg_price"),
                             "cur_price": r.get("current_price"), "value": r.get("current_value"), "pnl": r.get("unrealized_pnl"), "cost": r.get("total_cost_usdc"),
                             "end_date": r.get("end_date"), "slug": r.get("event_slug")})
            live.sort(key=lambda p: -(p["value"] or 0))
            with self.lock:
                self.positions[w] = live

    def watched_tokens(self) -> set[str]:
        with self.lock:
            toks = {p["token"] for ps in self.positions.values() for p in ps}
            toks |= {f["token"] for f in list(self.fills)[-100:] if time.time() - (f.get("block_ts") or 0) < 6 * 3600}
        for b in self.bots.values():
            toks |= b.open_tokens()
        return {t for t in toks if t}

    # ---------------- fills
    def _add_fill(self, f: dict, persist: bool = True) -> None:
        with self.lock:
            old = self.fill_ids.get(f["id"])
            if old:
                for k in ("api_at", "chain_at"):
                    if f.get(k) and not old.get(k):
                        old[k] = f[k]
                f = old
            else:
                self.fills.append(f)
                self.fill_ids[f["id"]] = f
        if persist:
            with self.lock:
                self._db.execute("INSERT OR REPLACE INTO live_fills VALUES (?,?,?,?)", (f["id"], f["wallet"], int(f.get("block_ts") or time.time()), json.dumps(f)))
                self._db.commit()
            if old is None and f.get("side"):
                for b in self.bots.values():
                    b.on_fill(f)

    def _enrich(self, f: dict) -> dict:
        m = self.token_meta(f["token"])
        t = self.targets.get(f["wallet"], {})
        f.update({"title": m.get("title"), "outcome": m.get("outcome"), "n": t.get("n") or 1.0})
        return f

    def poll_chain(self) -> None:
        head = int(self._rpc("eth_blockNumber", []), 16)
        with self.lock:
            last = self.chain_state["block"]
            wallets = list(self.targets)
        if last is None:
            last = head - 30  # start a minute back
        if not wallets or head <= last:
            with self.lock:
                self.chain_state.update(block=head if not wallets else last, polled_at=time.time())
            return
        frm = max(last + 1, head - 9_000)
        logs = self._rpc("eth_getLogs", [{"address": EXCHANGES, "fromBlock": hex(frm), "toBlock": hex(head), "topics": [ORDER_FILLED, None, [topic_of(w) for w in wallets]]}])
        now = time.time()
        for f in merge_fills([decode_fill(lg) for lg in logs]):
            if f["id"] in self.fill_ids:
                continue
            f["chain_at"] = now
            self._add_fill(self._enrich(f))
        with self.lock:
            self.chain_state.update(block=head, polled_at=now, error=None)

    def poll_api(self) -> None:
        t0 = time.time()
        since = getattr(self, "_api_since", {})
        for w in list(self.targets):
            start = since.get(w, int(t0) - 600)
            try:
                rows = self.client.get("activity", user=w, start=start, type="TRADE", limit=100).get("data") or []
            except ApiError:
                continue  # the chain poll is the main detector; try this wallet again next round
            now = time.time()
            for r in rows:
                tx, tok, side = r.get("transaction_hash"), str(r.get("token_id")), r.get("side")
                if not tx or side not in ("BUY", "SELL"):
                    continue
                fid = f"{tx}:{w}:{tok}:{side}"
                if fid in self.fill_ids:
                    if not self.fill_ids[fid].get("api_at"):
                        self._add_fill({"id": fid, "api_at": now})
                    continue
                if int(r["timestamp"]) < t0 - 300:
                    continue  # older than the API's usual delay: history, not a live trade (chain would have seen it)
                f = {"id": fid, "tx": tx, "wallet": w, "token": tok, "side": side, "usdc": float(r.get("usdc_size") or 0), "shares": float(r.get("size") or 0),
                     "fee": None, "price": float(r.get("price") or 0), "block_ts": int(r["timestamp"]), "role": None, "parts": 1, "api_at": now, "source": "api"}
                self._add_fill(self._enrich(f))
            since[w] = max([start] + [int(r["timestamp"]) for r in rows])
        self._api_since = since

    # ---------------- the market websocket
    async def _ws_main(self) -> None:
        import websockets

        while not self.stop.is_set():
            toks = sorted(self.watched_tokens())
            if not toks:
                await asyncio.sleep(2)
                continue
            try:
                async with websockets.connect(MARKET_WS, open_timeout=15, ping_interval=20, max_size=2**24) as ws:
                    await ws.send(json.dumps({"assets_ids": toks, "type": "market"}))
                    last_ping = time.time()
                    while not self.stop.is_set():
                        if set(self.watched_tokens()) - set(toks):
                            break  # new tokens: resubscribe
                        if time.time() - last_ping > 10:
                            await ws.send("PING")
                            last_ping = time.time()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 1.0)
                        except asyncio.TimeoutError:
                            continue
                        if not raw or raw[0] not in "[{":
                            continue  # PONG
                        msg = json.loads(raw)
                        with self.lock:
                            for m in msg if isinstance(msg, list) else [msg]:
                                apply_book_msg(self.books, m)
            except Exception:  # noqa: BLE001 - reconnect on anything
                await asyncio.sleep(3)

    # ---------------- run
    def _loop(self, fn, every: float, name: str) -> None:
        while not self.stop.is_set():
            t0 = time.time()
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                if name == "chain":
                    self.chain_state["error"] = f"{type(e).__name__}: {e}"[:200]
                if not isinstance(e, ApiError):
                    traceback.print_exc()
            self.stop.wait(max(0.2, every - (time.time() - t0)))

    def start(self) -> None:
        self.refresh_targets()

        def targets():
            self.refresh_targets()
            self.refresh_positions()

        for fn, every, name in ((targets, 60, "targets"), (self.poll_chain, 1.5, "chain"), (self.poll_api, 4, "api"), (self.refresh_cash, 300, "cash"), (self.refresh_my_account, 120, "account")):
            threading.Thread(target=self._loop, args=(fn, every, name), name=f"live-{name}", daemon=True).start()
        threading.Thread(target=lambda: asyncio.run(self._ws_main()), name="live-ws", daemon=True).start()
