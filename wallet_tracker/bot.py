"""COPY-M0112 stage 3: the copy bot in paper mode (design: docs/COPY-M0112.md, section 4). No real orders.

Every target fill the live view detects goes through `PaperBot.on_fill`, which decides as the real bot will and
fills against the live order book at that moment:

BUY  1. kill switch off, daily loss stop not hit, wallet selected now (a "Copy" wallet under the chosen mode) and not paused
     2. not a hedge of a position the copy already holds (else skip and pause the wallet)
     3. their price under 95c; price cap = their price + slippage, at most 80c
     4. size = their spend / the wallet's effective ratio. The bankroll is split equally between the selected wallets, so
        the ratio is at least (wallet's peak open money / its share); under the minimum order: skip
     5. trimmed to fit: the wallet's share, total open exposure <= bankroll, and cash
     6. filled against the asks up to the cap (fill-and-kill: the rest is dropped, never chased); taker fee at the rate
        the target paid when it was the taker
SELL the same fraction of the copy as the target sold of the shares the copy mirrored, against the bids down to their
     price - slippage. A sell under 97c before resolution pauses the wallet (exclusion X2 behaviour).
Resolution: positions settle at the market's payout; 4 losing copy positions in a row pause the wallet.

State lives in data/m0112.db (bot_* tables and meta), so the kill switch also works from the command line.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path

from .api import GAMMA, ApiError
from .live import CAP_MAX, NEVER_AT

DEFAULTS = {"select": "threshold", "daily_stop": 0.05, "streak_pause": 4, "early_sell_price": 0.97}
SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_positions (
    wallet TEXT NOT NULL, token TEXT NOT NULL, cid TEXT, title TEXT, outcome TEXT,
    shares REAL NOT NULL,
    cost REAL NOT NULL,                    -- cost basis of the shares still held
    fees REAL NOT NULL,                    -- taker fees paid on the buys
    proceeds REAL NOT NULL,                -- realized PnL of the sells so far (net of their cost basis and fees)
    their_shares REAL NOT NULL,            -- the target's shares this copy mirrors (for proportional sells)
    opened_at REAL NOT NULL, closed_at REAL, status TEXT NOT NULL, pnl REAL, payout REAL, mark REAL,
    PRIMARY KEY (wallet, token)
);
CREATE TABLE IF NOT EXISTS bot_decisions (id TEXT PRIMARY KEY, ts REAL NOT NULL, wallet TEXT NOT NULL, decision TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS bot_decisions_ts ON bot_decisions(ts);
CREATE TABLE IF NOT EXISTS bot_events (ts REAL NOT NULL, kind TEXT NOT NULL, wallet TEXT, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bot_equity (ts REAL PRIMARY KEY, equity REAL NOT NULL, cash REAL NOT NULL, exposure REAL NOT NULL);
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
    """The kill switch from another process (the CLI): the bot reads it before every order."""
    db = sqlite3.connect(Path(data_dir) / "m0112.db", timeout=30)
    db.executescript(SCHEMA)
    db.execute("INSERT INTO meta VALUES ('bot_kill', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(bool(on)),))
    db.execute("INSERT INTO bot_events VALUES (?,?,?,?)", (time.time(), "kill", None, f"kill switch {'ON: no new orders' if on else 'off'} ({by})"))
    db.commit()
    db.close()


class PaperBot:
    def __init__(self, live, data_dir: Path):
        self.live = live
        self.lock = threading.RLock()
        self.db = sqlite3.connect(Path(data_dir) / "m0112.db", check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.stop = threading.Event()
        if self._meta("bot_account") is None:
            self.reset()

    # ---------------- state
    def _meta(self, key: str, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def _set(self, key: str, value) -> None:
        self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
        self.db.commit()

    def settings(self) -> dict:
        return {**DEFAULTS, **(self._meta("bot_settings") or {})}

    def set_settings(self, s: dict) -> dict:
        with self.lock:
            cur = self.settings()
            if s.get("select") in ("threshold", "rank"):
                cur["select"] = s["select"]
            for k, lo, hi in (("daily_stop", 0.005, 1.0), ("streak_pause", 2, 20)):
                if k in s:
                    v = float(s[k])
                    if not lo <= v <= hi:
                        raise ValueError(f"{k} must be from {lo} to {hi}")
                    cur[k] = int(v) if k == "streak_pause" else v
            self._set("bot_settings", cur)
            self.event("settings", None, f"settings: copy {'threshold' if cur['select'] == 'threshold' else 'rank'} wallets, daily stop {cur['daily_stop'] * 100:g}%, pause after {cur['streak_pause']} losses")
            return cur

    def account(self) -> dict:
        return self._meta("bot_account")

    def kill(self, on: bool, by: str = "page") -> None:
        with self.lock:
            self._set("bot_kill", bool(on))
            self.event("kill", None, f"kill switch {'ON: no new orders' if on else 'off'} ({by})")

    def killed(self) -> bool:
        return bool(self._meta("bot_kill", False))

    def paused(self) -> dict:
        return self._meta("bot_paused", {}) or {}

    def pause(self, wallet: str, reason: str) -> None:
        with self.lock:
            p = self.paused()
            if wallet not in p:
                p[wallet] = {"reason": reason, "at": time.time()}
                self._set("bot_paused", p)
                self.event("pause", wallet, f"paused: {reason}")

    def resume(self, wallet: str) -> None:
        with self.lock:
            p = self.paused()
            if p.pop(wallet, None) is not None:
                self._set("bot_paused", p)
                self._set("bot_streaks", {**(self._meta("bot_streaks", {}) or {}), wallet: 0})
                self.event("resume", wallet, "resumed by you")

    def reset(self) -> None:
        """Start a fresh paper account with the bankroll from the copy settings."""
        with self.lock:
            bank = float(self.live.settings.get("bankroll", 1000.0))
            for t in ("bot_positions", "bot_decisions", "bot_events", "bot_equity"):
                self.db.execute(f"DELETE FROM {t}")
            day = time.strftime("%Y-%m-%d", time.gmtime())
            self._set("bot_account", {"bankroll": bank, "cash": bank, "started_at": time.time(), "day": day, "day_start_equity": bank, "day_stopped": False})
            self._set("bot_paused", {})
            self._set("bot_streaks", {})
            self.event("reset", None, f"paper account started with ${bank:,.0f}")

    def event(self, kind: str, wallet: str | None, text: str) -> None:
        self.db.execute("INSERT INTO bot_events VALUES (?,?,?,?)", (time.time(), kind, wallet, text))
        self.db.commit()

    # ---------------- money
    def positions(self, status: str = "open") -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM bot_positions WHERE status=? ORDER BY opened_at DESC", (status,))]

    def mark(self, p: dict) -> float:
        b = self.live.books.get(p["token"])
        if b and b["bids"]:
            return max(b["bids"])
        return p["mark"] if p.get("mark") is not None else (p["cost"] / p["shares"] if p["shares"] else 0.0)

    def exposure(self, wallet: str | None = None) -> float:
        return sum(p["cost"] for p in self.positions() if wallet is None or p["wallet"] == wallet)

    def equity(self) -> float:
        return self.account()["cash"] + sum(p["shares"] * self.mark(p) for p in self.positions())

    def selected(self) -> dict[str, dict]:
        """Wallets the bot copies now: "Copy" under the chosen mode (pinned-only wallets are watched, not copied)."""
        mode = self.settings()["select"]
        top = f"top {self.live.top:g}%"
        return {w: t for w, t in self.live.targets.items() if ("threshold" in t["why"] if mode == "threshold" else top in t["why"])}

    def effective_ratio(self, t: dict, k: int) -> tuple[float, float]:
        """(ratio, budget): the bankroll split equally between the k selected wallets."""
        bank = self.account()["bankroll"]
        budget = bank / max(1, k)
        exposure = t.get("exposure") or 0.0
        return max(t.get("n") or 1.0, math.ceil(exposure / budget) if exposure else 1.0), budget

    def _roll_day(self) -> dict:
        a = self.account()
        day = time.strftime("%Y-%m-%d", time.gmtime())
        if a["day"] != day:
            a.update(day=day, day_start_equity=self.equity(), day_stopped=False)
            self._set("bot_account", a)
        return a

    # ---------------- decisions
    def on_fill(self, f: dict) -> None:
        with self.lock:
            if self.db.execute("SELECT 1 FROM bot_decisions WHERE id=?", (f["id"],)).fetchone():
                return
            try:
                d = self._buy(f) if f["side"] == "BUY" else self._sell(f)
            except Exception as e:  # noqa: BLE001 - a bad fill must not stop the bot
                d = {"action": "error", "reason": f"{type(e).__name__}: {e}"}
            d.update({"their": {k: f.get(k) for k in ("side", "price", "usdc", "shares", "fee", "role", "block_ts", "chain_at", "api_at")},
                      "token": f["token"], "title": f.get("title"), "outcome": f.get("outcome"), "decided_at": time.time()})
            self.db.execute("INSERT OR REPLACE INTO bot_decisions VALUES (?,?,?,?)", (f["id"], f.get("block_ts") or time.time(), f["wallet"], json.dumps(d)))
            self.db.commit()

    def _skip(self, reason: str, **kw) -> dict:
        return {"action": "skip", "reason": reason, **kw}

    def _buy(self, f: dict) -> dict:
        s, w = self.live.settings, f["wallet"]
        a = self._roll_day()
        if self.killed():
            return self._skip("kill switch on")
        if a.get("day_stopped"):
            return self._skip("daily loss stop: no new buys until 00:00 UTC")
        sel = self.selected()
        if w not in sel:
            return self._skip("not a Copy wallet now" + (" (watched only)" if w in self.live.targets else ""))
        if w in self.paused():
            return self._skip(f"wallet paused: {self.paused()[w]['reason']}")
        meta = self.live.meta.get(f["token"], {})
        cid = meta.get("cid")
        held = [p for p in self.positions() if p["wallet"] == w and p["cid"] == cid and cid and p["token"] != f["token"]]
        if held:
            self.pause(w, f"hedged: bought the other side of {meta.get('title') or 'a market'} the copy holds")
            return self._skip("hedge of a held position: not copied, wallet paused")
        price = f.get("price")
        if price is None or price >= NEVER_AT:
            return self._skip("bought at 95¢ or more: never copied")
        cap = min(price + s["slippage"], CAP_MAX)
        if cap < price:
            return self._skip(f"their price {price * 100:.1f}¢ is above the 80¢ cap")
        n, budget = self.effective_ratio(sel[w], len(sel))
        want = f["usdc"] / n
        if want < s["min_order"]:
            return self._skip(f"${want:,.2f} at 1:{n:g} is under the ${s['min_order']:g} minimum", ratio=n)
        room = min(budget - self.exposure(w), a["bankroll"] - self.exposure(), a["cash"])
        trimmed = None
        if want > room:
            if room < s["min_order"]:
                why = "cash" if a["cash"] <= min(budget - self.exposure(w), a["bankroll"] - self.exposure()) else "the wallet's share of the bankroll" if budget - self.exposure(w) <= a["bankroll"] - self.exposure() else "total exposure"
                return self._skip(f"limit reached: {why}", ratio=n, want=want)
            trimmed, want = want, room
        b = self.live.books.get(f["token"])
        asks = sorted(b["asks"].items()) if b else self._rest_asks(f["token"])
        shares, usd = walk(asks, usd=want, limit=cap)
        if shares <= 0:
            return self._skip(f"nothing offered at or under the {cap * 100:.1f}¢ cap", ratio=n, want=want, cap=cap, best_ask=asks[0][0] if asks else None)
        fee_rate = (f.get("fee") or 0) / f["usdc"] if f.get("role") == "taker" and f.get("usdc") else 0.0
        fee = usd * fee_rate
        a["cash"] -= usd + fee
        self._set("bot_account", a)
        p = self.db.execute("SELECT * FROM bot_positions WHERE wallet=? AND token=?", (w, f["token"])).fetchone()
        if p and p["status"] == "open":
            self.db.execute("UPDATE bot_positions SET shares=shares+?, cost=cost+?, fees=fees+?, their_shares=their_shares+? WHERE wallet=? AND token=?",
                            (shares, usd, fee, f["shares"], w, f["token"]))
        else:
            self.db.execute("INSERT OR REPLACE INTO bot_positions VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,'open',NULL,NULL,NULL)",
                            (w, f["token"], cid, f.get("title"), f.get("outcome"), shares, usd, fee, 0.0, f["shares"], time.time()))
        self.db.commit()
        avg = usd / shares
        return {"action": "buy", "ratio": n, "want": want, "trimmed_from": trimmed, "cap": cap, "shares": shares, "usd": usd, "fee": fee, "avg_price": avg,
                "vs_theirs": avg - price, "unfilled": max(0.0, want - usd), "cash_after": a["cash"]}

    def _sell(self, f: dict) -> dict:
        s, st, w = self.live.settings, self.settings(), f["wallet"]
        p = self.db.execute("SELECT * FROM bot_positions WHERE wallet=? AND token=? AND status='open'", (w, f["token"])).fetchone()
        early = (f.get("price") or 0) < st["early_sell_price"]
        if p is None:
            if early and w in self.selected():
                self.pause(w, f"sold before resolution at {f['price'] * 100:.0f}¢ (X2)")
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
        self._set("bot_account", a)
        cost_out = p["cost"] * (sold / p["shares"]) if p["shares"] else 0.0
        left = p["shares"] - sold
        realized = usd - fee - cost_out
        self.db.execute("UPDATE bot_positions SET shares=?, cost=cost-?, proceeds=proceeds+?, their_shares=MAX(0, their_shares-?) WHERE wallet=? AND token=?",
                        (left, cost_out, realized, f["shares"], w, f["token"]))
        if left <= 1e-6:
            pnl = p["proceeds"] + realized - p["fees"]
            self.db.execute("UPDATE bot_positions SET status='closed', closed_at=?, pnl=? WHERE wallet=? AND token=?", (time.time(), pnl, w, f["token"]))
            self._result(w, pnl)
        self.db.commit()
        if early:
            self.pause(w, f"sold before resolution at {f['price'] * 100:.0f}¢ (X2)")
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
        streaks = self._meta("bot_streaks", {}) or {}
        streaks[wallet] = streaks.get(wallet, 0) + 1 if pnl < 0 else 0
        self._set("bot_streaks", streaks)
        if streaks[wallet] >= self.settings()["streak_pause"]:
            self.pause(wallet, f"{streaks[wallet]} losing copy positions in a row")

    # ---------------- background: resolution, marks, daily stop, equity curve
    def settle(self) -> None:
        for p in self.positions():
            q = urllib.parse.urlencode({"clob_token_ids": p["token"]})
            try:
                rows = self.live.client._fetch(f"{GAMMA}/markets?{q}&closed=true", "gamma") or self.live.client._fetch(f"{GAMMA}/markets?{q}", "gamma") or []
            except ApiError:
                continue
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
                    self._set("bot_account", a)
                    pnl = p["proceeds"] + usd - p["cost"] - p["fees"]
                    self.db.execute("UPDATE bot_positions SET status='closed', closed_at=?, payout=?, pnl=?, shares=0, cost=0 WHERE wallet=? AND token=?",
                                    (time.time(), px, pnl, p["wallet"], p["token"]))
                    self.db.commit()
                    self.event("resolved", p["wallet"], f"{p['title']} · {p['outcome']}: {'won' if px >= 0.5 else 'lost'}, copy PnL {'+' if pnl >= 0 else '−'}${abs(pnl):,.2f}")
                    self._result(p["wallet"], pnl)
                else:
                    self.db.execute("UPDATE bot_positions SET mark=? WHERE wallet=? AND token=?", (px, p["wallet"], p["token"]))
                    self.db.commit()

    def tick(self) -> None:
        with self.lock:
            a = self._roll_day()
            eq = self.equity()
            st = self.settings()
            if not a.get("day_stopped") and eq - a["day_start_equity"] <= -st["daily_stop"] * a["bankroll"]:
                a["day_stopped"] = True
                self._set("bot_account", a)
                self.event("daily_stop", None, f"daily loss stop: equity ${eq:,.2f}, down ${a['day_start_equity'] - eq:,.2f} today; no new buys until 00:00 UTC")
            last = self.db.execute("SELECT MAX(ts) FROM bot_equity").fetchone()[0] or 0
            if time.time() - last >= 300:
                self.db.execute("INSERT INTO bot_equity VALUES (?,?,?,?)", (time.time(), eq, a["cash"], self.exposure()))
                self.db.commit()

    def start(self) -> None:
        def loop(fn, every):
            while not self.stop.is_set():
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    print(f"bot {fn.__name__}: {type(e).__name__}: {e}", flush=True)
                self.stop.wait(every)

        threading.Thread(target=loop, args=(self.settle, 120), name="bot-settle", daemon=True).start()
        threading.Thread(target=loop, args=(self.tick, 30), name="bot-tick", daemon=True).start()

    # ---------------- what the UI reads
    def snapshot(self) -> dict:
        with self.lock:
            a = self.account()
            opens = self.positions()
            for p in opens:
                p["mark_now"] = self.mark(p)
                p["value"] = p["shares"] * p["mark_now"]
                p["unrealized"] = p["value"] - p["cost"] - p["fees"] + p["proceeds"]
            closed = self.positions("closed")
            sel = self.selected()
            k = len(sel)
            streaks = self._meta("bot_streaks", {}) or {}
            wallets = []
            for w in sorted(set(sel) | {p["wallet"] for p in opens} | set(self.paused())):
                t = self.live.targets.get(w) or {}
                n, budget = self.effective_ratio(t, k) if t else (None, None)
                wallets.append({"wallet": w, "selected": w in sel, "paused": self.paused().get(w), "ratio": n if w in sel else None, "budget": budget if w in sel else None,
                                "safety": t.get("safety"), "exposure": sum(p["cost"] for p in opens if p["wallet"] == w),
                                "realized": sum(p["pnl"] or 0 for p in closed if p["wallet"] == w), "open": sum(1 for p in opens if p["wallet"] == w),
                                "unrealized": sum(p["unrealized"] for p in opens if p["wallet"] == w), "streak": streaks.get(w, 0)})
            decisions = [{"id": r["id"], "ts": r["ts"], "wallet": r["wallet"], **json.loads(r["decision"])}
                         for r in self.db.execute("SELECT * FROM bot_decisions ORDER BY ts DESC LIMIT 200")]
            counts: dict[str, int] = {}
            for (d,) in self.db.execute("SELECT decision FROM bot_decisions"):
                d = json.loads(d)
                key = d["action"] if d["action"] != "skip" else "skip: " + d["reason"].split(":")[0].split(" (")[0]
                counts[key] = counts.get(key, 0) + 1
            buys = [json.loads(r[0]) for r in self.db.execute("SELECT decision FROM bot_decisions WHERE decision LIKE '%\"action\": \"buy\"%'")]
            eq = a["cash"] + sum(p["value"] for p in opens)
            return {
                "mode": "paper", "settings": self.settings(), "killed": self.killed(), "account": a, "equity": eq, "exposure": sum(p["cost"] for p in opens),
                "realized": sum(p["pnl"] or 0 for p in closed), "unrealized": sum(p["unrealized"] for p in opens), "pnl": eq - a["bankroll"],
                "wallets": wallets, "open": opens, "closed": closed[:100], "decisions": decisions, "counts": counts,
                "slippage": {"n": len(buys), "avg_vs_theirs": sum(b["vs_theirs"] for b in buys) / len(buys) if buys else None,
                             "fill_rate": sum(b["usd"] for b in buys) / sum(b["want"] for b in buys) if buys else None},
                "events": [dict(r) for r in self.db.execute("SELECT * FROM bot_events ORDER BY ts DESC LIMIT 100")],
                "equity_curve": [dict(r) for r in self.db.execute("SELECT * FROM bot_equity ORDER BY ts")] + [{"ts": time.time(), "equity": eq, "cash": a["cash"], "exposure": sum(p["cost"] for p in opens)}],
            }
