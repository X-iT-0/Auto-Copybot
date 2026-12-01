"""COPY-M0112 v2, stage 2: how each wallet trades (its strategy profile), measured in its current phase.

Every candidate gets measures for each strategy pattern, and one main type picked from them:

- 95c+ buyer: most of its buy money at 95c or more (rules D, B: not copyable after slippage);
- hedge / spread: buys both outcomes of a market. Each pair is judged as one unit: the locked profit per pair share is
  $1 - (leg 1 price + leg 2 price). Note: stage 1 books a merged pair as two winning legs, which is why some hedgers
  show win rates near 100%. Here the pair counts once, as won when it locked a profit after 1c slippage per leg;
- martingale: bet size rises after a loss (size after a loss / size after a win, doubling runs);
- anti-martingale chain ("let it ride"): the next bet costs about the previous win's payout and opens soon after it;
- all-in: one bet near all the money the wallet has shown it has (proxy until deposits are loaded: its largest open
  money in the 30 days before);
- early exit: sells most positions before they resolve;
- directional: none of the above;
- specialist (a flag next to the type): one category holds most of the buy money; edge and PnL per category and month.

Win rate is judged against price: edge = win rate - average price paid - 1c slippage.
"""
from __future__ import annotations

import heapq
import json
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .timeline import DAY, EPS, positions

SLIP = 0.01
CATEGORIES = [  # first match wins; tested on event slug + market slug + title, lower case
    ("weather", r"temperature|weather|rain|snow|hurricane|tornado|°f|°c"),
    ("crypto", r"bitcoin|\bbtc\b|ethereum|\beth\b|solana|\bsol\b|\bxrp\b|crypto|doge|up-or-down|updown"),
    ("esports", r"esports|counter-strike|\bcs2\b|\bcsgo\b|league-of-legends|\blol\b|dota|valorant"),
    ("sports", r"\bnba\b|\bnfl\b|\bmlb\b|\bnhl\b|\bncaa|\bcbb\b|\bcfb\b|soccer|premier-league|\bepl\b|la-liga|serie-a|bundesliga|"
               r"ligue-1|champions-league|\bucl\b|\bufc\b|tennis|\batp\b|\bwta\b|golf|\bpga\b|f1|formula|boxing|cricket|\bvs\.? |-vs-|"
               r"\bfc\b|world-cup|super-bowl|stanley-cup|world-series"),
    ("politics", r"election|president|senate|governor|congress|parliament|prime-minister|trump|biden|harris|vote|nominee|"
                 r"mayor|democrat|republican|primary"),
    ("economics", r"\bfed\b|interest-rate|\bcpi\b|inflation|gdp|unemployment|jobs-report|recession|fomc|treasury"),
    ("culture", r"oscar|grammy|emmy|movie|box-office|album|spotify|youtube|tweet|elon|mrbeast|taylor-swift"),
]
_CAT = [(n, re.compile(p)) for n, p in CATEGORIES]


def category(text: str) -> str:
    t = (text or "").lower()
    for n, rx in _CAT:
        if rx.search(t):
            return n
    return "other"


def _med(xs):
    return statistics.median(xs) if xs else None


def _r(x, n=4):
    return None if x is None else round(x, n)


