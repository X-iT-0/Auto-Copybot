"""COPY-M0112 stage 3: three copy bots in paper mode, side by side (design: docs/WALLET-TRACKER-DOCS.md, Part 1 section 4). No real orders.

The three bots differ only in which wallets the model suggests to them (27 Nov 2026; live.KINDS):
  a  max return: highest expected copy return, bumpier wallets accepted
  b  return, guarded: the same among wallets with a 90-day win rate of 55%+ and a 30-day copy drawdown under 20%
  c  smooth: the old safe-fortnight model
Each bot copies only the wallets on its own copy list. You add them with one click, or all suggestions at once; the
list starts with the model's suggestions the first time. Every bot has its own paper account, positions and decisions.

Every target fill the live view detects goes through `PaperBot.on_fill` of each bot, which decides as the real bot will
and fills against the live order book at that moment:

BUY  1. kill switch off (one switch for all bots), daily loss stop not hit, wallet on this bot's copy list, not paused,
        and still passing every hard rule in today's model run
     2. not a hedge of a position the copy already holds (the other side of a held market is never bought)
     3. their price under 95c; price cap = their price + slippage, at most 80c
     4. size = their spend / the wallet's ratio. Every listed wallet has its own `per_wallet` cash ($1,000, deposited
        when it joins the list), so the ratio is the wallet's peak open money / $1,000 (at least 1:1); a wallet that
        needs more than 1:`max_ratio` (1:100) is not copied; under the minimum order: skip
     5. trimmed so that no single bet can sink the account (never all-in): the wallet's share, at most `max_trade` of
        equity per buy, at most `max_market` of equity in one market across all wallets, and `reserve` of equity
        always kept in cash
     6. filled against the asks up to the cap (fill-and-kill: the rest is dropped, never chased); taker fee at the rate
        the target paid when it was the taker
SELL the same fraction of the copy as the target sold of the shares the copy mirrored, against the bids down to their
     price - slippage. Followed even after the wallet leaves the list, until the copy position is closed.
Resolution: positions settle at the market's payout; `streak_pause` losing copy positions in a row pause the wallet
(off for bot a, which accepts long streaks).

State lives in data/m0112.db (bot_<name>_* tables and meta), so the kill switch also works from the command line.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path

from ..polymarket.client import GAMMA, ApiError
from .live import CAP_MAX, KINDS, NEVER_AT, SUGGEST_DEFAULT

NAMES = tuple(KINDS)
DEFAULTS = {"daily_stop": 0.05, "streak_pause": 4, "suggest": SUGGEST_DEFAULT, "max_trade": 0.05, "max_market": 0.10, "reserve": 0.20,
            "per_wallet": 1000.0, "max_ratio": 100}
BOT_DEFAULTS = {"a": {"streak_pause": 0}}
LIMITS = {"daily_stop": (0.005, 1.0), "streak_pause": (0, 20), "suggest": (1, 50), "max_trade": (0.005, 0.5), "max_market": (0.01, 0.5), "reserve": (0.0, 0.9),
          "per_wallet": (10.0, 1e7), "max_ratio": (1, 100_000)}
INTS = {"streak_pause", "suggest", "max_ratio"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS {p}_positions (
    wallet TEXT NOT NULL, token TEXT NOT NULL, cid TEXT, title TEXT, outcome TEXT,
    shares REAL NOT NULL,
    cost REAL NOT NULL,                    -- cost basis of the shares still held
    fees REAL NOT NULL,                    -- taker fees paid on the buys
    proceeds REAL NOT NULL,                -- realized PnL of the sells so far (net of their cost basis and fees)
    their_shares REAL NOT NULL,            -- the target's shares this copy mirrors (for proportional sells)
    opened_at REAL NOT NULL, closed_at REAL, status TEXT NOT NULL, pnl REAL, payout REAL, mark REAL,
    PRIMARY KEY (wallet, token)
);
CREATE TABLE IF NOT EXISTS {p}_decisions (id TEXT PRIMARY KEY, ts REAL NOT NULL, wallet TEXT NOT NULL, decision TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS {p}_decisions_ts ON {p}_decisions(ts);
CREATE INDEX IF NOT EXISTS {p}_decisions_w ON {p}_decisions(wallet, ts);
CREATE TABLE IF NOT EXISTS {p}_events (ts REAL NOT NULL, kind TEXT NOT NULL, wallet TEXT, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS {p}_equity (ts REAL PRIMARY KEY, equity REAL NOT NULL, cash REAL NOT NULL, exposure REAL NOT NULL);
"""


