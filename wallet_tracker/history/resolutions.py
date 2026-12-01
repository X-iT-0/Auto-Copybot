"""Market resolutions read from every loaded wallet's REDEEM rows (history_full.db) -> resolutions.db.

Why: a losing share pays nothing, so most wallets never redeem it. A position whose market is missing from the markets
tables then stays "open" forever while the wallet's winners are settled by their redeems, which inflates win rates and
PnL. But for almost every market *someone* redeemed the winning side: a redeem paying about $1 per share names the
winning outcome. With over a million histories loaded, that covers nearly every market, with no API calls.

Per market and outcome it keeps the highest payout per share seen and the earliest redeem time (closest to the resolution). An outcome paid about $1
is the winner (the other pays 0); both paid about 50c is a 50-50 resolution. The table has the same layout as the
tracker's `markets` table, so `timeline.load_markets` reads it directly.
"""
from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    condition_id TEXT PRIMARY KEY,
    closed_ts    INTEGER,
    prices       TEXT NOT NULL,   -- JSON payout per outcome, e.g. [1.0, 0.0]
    redeems      INTEGER NOT NULL -- redeem rows the answer rests on
);
"""
_HP = None


def _init(hist_path) -> None:
    global _HP
    _HP = hist_path


def _scan(wallets: list) -> dict:
    """cid -> {outcome: [best payout per share, earliest ts, count]} over a batch of wallets."""
    import sqlite3
    import zlib

    from .universe import TYPES

    redeem = TYPES.index("REDEEM")
    h = sqlite3.connect(f"file:{_HP}?mode=ro", uri=True)
    out: dict = {}
    for (w,) in wallets:
        r = h.execute("SELECT data FROM hist WHERE wallet=?", (w,)).fetchone()
        if not r:
            continue
        d = json.loads(zlib.decompress(r[0]))
        cids = d["cids"]
        for ts, t, _s, _p, size, usdc, c, o in d["r"]:
            if t != redeem and t != "REDEEM":
                continue
            if c < 0 or o not in (0, 1) or not size or size <= 0:
                continue
            ratio = (usdc or 0) / size
            e = out.setdefault(cids[c], {}).setdefault(o, [0.0, ts, 0])
            e[0] = max(e[0], ratio)
            e[1] = min(e[1], ts)
            e[2] += 1
    h.close()
    return out


def decide(per_outcome: dict) -> list | None:
    """Payout per outcome [o0, o1] from the best payout per share seen for each redeemed outcome, or None if unclear."""
    b0 = per_outcome.get(0, [None])[0]
    b1 = per_outcome.get(1, [None])[0]
    if b0 is not None and b0 >= 0.98 and (b1 is None or b1 <= 0.02):
        return [1.0, 0.0]
    if b1 is not None and b1 >= 0.98 and (b0 is None or b0 <= 0.02):
        return [0.0, 1.0]
    if b0 is not None and b1 is not None and 0.45 <= b0 <= 0.55 and 0.45 <= b1 <= 0.55:
        return [0.5, 0.5]
    return None


def run(data_dir, procs: int = 12, batch: int = 200) -> dict:
    import sqlite3
    from multiprocessing import Pool
    from pathlib import Path

    data_dir = Path(data_dir)
    hp = data_dir / "history_full.db"
    h = sqlite3.connect(f"file:{hp}?mode=ro", uri=True)
    wallets = h.execute("SELECT wallet FROM hist WHERE error IS NULL AND skipped IS NULL AND rows > 0").fetchall()
    h.close()
    batches = [wallets[i:i + batch] for i in range(0, len(wallets), batch)]
    seen: dict = {}
    t0 = last = time.time()
    print(f"resolutions | {len(wallets):,} wallets in {len(batches):,} batches, {procs} processes", flush=True)
    with Pool(procs, initializer=_init, initargs=(hp,)) as pool:
        for i, part in enumerate(pool.imap_unordered(_scan, batches), 1):
            for cid, outs in part.items():
                cur = seen.setdefault(cid, {})
                for o, (best, ts, n) in outs.items():
                    e = cur.setdefault(o, [0.0, ts, 0])
                    e[0] = max(e[0], best)
                    e[1] = min(e[1], ts)
                    e[2] += n
            if time.time() - last >= 60:
                last = time.time()
                print(f"resolutions | {i:,} of {len(batches):,} batches, {len(seen):,} markets, {(time.time() - t0) / 60:.1f} min", flush=True)
    out = sqlite3.connect(data_dir / "resolutions.db")
    out.executescript(SCHEMA)
    stats = {"markets_redeemed": len(seen), "resolved": 0, "unclear": 0}
    with out:
        out.execute("DELETE FROM markets")
        for cid, outs in seen.items():
            prices = decide(outs)
            if prices is None:
                stats["unclear"] += 1
                continue
            out.execute("INSERT INTO markets VALUES (?,?,?,?)", (cid, min(e[1] for e in outs.values()), json.dumps(prices), sum(e[2] for e in outs.values())))
            stats["resolved"] += 1
    print(f"resolutions | done: {stats}", flush=True)
    return stats