def profile(rows: list[dict], markets: dict, meta: dict, since: int, now: int | None = None) -> dict:
    """Strategy profile of one wallet from its activity rows (oldest first), counting positions opened at or after `since`.
    `meta` maps condition_id -> (title, slug, event_slug)."""
    now = now or int(time.time())
    allpos, _ = positions(rows, markets)
    pos = [p for p in allpos if p["open_ts"] >= since]
    rows_in = [r for r in rows if r["ts"] >= since]
    buys = [r for r in rows_in if r["type"] == "TRADE" and r["side"] == "BUY" and r["condition_id"]]
    sells = [r for r in rows_in if r["type"] == "TRADE" and r["side"] == "SELL" and r["condition_id"]]
    merged = {r["condition_id"] for r in rows if r["type"] == "MERGE"}
    buy_usd = sum(p["cost"] for p in pos) or EPS  # includes splits, so shares of it stay within 0..1
    out: dict = {"since": since, "positions": len(pos), "buys": len(buys), "buy_usd": round(buy_usd, 2)}

    # ---- price
    hi = sum(r["usdc"] for r in buys if r["price"] >= 0.95)
    out["price"] = {"share_95c_plus": _r(hi / buy_usd), "avg_buy_price_usd": _r(sum(r["usdc"] for r in buys) / (sum(r["size"] for r in buys) or EPS)),
                    "median_buy_price": _r(_med([r["price"] for r in buys]))}

    # ---- hedge pairs (both outcomes of one market bought in the phase)
    by_cid: dict = defaultdict(dict)
    for p in pos:
        by_cid[p["cid"]][p["outcome"]] = p
    first_buy: dict = {}
    first_sell: dict = {}
    for r in buys:
        first_buy.setdefault((r["condition_id"], r["outcome_index"]), r["ts"])
    for r in sells:
        first_sell.setdefault((r["condition_id"], r["outcome_index"]), r["ts"])
    pairs, flips = [], 0
    for cid, legs in by_cid.items():
        if 0 in legs and 1 in legs:
            a, b = legs[0], legs[1]
            if a["shares"] <= EPS or b["shares"] <= EPS:
                continue
            m = min(a["shares"], b["shares"])
            pa, pb = a["cost"] / a["shares"], b["cost"] / b["shares"]
            ta, tb = first_buy.get((cid, 0)), first_buy.get((cid, 1))
            # a hedge holds both legs at once in similar size; selling one side before buying the other is a switch
            first_leg, second_leg = (0, 1) if (ta or 0) <= (tb or 0) else (1, 0)
            sold_first = first_sell.get((cid, first_leg))
            later = first_buy.get((cid, second_leg))
            if m / max(a["shares"], b["shares"]) < 0.5 or (sold_first is not None and later is not None and sold_first < later):
                flips += 1
                continue
            pairs.append({"cid": cid, "sum_price": pa + pb, "locked": 1 - pa - pb, "locked_usd": m * (1 - pa - pb),
                          "matched_share": m / max(a["shares"], b["shares"]), "usd": a["cost"] + b["cost"],
                          "gap_s": abs(ta - tb) if ta is not None and tb is not None else None, "merged": cid in merged})
    pair_usd = sum(x["usd"] for x in pairs)
    gaps = [x["gap_s"] for x in pairs if x["gap_s"] is not None]
    out["hedge"] = {
        "pairs": len(pairs), "side_switches": flips, "share_of_buy_usd": _r(pair_usd / buy_usd),
        "median_sum_price": _r(_med([x["sum_price"] for x in pairs])),
        "locked_profit_usd": round(sum(x["locked_usd"] for x in pairs), 2),
        "pairs_locked_after_slippage": _r(sum(x["locked"] > 2 * SLIP for x in pairs) / len(pairs)) if pairs else None,
        "median_matched_share": _r(_med([x["matched_share"] for x in pairs])),
        "median_gap_s": _med(gaps), "gap_under_10min": _r(sum(g <= 600 for g in gaps) / len(gaps)) if gaps else None,
        "merged_share": _r(sum(x["merged"] for x in pairs) / len(pairs)) if pairs else None,
    }

    # ---- settled single legs (positions not in a hedge pair) and pair units: the honest win rate
    paired = {x["cid"] for x in pairs}
    singles = [p for p in pos if p["cid"] not in paired and p["pnl"] is not None]
    units_won = sum(p["pnl"] > 0 for p in singles) + sum(x["locked"] > 2 * SLIP for x in pairs)
    units = len(singles) + len(pairs)
    single_price = _med([p["price"] for p in singles if p["price"]])
    wr_single = sum(p["pnl"] > 0 for p in singles) / len(singles) if singles else None
    out["outcome"] = {
        "units": units, "win_rate_units": _r(units_won / units) if units else None,
        "single_positions_settled": len(singles), "win_rate_singles": _r(wr_single),
        "win_rate_singles_usd": _r(sum(p["cost"] for p in singles if p["pnl"] > 0) / (sum(p["cost"] for p in singles) or EPS)) if singles else None,
        "avg_price_singles": _r(statistics.fmean([p["price"] for p in singles if p["price"]])) if singles else None,
        "edge_singles": _r(wr_single - statistics.fmean([p["price"] for p in singles if p["price"]]) - SLIP) if singles else None,
        "pnl_singles": round(sum(p["pnl"] for p in singles), 2), "pnl_pairs": round(sum(p["pnl"] for p in pos if p["cid"] in paired and p["pnl"] is not None), 2),
    }

    # ---- early exit: share of positions whose shares were mostly sold before resolution
    sold: dict = defaultdict(float)
    for r in sells:
        sold[(r["condition_id"], r["outcome_index"])] += r["size"]
    exits = [p for p in pos if p["shares"] > EPS and sold.get((p["cid"], p["outcome"]), 0) >= 0.5 * p["shares"]]
    holds = [(p["close_ts"] - p["open_ts"]) for p in pos if p["close_ts"] and p["close_ts"] >= p["open_ts"]]
    out["exit"] = {"sold_before_resolution": _r(len(exits) / len(pos)) if pos else None,
                   "median_hold_h": _r(_med(holds) / 3600, 2) if holds else None,
                   "held_under_15min": _r(sum(h <= 900 for h in holds) / len(holds)) if holds else None}

    # ---- sizing after wins and losses (single legs in open order; the last result known when each one opened)
    seq = sorted(singles, key=lambda p: p["open_ts"])
    closed = sorted([p for p in singles if p["close_ts"]], key=lambda p: p["close_ts"])
    after_win, after_loss = [], []
    chain_hits, chain_len, best_chain, run_len, best_run, runs3 = 0, 0, 0, 0, 0, 0
    ci = 0
    last = None
    prev_cost = None
    for p in seq:
        while ci < len(closed) and closed[ci]["close_ts"] <= p["open_ts"]:
            last = closed[ci]
            ci += 1
        if last is not None:
            ratio = p["cost"] / (last["cost"] or EPS)
            (after_win if last["pnl"] > 0 else after_loss).append(ratio)
            # anti-martingale chain: stakes about the last win's payout, within a day of it
            if last["pnl"] > 0 and last["value"] and abs(p["cost"] - last["value"]) <= 0.1 * last["value"] and p["open_ts"] - last["close_ts"] <= DAY:
                chain_hits += 1
                chain_len += 1
                best_chain = max(best_chain, chain_len)
            else:
                chain_len = 0
            # martingale run: each bet at least 1.8x the previous one, right after a loss
            if last["pnl"] <= 0 and prev_cost and p["cost"] >= 1.8 * prev_cost:
                run_len += 1
                best_run = max(best_run, run_len)
                runs3 += run_len == 3
            else:
                run_len = 0
        prev_cost = p["cost"]
    mw, ml = _med(after_win), _med(after_loss)
    up_l = sum(x >= 1.8 for x in after_loss) / len(after_loss) if after_loss else None
    up_w = sum(x >= 1.8 for x in after_win) / len(after_win) if after_win else None
    out["sizing"] = {"median_bet": _r(_med([p["cost"] for p in pos]), 2), "p95_bet": _r(sorted(p["cost"] for p in pos)[int(0.95 * (len(pos) - 1))], 2) if pos else None,
                     "max_bet": _r(max((p["cost"] for p in pos), default=None), 2),
                     "size_after_loss_vs_win": _r(ml / mw) if mw and ml else None, "longest_doubling_run": best_run,
                     "raised_after_loss": _r(up_l), "raised_after_win": _r(up_w), "doubling_runs_3plus": runs3,
                     "chain_share": _r(chain_hits / len(seq)) if seq else None, "longest_chain": best_chain}

    # ---- all-in proxy: a bet of at least 70% of the most money the wallet had open in the 30 days before
    ev = sorted([(p["open_ts"], p["cost"], p["close_ts"] or now + 1) for p in pos])
    open_now: list = []
    peak_hist: list = []  # (ts, open money)
    allin, allin_lost = 0, 0
    tot = 0.0
    for ts, cost, cts in ev:
        while open_now and open_now[0][0] <= ts:
            tot -= heapq.heappop(open_now)[1]
        recent = [v for t, v in peak_hist if t >= ts - 30 * DAY]
        peak = max(recent) if recent else 0.0
        if len(peak_hist) >= 5 and peak > 0 and cost >= 0.7 * peak:
            allin += 1
        tot += cost
        heapq.heappush(open_now, (cts, cost))
        peak_hist.append((ts, tot))
        if len(peak_hist) > 5000:
            peak_hist = [x for x in peak_hist if x[0] >= ts - 30 * DAY]
    big = [p for p in singles if p["cost"] >= 0.7 * max((q["cost"] for q in singles), default=0)]
    out["all_in"] = {"bets_near_peak_money": allin, "share": _r(allin / len(pos)) if pos else None,
                     "largest_bets_lost": _r(sum(p["pnl"] <= 0 for p in big) / len(big)) if big else None}

    # ---- categories
    cat_usd: Counter = Counter()
    cat_pos: dict = defaultdict(list)
    for r in buys:
        t, s, e = meta.get(r["condition_id"], ("", "", ""))
        cat_usd[category(f"{e} {s} {t}")] += r["usdc"]
    for p in singles:
        t, s, e = meta.get(p["cid"], ("", "", ""))
        cat_pos[category(f"{e} {s} {t}")].append(p)
    cats = {}
    for c, usd in cat_usd.most_common():
        ps = cat_pos.get(c, [])
        months: dict = defaultdict(float)
        for p in ps:
            months[datetime.fromtimestamp(p["close_ts"] or p["open_ts"], timezone.utc).strftime("%Y-%m")] += p["pnl"]
        wr = sum(p["pnl"] > 0 for p in ps) / len(ps) if ps else None
        cats[c] = {"buy_share": _r(usd / buy_usd), "positions": len(ps), "pnl": round(sum(p["pnl"] for p in ps), 2),
                   "edge": _r(wr - statistics.fmean([p["price"] for p in ps if p["price"]]) - SLIP) if ps and any(p["price"] for p in ps) else None,
                   "months": len(months), "months_profitable": sum(v > 0 for v in months.values())}
    top = next(iter(cats.items()), (None, {}))
    out["categories"] = cats
    out["specialist"] = top[0] if top[0] and top[0] != "other" and top[1].get("buy_share", 0) >= 0.7 else None

    out["type"], out["flags"] = classify(out)
    return out