def walk(levels: list[tuple[float, float]], usd: float | None = None, shares: float | None = None, limit: float = 1.0, buy: bool = True) -> tuple[float, float]:
    """Fill against book levels (asks lowest first for a buy, bids highest first for a sell) up to the limit price.
    Spend `usd` (buy) or sell `shares` (sell). Returns (shares, dollars)."""
    got_sh = got_usd = 0.0
    for price, size in levels:
        if (buy and price > limit + 1e-9) or (not buy and price < limit - 1e-9):
            break
        if buy:
            take = min(usd - got_usd, price * size)
            if take <= 1e-9:
                break
            got_usd += take
            got_sh += take / price
        else:
            take = min(shares - got_sh, size)
            if take <= 1e-9:
                break
            got_sh += take
            got_usd += take * price
    return got_sh, got_usd


def set_kill(data_dir: Path, on: bool, by: str = "command line") -> None:
    """The kill switch from another process (the CLI): every bot reads it before every order."""
    db = sqlite3.connect(Path(data_dir) / "m0112.db", timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    db.execute("INSERT INTO meta VALUES ('bot_kill', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(bool(on)),))
    for n in NAMES:
        db.executescript(SCHEMA.format(p=f"bot_{n}"))
        db.execute(f"INSERT INTO bot_{n}_events VALUES (?,?,?,?)", (time.time(), "kill", None, f"kill switch {'ON: no new orders' if on else 'off'} ({by})"))
    db.commit()
    db.close()


class PaperBot:
    def __init__(self, live, data_dir: Path, name: str = "a"):
        if name not in NAMES:
            raise ValueError(f"bot must be one of {NAMES}")
        self.live = live
        self.name = name
        self.p = f"bot_{name}"
        self.lock = threading.RLock()
        self.db = sqlite3.connect(Path(data_dir) / "m0112.db", check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.db.executescript(SCHEMA.format(p=self.p))
        self.db.commit()
        self.stop = threading.Event()
        if self._meta("account") is None:
            self.reset()

    # ---------------- state
    def _meta(self, key: str, default=None, glob: bool = False):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key if glob else f"{self.p}_{key}",)).fetchone()
        return json.loads(r[0]) if r else default

    def _set(self, key: str, value, glob: bool = False) -> None:
        self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key if glob else f"{self.p}_{key}", json.dumps(value)))
        self.db.commit()

    def settings(self) -> dict:
        return {**DEFAULTS, **BOT_DEFAULTS.get(self.name, {}), **(self._meta("settings") or {})}

    def set_settings(self, s: dict) -> dict:
        with self.lock:
            cur = self.settings()
            for k, (lo, hi) in LIMITS.items():
                if k in s:
                    v = float(s[k])
                    if not lo <= v <= hi:
                        raise ValueError(f"{k} must be from {lo} to {hi}")
                    cur[k] = int(v) if k in INTS else v
            self._set("settings", cur)
            self.event("settings", None, f"settings: daily stop {cur['daily_stop'] * 100:g}%, max {cur['max_trade'] * 100:g}% of equity per buy, "
                                         f"{cur['max_market'] * 100:g}% per market, {cur['reserve'] * 100:g}% cash kept, "
                                         + (f"pause after {cur['streak_pause']} losses" if cur["streak_pause"] else "no streak pause")
                                         + f", ${cur['per_wallet']:,.0f} per wallet, ratios up to 1:{cur['max_ratio']:g}")
            return cur

    def account(self) -> dict:
        return self._meta("account")

    def kill(self, on: bool, by: str = "page") -> None:
        with self.lock:
            self._set("bot_kill", bool(on), glob=True)
            self.event("kill", None, f"kill switch {'ON: no new orders' if on else 'off'} ({by})")

    def killed(self) -> bool:
        return bool(self._meta("bot_kill", False, glob=True))

    def paused(self) -> dict:
        return self._meta("paused", {}) or {}

    def pause(self, wallet: str, reason: str) -> None:
        with self.lock:
            p = self.paused()
            if wallet not in p:
                p[wallet] = {"reason": reason, "at": time.time()}
                self._set("paused", p)
                self.event("pause", wallet, f"paused: {reason}")

    def resume(self, wallet: str) -> None:
        with self.lock:
            p = self.paused()
            if p.pop(wallet, None) is not None:
                self._set("paused", p)
                self._set("streaks", {**(self._meta("streaks", {}) or {}), wallet: 0})
                self.event("resume", wallet, "resumed by you")

    # ---------------- the copy list
    def copy_list(self) -> list[str]:
        return list(self._meta("list") or [])

    def fund(self, wallets: list[str]) -> None:
        """Deposit `per_wallet` cash for every wallet that joins the list for the first time (paper money)."""
        with self.lock:
            funded = set(self._meta("funded") or [])
            new = [w for w in wallets if w not in funded]
            if not new:
                return
            a = self.account()
            each = self.settings()["per_wallet"]
            dep = each * len(new)
            a["bankroll"] += dep
            a["cash"] += dep
            a["day_start_equity"] = a.get("day_start_equity", 0) + dep
            self._set("account", a)
            self._set("funded", sorted(funded | set(new)))
            self.event("deposit", None, f"${dep:,.0f} deposited for {len(new)} new wallet{'s' if len(new) > 1 else ''} (${each:,.0f} each)")

    def seed_list(self, suggestions: list[dict]) -> None:
        """The first time the bot sees suggestions, its list starts with them (you can remove any)."""
        with self.lock:
            if self._meta("list") is None and suggestions:
                ws = [r["wallet"] for r in suggestions]
                self._set("list", ws)
                self.fund(ws)
                self.event("list", None, f"copy list started with the model's {len(ws)} suggestions")

    def set_list(self, wallets: list[str], on: bool) -> list[str]:
        ws = [w.lower() for w in wallets]
        bad = [w for w in ws if not (w.startswith("0x") and len(w) == 42)]
        if bad:
            raise ValueError(f"not a wallet address: {bad[0]}")
        with self.lock:
            cur = self.copy_list()
            if on:
                new = [w for w in dict.fromkeys(ws) if w not in cur]
                cur += new
                for w in new:
                    self.event("list", w, "added to the copy list")
                self._set("list", cur)
                self.fund(new)
            else:
                gone = [w for w in cur if w in ws]
                cur = [w for w in cur if w not in ws]
                for w in gone:
                    self.event("list", w, "removed from the copy list (open copies still follow its sells)")
            self._set("list", cur)
            return cur

    def reset(self) -> None:
        """Start a fresh paper account: `per_wallet` cash for every wallet on the copy list."""
        with self.lock:
            lst = self.copy_list()
            bank = self.settings()["per_wallet"] * len(lst)  # an empty list starts at $0; each wallet added deposits its cash
            for t in ("positions", "decisions", "events", "equity"):
                self.db.execute(f"DELETE FROM {self.p}_{t}")
            day = time.strftime("%Y-%m-%d", time.gmtime())
            self._set("account", {"bankroll": bank, "cash": bank, "started_at": time.time(), "day": day, "day_start_equity": bank, "day_stopped": False})
            self._set("funded", lst)
            self._set("paused", {})
            self._set("streaks", {})
            self.event("reset", None, f"paper account started with ${bank:,.0f} (${bank / max(1, len(lst)):,.0f} for each of {len(lst)} wallets)")

    def event(self, kind: str, wallet: str | None, text: str) -> None:
        self.db.execute(f"INSERT INTO {self.p}_events VALUES (?,?,?,?)", (time.time(), kind, wallet, text))
        self.db.commit()

    # ---------------- money
    def positions(self, status: str = "open", wallet: str | None = None) -> list[dict]:
        q = f"SELECT * FROM {self.p}_positions WHERE status=?" + (" AND wallet=?" if wallet else "") + " ORDER BY opened_at DESC"
        return [dict(r) for r in self.db.execute(q, (status, wallet) if wallet else (status,))]

    def open_tokens(self) -> set[str]:
        with self.lock:
            return {r[0] for r in self.db.execute(f"SELECT token FROM {self.p}_positions WHERE status='open'")}

    def mark(self, p: dict) -> float:
        b = self.live.books.get(p["token"])
        if b and b["bids"] and not (b["asks"] and max(b["bids"]) >= min(b["asks"])):  # a crossed book is stale: don't mark from it
            return max(b["bids"])
        return p["mark"] if p.get("mark") is not None else (p["cost"] / p["shares"] if p["shares"] else 0.0)

    def exposure(self, wallet: str | None = None) -> float:
        return sum(p["cost"] for p in self.positions() if wallet is None or p["wallet"] == wallet)

    def equity(self) -> float:
        return self.account()["cash"] + sum(p["shares"] * self.mark(p) for p in self.positions())

    def info(self, w: str) -> dict:
        return self.live.targets.get(w) or self.live.scored.get(w) or {"wallet": w, "n": 1.0}

    def selected(self) -> dict[str, dict]:
        """The wallets this bot copies: its copy list."""
        return {w: self.info(w) for w in self.copy_list()}

    def effective_ratio(self, t: dict, k: int = 0) -> tuple[float, float]:
        """(ratio, budget): every listed wallet has its own `per_wallet` cash; ratio = its peak open money / that."""
        budget = self.settings()["per_wallet"]
        exposure = t.get("exposure") or 0.0
        return max(t.get("n") or 1.0, math.ceil(exposure / budget) if exposure else 1.0), budget

    def _roll_day(self) -> dict:
        a = self.account()
        day = time.strftime("%Y-%m-%d", time.gmtime())
        if a["day"] != day:
            a.update(day=day, day_start_equity=self.equity(), day_stopped=False)
            self._set("account", a)
        return a

    # ---------------- decisions
    def on_fill(self, f: dict) -> None:
        with self.lock:
            if self.db.execute(f"SELECT 1 FROM {self.p}_decisions WHERE id=?", (f["id"],)).fetchone():
                return
            mine = f["wallet"] in self.copy_list() or self.db.execute(f"SELECT 1 FROM {self.p}_positions WHERE wallet=? AND status='open' LIMIT 1", (f["wallet"],)).fetchone()
            if not mine:
                return  # another bot's wallet (or only watched): nothing to decide here
            try:
                d = self._buy(f) if f["side"] == "BUY" else self._sell(f)
            except Exception as e:  # noqa: BLE001 - a bad fill must not stop the bot
                d = {"action": "error", "reason": f"{type(e).__name__}: {e}"}
            d.update({"their": {k: f.get(k) for k in ("side", "price", "usdc", "shares", "fee", "role", "block_ts", "chain_at", "api_at")},
                      "token": f["token"], "title": f.get("title"), "outcome": f.get("outcome"), "decided_at": time.time()})
            self.db.execute(f"INSERT OR REPLACE INTO {self.p}_decisions VALUES (?,?,?,?)", (f["id"], f.get("block_ts") or time.time(), f["wallet"], json.dumps(d)))
            self.db.commit()

    def _skip(self, reason: str, **kw) -> dict:
        return {"action": "skip", "reason": reason, **kw}

    def _buy(self, f: dict) -> dict:
        s, st, w = self.live.settings, self.settings(), f["wallet"]
        a = self._roll_day()
        if self.killed():
            return self._skip("kill switch on")
        if a.get("day_stopped"):
            return self._skip("daily loss stop: no new buys until 00:00 UTC")
        sel = self.selected()
        if w not in sel:
            return self._skip("not on this bot's copy list (open copy kept)")
        if w in self.paused():
            return self._skip(f"wallet paused: {self.paused()[w]['reason']}")
        fails = sel[w].get("excluded") or []
        if fails:
            return self._skip(f"fails hard rule {', '.join(fails)} in today's model run")
        meta = self.live.meta.get(f["token"], {})
        cid = meta.get("cid")
        held = [p for p in self.positions(wallet=w) if p["cid"] == cid and cid and p["token"] != f["token"]]
        if held:
            return self._skip("hedge: the other side of a market the copy holds is never bought")
        price = f.get("price")
        if price is None or price >= NEVER_AT:
            return self._skip("bought at 95¢ or more: never copied")
        cap = min(price + s["slippage"], CAP_MAX)
        if cap < price:
            return self._skip(f"their price {price * 100:.1f}¢ is above the 80¢ cap")
        n, budget = self.effective_ratio(sel[w], len(sel))
        if n > st["max_ratio"]:
            return self._skip(f"needs 1:{n:g} to fit ${budget:,.0f}, over the 1:{st['max_ratio']:g} limit", ratio=n)
        want = f["usdc"] / n
        if want < s["min_order"]:
            return self._skip(f"${want:,.2f} at 1:{n:g} is under the ${s['min_order']:g} minimum", ratio=n)
        # never all-in: every limit below caps one buy
        eq = self.equity()
        in_market = sum(p["cost"] for p in self.positions() if p["cid"] == cid and cid)
        rooms = {
            "the wallet's share of the bankroll": budget - self.exposure(w),
            f"max {st['max_trade'] * 100:g}% of equity per buy": st["max_trade"] * eq,
            f"max {st['max_market'] * 100:g}% of equity in one market": st["max_market"] * eq - in_market,
            f"{st['reserve'] * 100:g}% of equity kept in cash": a["cash"] - st["reserve"] * eq,
        }
        why, room = min(rooms.items(), key=lambda kv: kv[1])
        trimmed = None
        if want > room:
            if room < s["min_order"]:
                return self._skip(f"limit reached: {why}", ratio=n, want=want)
            trimmed, want = want, room
        b = self.live.books.get(f["token"])
        asks = sorted(b["asks"].items()) if b and b["asks"] else self._rest_asks(f["token"])
        shares, usd = walk(asks, usd=want, limit=cap)
        if shares <= 0:
            return self._skip(f"nothing offered at or under the {cap * 100:.1f}¢ cap", ratio=n, want=want, cap=cap, best_ask=asks[0][0] if asks else None)
        fee_rate = (f.get("fee") or 0) / f["usdc"] if f.get("role") == "taker" and f.get("usdc") else 0.0
        fee = usd * fee_rate
        a["cash"] -= usd + fee
        self._set("account", a)
        p = self.db.execute(f"SELECT * FROM {self.p}_positions WHERE wallet=? AND token=?", (w, f["token"])).fetchone()
        if p and p["status"] == "open":
            self.db.execute(f"UPDATE {self.p}_positions SET shares=shares+?, cost=cost+?, fees=fees+?, their_shares=their_shares+? WHERE wallet=? AND token=?",
                            (shares, usd, fee, f["shares"], w, f["token"]))
        else:
            self.db.execute(f"INSERT OR REPLACE INTO {self.p}_positions VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,'open',NULL,NULL,NULL)",
                            (w, f["token"], cid, f.get("title"), f.get("outcome"), shares, usd, fee, 0.0, f["shares"], time.time()))
        self.db.commit()
        avg = usd / shares
        return {"action": "buy", "ratio": n, "want": want, "trimmed_from": trimmed, "trimmed_by": why if trimmed else None, "cap": cap, "shares": shares,
                "usd": usd, "fee": fee, "avg_price": avg, "vs_theirs": avg - price, "unfilled": max(0.0, want - usd), "cash_after": a["cash"]}

    def _sell(self, f: dict) -> dict:
        s, w = self.live.settings, f["wallet"]
        p = self.db.execute(f"SELECT * FROM {self.p}_positions WHERE wallet=? AND token=? AND status='open'", (w, f["token"])).fetchone()
        if p is None:
            return self._skip("no copy position in this market")
        if self.killed():
            return self._skip("kill switch on: sell not followed")
        frac = min(1.0, f["shares"] / p["their_shares"]) if p["their_shares"] > 0 else 1.0
        floor = max(0.01, (f.get("price") or 0) - s["slippage"])
        b = self.live.books.get(f["token"])
        bids = sorted(b["bids"].items(), reverse=True) if b else []
        want_sh = p["shares"] * frac
        sold, usd = walk(bids, shares=want_sh, limit=floor, buy=False)
        fee_rate = (f.get("fee") or 0) / f["usdc"] if f.get("role") == "taker" and f.get("usdc") else 0.0
        fee = usd * fee_rate
        a = self.account()
        a["cash"] += usd - fee
        self._set("account", a)
        cost_out = p["cost"] * (sold / p["shares"]) if p["shares"] else 0.0
        left = p["shares"] - sold
        realized = usd - fee - cost_out
        self.db.execute(f"UPDATE {self.p}_positions SET shares=?, cost=cost-?, proceeds=proceeds+?, their_shares=MAX(0, their_shares-?) WHERE wallet=? AND token=?",
                        (left, cost_out, realized, f["shares"], w, f["token"]))
        if left <= 1e-6:
            pnl = p["proceeds"] + realized - p["fees"]
            self.db.execute(f"UPDATE {self.p}_positions SET status='closed', closed_at=?, pnl=? WHERE wallet=? AND token=?", (time.time(), pnl, w, f["token"]))
            self._result(w, pnl)
        self.db.commit()
        return {"action": "sell", "fraction": frac, "want_shares": want_sh, "shares": sold, "usd": usd, "fee": fee, "floor": floor,
                "avg_price": usd / sold if sold else None, "vs_theirs": (usd / sold - f["price"]) if sold and f.get("price") else None,
                "unsold_shares": want_sh - sold, "cash_after": a["cash"]}

    def _rest_asks(self, token: str) -> list[tuple[float, float]]:
        try:
            raw = self.live.client._fetch(f"https://clob.polymarket.com/book?token_id={token}", "gamma")
            return sorted((float(x["price"]), float(x["size"])) for x in raw.get("asks", []))
        except ApiError:
            return []

    def _result(self, wallet: str, pnl: float) -> None:
        streaks = self._meta("streaks", {}) or {}
        streaks[wallet] = streaks.get(wallet, 0) + 1 if pnl < 0 else 0
        self._set("streaks", streaks)
        lim = self.settings()["streak_pause"]
        if lim and streaks[wallet] >= lim:
            self.pause(wallet, f"{streaks[wallet]} losing copy positions in a row")

    # ---------------- background: resolution, marks, daily stop, equity curve
    def settle(self) -> None:
        for p in self.positions():
            q = urllib.parse.urlencode({"clob_token_ids": p["token"]})
            try:
                rows = self.live.client._fetch(f"{GAMMA}/markets?{q}&closed=true", "gamma") or self.live.client._fetch(f"{GAMMA}/markets?{q}", "gamma") or []
            except ApiError:
                rows = self._clob_rows(p)  # Gamma refuses this IP at times: the CLOB API has the same answer
            if not rows:
                continue
            m = rows[0]
            ids = json.loads(m.get("clobTokenIds") or "[]")
            prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
            if p["token"] not in ids or len(prices) != len(ids):
                continue
            px = prices[ids.index(p["token"])]
            with self.lock:
                if m.get("closed") and all(x in (0.0, 0.5, 1.0) for x in prices):
                    usd = p["shares"] * px
                    a = self.account()
                    a["cash"] += usd
                    self._set("account", a)
                    pnl = p["proceeds"] + usd - p["cost"] - p["fees"]
                    self.db.execute(f"UPDATE {self.p}_positions SET status='closed', closed_at=?, payout=?, pnl=?, shares=0, cost=0 WHERE wallet=? AND token=?",
                                    (time.time(), px, pnl, p["wallet"], p["token"]))
                    self.db.commit()
                    self.event("resolved", p["wallet"], f"{p['title']} · {p['outcome']}: {'won' if px >= 0.5 else 'lost'}, copy PnL {'+' if pnl >= 0 else '−'}${abs(pnl):,.2f}")
                    self._result(p["wallet"], pnl)
                else:
                    self.db.execute(f"UPDATE {self.p}_positions SET mark=? WHERE wallet=? AND token=?", (px, p["wallet"], p["token"]))
                    self.db.commit()

    def _clob_rows(self, p: dict) -> list[dict]:
        """The position's market from the CLOB API, in Gamma's shape (token ids, payout prices, closed)."""
        if not p.get("cid"):
            return []
        try:
            m = self.live.client.clob_market(p["cid"])
        except (ApiError, AttributeError):
            return []
        toks = m.get("tokens") or []
        if not toks:
            return []
        won = any(t.get("winner") for t in toks)
        prices = [1.0 if t.get("winner") else 0.0 for t in toks] if won else [float(t.get("price") or 0) for t in toks]
        return [{"clobTokenIds": json.dumps([str(t["token_id"]) for t in toks]), "outcomePrices": json.dumps([str(x) for x in prices]), "closed": bool(m.get("closed")) and won}]

    def tick(self) -> None:
        with self.lock:
            a = self._roll_day()
            eq = self.equity()
            st = self.settings()
            if not a.get("day_stopped") and a["bankroll"] > 0 and eq - a["day_start_equity"] <= -st["daily_stop"] * a["bankroll"]:
                a["day_stopped"] = True
                self._set("account", a)
                self.event("daily_stop", None, f"daily loss stop: equity ${eq:,.2f}, down ${a['day_start_equity'] - eq:,.2f} today; no new buys until 00:00 UTC")
            last = self.db.execute(f"SELECT MAX(ts) FROM {self.p}_equity").fetchone()[0] or 0
            if time.time() - last >= 300:
                self.db.execute(f"INSERT INTO {self.p}_equity VALUES (?,?,?,?)", (time.time(), eq, a["cash"], self.exposure()))
                self.db.commit()

    def start(self) -> None:
        def loop(fn, every):
            while not self.stop.is_set():
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    print(f"bot {self.name} {fn.__name__}: {type(e).__name__}: {e}", flush=True)
                self.stop.wait(every)

        threading.Thread(target=loop, args=(self.settle, 120), name=f"bot-{self.name}-settle", daemon=True).start()
        threading.Thread(target=loop, args=(self.tick, 30), name=f"bot-{self.name}-tick", daemon=True).start()

    # ---------------- what the UI reads
    def _decisions(self, wallet: str | None = None, limit: int = 200) -> list[dict]:
        q = f"SELECT * FROM {self.p}_decisions" + (" WHERE wallet=?" if wallet else "") + " ORDER BY ts DESC LIMIT ?"
        return [{"id": r["id"], "ts": r["ts"], "wallet": r["wallet"], **json.loads(r["decision"])} for r in self.db.execute(q, (wallet, limit) if wallet else (limit,))]

    def snapshot(self) -> dict:
        with self.lock:
            a = self.account()
            opens = self.positions()
            for p in opens:
                p["mark_now"] = self.mark(p)
                p["value"] = p["shares"] * p["mark_now"]
                p["unrealized"] = p["value"] - p["cost"] - p["fees"] + p["proceeds"]
            closed = self.positions("closed")
            lst = self.copy_list()
            k = len(lst)
            streaks = self._meta("streaks", {}) or {}
            paused = self.paused()
            stats: dict[str, dict] = {}
            counts: dict[str, int] = {}
            buys = []
            for r in self.db.execute(f"SELECT wallet, decision FROM {self.p}_decisions"):
                d = json.loads(r["decision"])
                x = stats.setdefault(r["wallet"], {"buys": 0, "sells": 0, "skips": 0, "spent": 0.0, "slip": [], "their_buys": 0, "their_usd": 0.0,
                                                   "copied_usd": 0.0, "under_min": 0, "under_min_usd": 0.0})
                th = d.get("their") or {}
                if th.get("side") == "BUY":
                    x["their_buys"] += 1
                    x["their_usd"] += th.get("usdc") or 0
                    if d["action"] == "buy":
                        x["copied_usd"] += th.get("usdc") or 0
                    elif "minimum" in (d.get("reason") or ""):
                        x["under_min"] += 1
                        x["under_min_usd"] += th.get("usdc") or 0
                if d["action"] == "buy":
                    x["buys"] += 1
                    x["spent"] += d["usd"]
                    x["slip"].append(d["vs_theirs"])
                    buys.append(d)
                elif d["action"] == "sell":
                    x["sells"] += 1
                else:
                    x["skips"] += 1
                key = d["action"] if d["action"] != "skip" else "skip: " + d["reason"].split(":")[0].split(" (")[0]
                counts[key] = counts.get(key, 0) + 1
            wallets = []
            seen = set(lst) | {p["wallet"] for p in opens} | set(paused) | {p["wallet"] for p in closed}
            for w in sorted(seen, key=lambda w: (w not in lst, lst.index(w) if w in lst else 0, w)):
                t = self.info(w)
                n, budget = self.effective_ratio(t, k) if w in lst else (None, None)
                o = [p for p in opens if p["wallet"] == w]
                c = [p for p in closed if p["wallet"] == w]
                realized = sum(p["pnl"] or 0 for p in c)
                unreal = sum(p["unrealized"] for p in o)
                x = stats.get(w, {"buys": 0, "sells": 0, "skips": 0, "spent": 0.0, "slip": [], "their_buys": 0, "their_usd": 0.0, "copied_usd": 0.0, "under_min": 0, "under_min_usd": 0.0})
                wallets.append({
                    "wallet": w, "listed": w in lst, "paused": paused.get(w), "ratio": n, "budget": budget, "exp_ret": t.get("exp_ret"), "p_safe": t.get("p_safe"), "p_profit": t.get("p_profit"), "usd14": t.get("usd14"),
                    "style": t.get("style"), "excluded": t.get("excluded") or [], "cash": (self.live.cash.get(w) or {}).get("usd"),
                    "exposure": sum(p["cost"] for p in o), "realized": realized, "unrealized": unreal, "pnl": realized + unreal,
                    "open_n": len(o), "closed_n": len(c), "won": sum(1 for p in c if (p["pnl"] or 0) > 0), "streak": streaks.get(w, 0),
                    "buys": x["buys"], "sells": x["sells"], "skips": x["skips"], "spent": x["spent"],
                    "their_buys": x["their_buys"], "under_min": x["under_min"],
                    "copied_share": x["copied_usd"] / x["their_usd"] if x["their_usd"] else None,
                    "under_min_share": x["under_min_usd"] / x["their_usd"] if x["their_usd"] else None,
                    "avg_slip": sum(x["slip"]) / len(x["slip"]) if x["slip"] else None,
                    "open": o, "closed": c[:20], "decisions": self._decisions(w, 25),
                })
            eq = a["cash"] + sum(p["value"] for p in opens)
            sugg = [{**r, "listed": r["wallet"] in lst, "cash": (self.live.cash.get(r["wallet"]) or {}).get("usd")} for r in self.live.suggestions.get(self.name, [])]
            label, desc = KINDS[self.name]
            return {
                "name": self.name, "label": label, "description": desc, "mode": "paper", "settings": self.settings(), "killed": self.killed(), "account": a,
                "equity": eq, "exposure": sum(p["cost"] for p in opens), "realized": sum(p["pnl"] or 0 for p in closed),
                "unrealized": sum(p["unrealized"] for p in opens), "pnl": eq - a["bankroll"], "list": lst, "suggestions": sugg,
                "wallets": wallets, "decisions": self._decisions(limit=100), "counts": counts,
                "slippage": {"n": len(buys), "avg_vs_theirs": sum(b["vs_theirs"] for b in buys) / len(buys) if buys else None,
                             "fill_rate": sum(b["usd"] for b in buys) / sum(b["want"] for b in buys) if buys else None},
                "events": [dict(r) for r in self.db.execute(f"SELECT * FROM {self.p}_events ORDER BY ts DESC LIMIT 100")],
                "equity_curve": [dict(r) for r in self.db.execute(f"SELECT * FROM {self.p}_equity ORDER BY ts")] + [{"ts": time.time(), "equity": eq, "cash": a["cash"], "exposure": sum(p["cost"] for p in opens)}],
            }
