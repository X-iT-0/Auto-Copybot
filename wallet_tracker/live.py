"""COPY-M0112 stage 2: live, read-only view of the target wallets (design: docs/COPY-M0112.md, section 5).

What runs (threads of `python -m wallet_tracker live`):
- targets: every 60 s, the wallets to watch (COPY-M0112 "Copy" under the threshold, the top 10% by rank, and pinned
  wallets) and their open positions (Data API).
- chain: every 1.5 s, the fill events of those wallets on Polymarket's exchange contracts (public Polygon node,
  eth_getLogs filtered by the order's maker = the wallet). This is the fast detector; a fill is known a block after it happens.
- api: the Data API's activity for each target, the slower backstop; it also measures how late the API is.
- books: Polymarket's market websocket for every token a target holds or just traded: full order books and the trade tape.

For each target BUY it records what a copy would have paid at the moment it was detected: the wallet's spend / its
ratio, filled against the live asks up to the copy's price cap (their price + slippage, never above 80c, nothing at 95c+).
No orders are placed: that is stage 3.

Fill event layout (Polymarket exchange, Nov 2026; checked against the Data API on real trades):
topics = [OrderFilled, orderHash, maker, taker]; data = [side (0 buy, 1 sell), tokenId, makerAmount, takerAmount, fee, ...].
Buy: makerAmount = USDC paid, takerAmount = shares; sell: the other way round. 6 decimals. The wallet's own order is
always the "maker" field (for a taker order the "taker" field is the exchange).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import statistics
import threading
import time
import traceback
import urllib.parse
from collections import deque
from pathlib import Path

from .api import GAMMA, ApiError, Client, RateLimiter
from .copytrade import DEFAULT_SETTINGS

POLYGON_RPC = "https://polygon-bor-rpc.publicnode.com"
EXCHANGES = ["0xe111180000d2663c0091e4f400237545b87b996b", "0xe2222d279d744050d28e00520010520000310f59", "0xe3333700ca9d93003f00f0f71f8515005f6c00aa"]
ORDER_FILLED = "0xd543adfd945773f1a62f74f0ee55a5e3b9b1a28262980ba90b1a89f2ea84d8ee"
CLOB = "https://clob.polymarket.com"
MARKET_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
CAP_MAX, NEVER_AT = 0.80, 0.95  # copy price cap ceiling; no copy of a buy at 95c+ (exclusion X3)
TOP_DEFAULT = 10.0  # rank tab default: the top 10%
LIMITS = {"_all": 60, "trades": 10, "positions": 20, "activity": 40, "gamma": 60, "rpc": 80}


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


def copy_estimate(asks: list[tuple[float, float]], their_price: float | None, their_usdc: float, n: float, s: dict) -> dict:
    """What a copy of one BUY would have paid against the asks (lowest first) at the moment it was seen."""
    want = their_usdc / n
    out = {"want_usd": want, "n": n}
    if their_price is None or their_price >= NEVER_AT:
        return {**out, "skip": "bought at 95¢ or more: never copied"}
    if want < s["min_order"]:
        return {**out, "skip": f"under the ${s['min_order']:g} minimum order"}
    cap = min(their_price + s["slippage"], CAP_MAX)
    if cap < their_price:
        return {**out, "skip": "their price is above the 80¢ cap", "cap": cap}
    left, cost, shares = want, 0.0, 0.0
    for price, size in asks:
        if price > cap + 1e-9 or left <= 1e-9:
            break
        take = min(left, price * size)
        cost += take
        shares += take / price
        left -= take
    avg = cost / shares if shares else None
    return {**out, "cap": cap, "filled_usd": cost, "unfilled_usd": max(0.0, left), "shares": shares, "avg_price": avg,
            "vs_theirs": avg - their_price if avg is not None else None, "best_ask": asks[0][0] if asks else None}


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
            b["ts"] = int(msg.get("timestamp", 0)) / 1000
            changed.add(c["asset_id"])
    return changed


def book_view(b: dict | None, depth: int = 15) -> dict | None:
    if b is None:
        return None
    bids = sorted(b["bids"].items(), key=lambda x: -x[0])[:depth]
    asks = sorted(b["asks"].items(), key=lambda x: x[0])[:depth]
    return {"bids": bids, "asks": asks, "ts": b["ts"], "best_bid": bids[0][0] if bids else None, "best_ask": asks[0][0] if asks else None}


# ------------------------------------------------------------------ the live engine


class Live:
    def __init__(self, data_dir: Path, client: Client | None = None, top: float = TOP_DEFAULT):
        self.m0112 = Path(data_dir) / "m0112.db"
        self.tracker_db = Path(data_dir) / "tracker.db"
        self.client = client or Client(RateLimiter(LIMITS))
        self.top = top
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.targets: dict[str, dict] = {}
        self.positions: dict[str, list[dict]] = {}
        self.meta: dict[str, dict] = {}  # token -> title, outcome, condition id
        self.books: dict[str, dict] = {}
        self.book_ver: dict[str, int] = {}
        self.tapes: dict[str, deque] = {}
        self.fills: deque[dict] = deque(maxlen=500)
        self.fill_ids: dict[str, dict] = {}
        self.seq = 0
        self.focus: dict[int, str] = {}  # websocket client id -> token it is looking at
        self.ws_state = {"connected": False, "tokens": 0, "messages": 0, "since": None, "error": None}
        self.chain_state = {"block": None, "polled_at": None, "error": None, "lag_s": None}
        self.api_state = {"polled_at": None, "error": None, "round_s": None}
        self.settings = dict(DEFAULT_SETTINGS)
        self.bot = None  # PaperBot (stage 3) gets every new fill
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

    def pins(self) -> list[str]:
        with self.lock:
            return list(self._meta("live_pins") or [])

    def set_pin(self, wallet: str, pinned: bool) -> list[str]:
        w = wallet.lower()
        with self.lock:
            pins = [p for p in self.pins() if p != w] + ([w] if pinned else [])
            self._db.execute("INSERT INTO meta VALUES ('live_pins', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(pins),))
            self._db.commit()
        self.refresh_targets()
        return pins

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
        rows = self.client._fetch(f"{GAMMA}/markets?{q}", "gamma") or self.client._fetch(f"{GAMMA}/markets?{q}&closed=true", "gamma") or []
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

    # ---------------- targets and positions
    def refresh_targets(self) -> None:
        con = sqlite3.connect(f"file:{self.m0112.as_posix()}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            now = int(time.time())
            rows = con.execute("SELECT wallet, status, safety, n, report FROM scores WHERE active = 1 AND scored_at >= ?", (now - 2 * 86_400,)).fetchall()
        finally:
            con.close()
        ranked = sorted(r["safety"] for r in rows if r["safety"] is not None)
        cutoff = ranked[min(len(ranked) - 1, int(len(ranked) * (1 - self.top / 100) + 0.999))] if ranked else None
        pins = set(self.pins())
        out = {}
        for r in rows:
            why = []
            if r["status"] == "target":
                why.append("threshold")
            if r["status"] in ("target", "watch") and cutoff is not None and r["safety"] is not None and r["safety"] >= cutoff:
                why.append(f"top {self.top:g}%")
            if r["wallet"] in pins:
                why.append("pinned")
            if why:
                rep = json.loads(r["report"])
                out[r["wallet"]] = {"wallet": r["wallet"], "status": r["status"], "safety": r["safety"], "n": r["n"], "why": why,
                                    "style": rep.get("style"), "copy_pnl30": (rep.get("summary") or {}).get("copy_pnl30"),
                                    "exposure": (rep.get("ratio") or {}).get("exposure")}
        for w in pins - set(out):  # pinned but not scored (yet): watch it anyway at 1:1
            out[w] = {"wallet": w, "status": None, "safety": None, "n": 1.0, "why": ["pinned"], "style": None, "copy_pnl30": None}
        try:
            con = sqlite3.connect(f"file:{self.tracker_db.as_posix()}?mode=ro", uri=True, timeout=30)
            r = con.execute("SELECT value FROM meta WHERE key='copy_settings'").fetchone()
            con.close()
            s = {**DEFAULT_SETTINGS, **(json.loads(r[0]) if r else {})}
        except sqlite3.Error:
            s = dict(DEFAULT_SETTINGS)
        with self.lock:
            self.targets = out
            self.settings = s
            self.cutoff = cutoff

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
            toks |= set(self.focus.values())
        if self.bot is not None:
            with self.bot.lock:
                toks |= {r[0] for r in self.bot.db.execute("SELECT token FROM bot_positions WHERE status='open'")}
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
            self.seq += 1
            f["seq"] = self.seq
        if persist:
            with self.lock:
                self._db.execute("INSERT OR REPLACE INTO live_fills VALUES (?,?,?,?)", (f["id"], f["wallet"], int(f.get("block_ts") or time.time()), json.dumps(f)))
                self._db.commit()
            if old is None and self.bot is not None and f.get("side"):
                self.bot.on_fill(f)

    def _enrich(self, f: dict) -> dict:
        m = self.token_meta(f["token"])
        t = self.targets.get(f["wallet"], {})
        f.update({"title": m.get("title"), "outcome": m.get("outcome"), "n": t.get("n") or 1.0})
        if f["side"] == "BUY":
            b = self.books.get(f["token"])
            if b is None:
                try:
                    raw = self.client._fetch(f"{CLOB}/book?token_id={f['token']}", "gamma")
                    asks = sorted((float(x["price"]), float(x["size"])) for x in raw.get("asks", []))
                except ApiError:
                    asks = []
            else:
                asks = sorted(b["asks"].items())
            f["copy"] = copy_estimate(asks, f.get("price"), f["usdc"], f["n"], self.settings)
        else:
            f["copy"] = {"follow": "sell the same share of the copy"}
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
        blk_ts = max((int(lg["blockTimestamp"], 16) for lg in logs if lg.get("blockTimestamp")), default=None)
        with self.lock:
            self.chain_state.update(block=head, polled_at=now, error=None, lag_s=(now - blk_ts) if blk_ts else self.chain_state.get("lag_s"))

    def poll_api(self) -> None:
        t0 = time.time()
        since = getattr(self, "_api_since", {})
        for w in list(self.targets):
            start = since.get(w, int(t0) - 600)
            try:
                rows = self.client.get("activity", user=w, start=start, type="TRADE", limit=100).get("data") or []
            except ApiError as e:
                self.api_state["error"] = str(e)[:200]
                continue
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
        self.api_state.update(polled_at=time.time(), round_s=time.time() - t0)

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
                    with self.lock:
                        self.ws_state.update(connected=True, tokens=len(toks), since=time.time(), error=None)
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
                            self.ws_state["messages"] += 1
                            for m in msg if isinstance(msg, list) else [msg]:
                                for t in apply_book_msg(self.books, m):
                                    self.book_ver[t] = self.book_ver.get(t, 0) + 1
                                if m.get("event_type") == "last_trade_price":
                                    t = m["asset_id"]
                                    tape = self.tapes.setdefault(t, deque(maxlen=60))
                                    tx = m.get("transaction_hash")
                                    tape.append({"ts": int(m.get("timestamp", 0)) / 1000, "price": float(m["price"]), "size": float(m["size"]), "side": m.get("side"),
                                                 "tx": tx, "target": any(f["tx"] == tx for f in list(self.fills)[-50:])})
                                    self.book_ver[t] = self.book_ver.get(t, 0) + 1
            except Exception as e:  # noqa: BLE001 - reconnect on anything
                with self.lock:
                    self.ws_state.update(connected=False, error=f"{type(e).__name__}: {e}"[:200])
                await asyncio.sleep(3)
        with self.lock:
            self.ws_state["connected"] = False

    # ---------------- run
    def _loop(self, fn, every: float, name: str) -> None:
        while not self.stop.is_set():
            t0 = time.time()
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                st = {"chain": self.chain_state, "api": self.api_state}.get(name)
                if st is not None:
                    st["error"] = f"{type(e).__name__}: {e}"[:200]
                if not isinstance(e, ApiError):
                    traceback.print_exc()
            self.stop.wait(max(0.2, every - (time.time() - t0)))

    def start(self) -> None:
        self.refresh_targets()

        def targets():
            self.refresh_targets()
            self.refresh_positions()

        for fn, every, name in ((targets, 60, "targets"), (self.poll_chain, 1.5, "chain"), (self.poll_api, 4, "api")):
            threading.Thread(target=self._loop, args=(fn, every, name), name=f"live-{name}", daemon=True).start()
        threading.Thread(target=lambda: asyncio.run(self._ws_main()), name="live-ws", daemon=True).start()

    # ---------------- what the UI reads
    def delays(self) -> dict:
        with self.lock:
            fs = list(self.fills)
        chain = [f["chain_at"] - f["block_ts"] for f in fs if f.get("chain_at") and f.get("block_ts")]
        api = [f["api_at"] - f["block_ts"] for f in fs if f.get("api_at") and f.get("block_ts")]
        med = lambda xs: round(statistics.median(xs), 1) if xs else None
        return {"chain_median_s": med(chain), "chain_n": len(chain), "api_median_s": med(api), "api_n": len(api)}

    def snapshot(self) -> dict:
        with self.lock:
            targets = [{**t, "positions": self.positions.get(w, []), "last_fill": max((f.get("block_ts") or 0 for f in self.fills if f["wallet"] == w), default=None)}
                       for w, t in self.targets.items()]
            return {
                "now": time.time(), "settings": self.settings, "top": self.top, "cutoff": getattr(self, "cutoff", None),
                "targets": sorted(targets, key=lambda t: -(t["safety"] or 0)), "fills": list(self.fills)[-150:][::-1], "seq": self.seq,
                "delays": self.delays(), "ws": dict(self.ws_state), "chain": dict(self.chain_state), "api": dict(self.api_state), "pins": self.pins(),
            }

    def token_view(self, token: str) -> dict:
        with self.lock:
            m = self.meta.get(token, {})
            return {"token": token, "title": m.get("title"), "outcome": m.get("outcome"), "book": book_view(self.books.get(token)),
                    "tape": list(self.tapes.get(token, []))[::-1][:40], "ver": self.book_ver.get(token, 0)}