def classify(p: dict) -> tuple[str, list]:
    """Main strategy type and side flags from the measures."""
    flags = []
    if p["specialist"]:
        flags.append(f"specialist:{p['specialist']}")
    if (p["exit"]["held_under_15min"] or 0) >= 0.5:
        flags.append("fast")
    h, s, a = p["hedge"], p["sizing"], p["all_in"]
    if (p["price"]["share_95c_plus"] or 0) >= 0.5:
        return "95c+ buyer", flags
    if (h["share_of_buy_usd"] or 0) >= 0.4:
        return "hedge", flags
    if ((s["raised_after_loss"] or 0) >= 0.4 and (s["raised_after_loss"] or 0) - (s["raised_after_win"] or 0) >= 0.25
            and s["doubling_runs_3plus"] >= 2):
        return "martingale", flags
    if (s["chain_share"] or 0) >= 0.2 and s["longest_chain"] >= 2:
        return "anti-martingale", flags
    if (a["share"] or 0) >= 0.1:
        return "all-in", flags
    if (p["exit"]["sold_before_resolution"] or 0) >= 0.4:
        return "early exit", flags
    return "directional", flags


# ---------------------------------------------------------------- batch run

SCHEMA = """
CREATE TABLE IF NOT EXISTS strategy (
    wallet   TEXT PRIMARY KEY,
    built_at INTEGER NOT NULL,
    type     TEXT NOT NULL,
    flags    TEXT NOT NULL,
    report   TEXT NOT NULL
);
"""

_MK: dict = {}
_HP = None


def _init(market_paths: list, hist_path) -> None:
    global _MK, _HP
    from .timeline import load_markets

    _MK = load_markets(market_paths)
    _HP = hist_path


def _one(args: tuple) -> tuple:
    import sqlite3

    from .universe import decode_rows

    wallet, since = args
    try:
        h = sqlite3.connect(f"file:{_HP}?mode=ro", uri=True)
        rows = decode_rows(h.execute("SELECT data FROM hist WHERE wallet=?", (wallet,)).fetchone()[0])
        cids = list({r["condition_id"] for r in rows if r["condition_id"] and r["ts"] >= since})
        meta = {}
        for i in range(0, len(cids), 900):
            part = cids[i:i + 900]
            for cid, t, s, e in h.execute(f"SELECT condition_id, title, slug, event_slug FROM market_meta WHERE condition_id IN ({','.join('?' * len(part))})", part):
                meta[cid] = (t or "", s or "", e or "")
        h.close()
        return wallet, profile(rows, _MK, meta, since), None
    except Exception as e:  # noqa: BLE001
        return wallet, None, f"{type(e).__name__}: {e}"[:300]


def candidates(data_dir) -> list[tuple[str, int]]:
    """Stage-1 candidates: a phase of 4+ weeks, traded in the last 7 days, average price under 95c, 50+ settled positions.
    Returns (wallet, phase start ts)."""
    import sqlite3

    t = sqlite3.connect(f"file:{data_dir / 'timeline.db'}?mode=ro", uri=True)
    out = []
    for (rep,) in t.execute("SELECT report FROM timeline WHERE phase_weeks >= 4"):
        r = json.loads(rep)
        p, a = r["phase"], r["activity"]
        if (a.get("days_since_last_trade") or 99) > 7 or (p.get("avg_price") or 1) >= 0.95 or (p.get("positions_settled") or 0) < 50:
            continue
        since = int(datetime.strptime(p["start"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        out.append((r["wallet"], since))
    return out


def run(data_dir, procs: int = 8, limit: int | None = None, report: float = 60.0) -> dict:
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    todo = candidates(data_dir)[:limit] if limit else candidates(data_dir)
    out = sqlite3.connect(data_dir / "strategy.db", timeout=60)
    out.execute("PRAGMA journal_mode=WAL")
    out.executescript(SCHEMA)
    stats = {"built": 0, "errors": 0, "todo": len(todo)}
    t0 = last = time.time()
    print(f"strategy | {len(todo):,} candidates, {procs} processes", flush=True)
    with Pool(procs, initializer=_init, initargs=([data_dir / "m0112.db", data_dir / "tracker.db", data_dir / "resolutions.db"], data_dir / "history_full.db")) as pool:
        for w, rep, err in pool.imap_unordered(_one, todo, chunksize=2):
            if err:
                stats["errors"] += 1
                print(f"strategy | {w}: {err}", flush=True)
                continue
            with out:
                out.execute("INSERT OR REPLACE INTO strategy VALUES (?,?,?,?,?)",
                            (w, int(time.time()), rep["type"], json.dumps(rep["flags"]), json.dumps(rep, separators=(",", ":"))))
            stats["built"] += 1
            if time.time() - last >= report:
                last = time.time()
                print(f"strategy | {stats['built']:,} of {len(todo):,}, {stats['errors']} errors, {stats['built'] / (time.time() - t0) * 60:,.0f}/min", flush=True)
    print(f"strategy | done: {stats}", flush=True)
    return stats
