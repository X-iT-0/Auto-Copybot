"""COPY-M0112 job: keeps candidate wallets' fills, builds training snapshots, trains, scores.

Runs as its own process beside the tracker (`python -m wallet_tracker m0112`), so the tracker never stops:
it reads the tracker's database read-only for the candidate list and keeps its own data in data/m0112.db.
It can also serve the web UI (with the COPY-M0112 page) on its own port.

Loop:
- fetch: every candidate's fills (150 days on first load, then incrementally), once a day for active
  wallets and once a week for the stopped ones kept for training (so wallets that blew up are learned from);
- per wallet after each fetch: today's assessment and score, plus any missing weekly training snapshots
  and labels that have become known;
- train: when there is no model, it is a week old, or the labelled rows grew by a quarter; then rescore.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..copycheck.replay import DAY, DEFAULT_SETTINGS, Fill, Market, MarketCache
from ..polymarket.client import Client, RateLimiter
from . import m0112 as M

FIRST_LOAD = 150 * DAY
KEEP = 200 * DAY
MAX_PAGES = 20
ACTIVE_REFRESH, IDLE_REFRESH = DAY, 7 * DAY
RETRAIN_AGE, RETRAIN_GROWTH, MIN_TRAIN_ROWS = 7 * DAY, 1.25, 500
TRAINING_EXTRA = 3000  # stopped wallets kept for training (survivorship)
# this process shares the IP with the tracker: a small slice of the published limits
# (the budget of all shards together; each process takes its share)
LIMITS = {"_all": 200, "trades": 20, "positions": 20, "activity": 80, "gamma": 300, "rpc": 10}

SCHEMA = """
CREATE TABLE IF NOT EXISTS fills (
    wallet     TEXT PRIMARY KEY,
    fetched_at INTEGER NOT NULL,
    start_ts   INTEGER NOT NULL,   -- history is complete from here
    last_ts    INTEGER NOT NULL,
    active     INTEGER NOT NULL,   -- a current candidate (else kept for training only)
    rebate     REAL NOT NULL DEFAULT 0,
    pairs      TEXT NOT NULL,      -- JSON timestamps of merges/splits/converts
    data       BLOB NOT NULL,      -- zlib JSON {"cids": [...], "f": [[ts, buy, price, usdc, shares, cid#, outcome], ...]}
    error      TEXT
);
CREATE TABLE IF NOT EXISTS markets (condition_id TEXT PRIMARY KEY, closed_ts INTEGER, prices TEXT NOT NULL, neg_risk_id TEXT);
CREATE TABLE IF NOT EXISTS snapshots (
    wallet   TEXT NOT NULL,
    t        INTEGER NOT NULL,
    skey     TEXT NOT NULL,
    n        REAL NOT NULL,
    excluded INTEGER NOT NULL,
    features TEXT NOT NULL,
    label    TEXT,                 -- JSON, once T + 21 d has passed
    PRIMARY KEY (wallet, t, skey)
);
CREATE TABLE IF NOT EXISTS models (
    version    INTEGER PRIMARY KEY AUTOINCREMENT,
    trained_at INTEGER NOT NULL,
    skey       TEXT NOT NULL,
    method     TEXT NOT NULL,
    rows       INTEGER NOT NULL,
    model      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scores (
    wallet       TEXT PRIMARY KEY,
    scored_at    INTEGER NOT NULL,
    skey         TEXT NOT NULL,
    model_version INTEGER,
    active       INTEGER NOT NULL,
    status       TEXT NOT NULL,
    safety       REAL,
    n            REAL, n_min REAL, n_max REAL,
    excluded     TEXT NOT NULL,     -- JSON list of failed X rules
    copy_pnl30   REAL, copy_mdd30 REAL, own_pnl30 REAL, slope30 REAL, r2_30 REAL,
    trades_day   REAL, active_days INTEGER, max_streak INTEGER, positions30 INTEGER, last_buy INTEGER,
    report       TEXT NOT NULL      -- JSON: exclusions, ratio, summary, features, contributions
);
CREATE INDEX IF NOT EXISTS scores_status ON scores(status, safety);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def model_settings(s: dict) -> dict:
    """The copy settings the model uses (the ratio is per wallet, so the saved ratio is ignored). Slippage is the model's
    own (M.MODEL_SLIPPAGE), not the tracker's checklist setting."""
    return {k: float(s[k]) for k in ("min_order", "bankroll")} | {"slippage": M.MODEL_SLIPPAGE, "ratio": 1.0}


def skey_of(s: dict) -> str:
    return f"f{M.FEATURE_VERSION}:" + json.dumps({k: float(s[k]) for k in ("min_order", "slippage", "bankroll")}, sort_keys=True)


def encode(fills: list[Fill]) -> bytes:
    cids: dict[str, int] = {}
    rows = [[f.ts, 1 if f.side == "BUY" else 0, round(f.price, 4), round(f.usdc, 4), round(f.shares, 4), cids.setdefault(f.cid, len(cids)), f.outcome] for f in fills]
    return zlib.compress(json.dumps({"cids": list(cids), "f": rows}, separators=(",", ":")).encode(), 6)


def decode(blob: bytes) -> list[Fill]:
    d = json.loads(zlib.decompress(blob))
    cids = d["cids"]
    return [Fill(ts, "BUY" if b else "SELL", p, u, sh, f"{cids[c]}:{o}", cids[c], o) for ts, b, p, u, sh, c, o in d["f"]]


def fills_from_rows(rows: list[dict]) -> tuple[list[Fill], list[int]]:
    """Trade fills (token = market:outcome) and merge/split/convert times, oldest first."""
    fills, pairs = [], []
    for r in rows:
        typ = r.get("type")
        if typ in ("MERGE", "SPLIT", "CONVERT"):
            pairs.append(int(r["timestamp"]))
        elif typ == "TRADE" and r.get("side") in ("BUY", "SELL") and r.get("condition_id"):
            cid, o = r["condition_id"], int(r.get("outcome_index") or 0)
            fills.append(Fill(int(r["timestamp"]), r["side"], float(r.get("price") or 0), float(r.get("usdc_size") or 0), float(r.get("size") or 0), f"{cid}:{o}", cid, o))
    fills.sort(key=lambda f: f.ts)
    return fills, sorted(pairs)


class _Rows(list):
    def fetchone(self):
        return self[0] if self else None


class ModelStore:
    def __init__(self, path: str | Path, tracker_db: str | Path):
        self.path, self.tracker_db = Path(path), Path(tracker_db)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "built_key" not in {r[1] for r in self.db.execute("PRAGMA table_info(fills)")}:
            # the snapshot key a wallet's snapshots were last built under; a new key (label or features changed)
            # rebuilds them from the stored fills, without downloading again
            self.db.execute("ALTER TABLE fills ADD COLUMN built_key TEXT")
            self.db.commit()
        self.lock = threading.RLock()

    def close(self):
        self.db.close()

    def _q(self, sql: str, args=()) -> "_Rows":
        """Read under the lock: one connection is shared by the worker threads."""
        with self.lock:
            return _Rows(self.db.execute(sql, args).fetchall())

    def tracker(self) -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{self.tracker_db.as_posix()}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    def set_meta(self, key: str, value) -> None:
        with self.lock:
            self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
            self.db.commit()

    def meta(self, key: str):
        r = self._q("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    # -- what the tracker knows
    def settings(self) -> dict:
        with self.tracker() as con:
            r = con.execute("SELECT value FROM meta WHERE key='copy_settings'").fetchone()
        return {**DEFAULT_SETTINGS, **(json.loads(r[0]) if r else {})}

    def candidates(self, now: int, s: dict) -> tuple[list[str], list[str]]:
        """Active candidates (best known first) and stopped wallets kept for training."""
        base = "w.total_pnl > 0 AND w.trade_count <= 200 * MAX(COALESCE(w.age_days, 1), 1) AND w.metrics_at IS NOT NULL"
        with self.tracker() as con:
            has_checks = con.execute("SELECT 1 FROM sqlite_master WHERE name='copy_checks'").fetchone()
            join = "LEFT JOIN copy_checks c ON c.wallet = w.wallet" if has_checks else ""
            order = "COALESCE(c.failed, 99), " if has_checks else ""
            active = [r[0] for r in con.execute(
                f"SELECT w.wallet FROM wallets w {join} WHERE w.last_trade_ts >= ? AND w.avg_bet >= ? AND {base} ORDER BY {order} w.total_pnl DESC",
                (now - 2 * DAY, s["min_order"]))]
            idle = [r[0] for r in con.execute(
                f"SELECT w.wallet FROM wallets w WHERE w.last_trade_ts < ? AND w.last_trade_ts >= ? AND w.closed_count >= 30 AND {base} "
                "ORDER BY w.last_trade_ts DESC LIMIT ?", (now - 2 * DAY, now - 45 * DAY, TRAINING_EXTRA))]
        return active, idle

    # -- fills
    def created(self, wallet: str) -> int | None:
        """The account's creation time, as the tracker loaded it (None when unknown)."""
        try:
            con = self.tracker()
            try:
                r = con.execute("SELECT created_ts FROM wallets WHERE wallet=?", (wallet,)).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return None
        return int(r[0]) if r and r[0] else None

    def fetched(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self._q("SELECT wallet, fetched_at FROM fills")}

    def load(self, wallet: str) -> dict | None:
        r = self._q("SELECT * FROM fills WHERE wallet=?", (wallet,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["fills"] = decode(d.pop("data"))
        d["pairs"] = json.loads(d["pairs"])
        return d

    def save(self, wallet: str, now: int, start_ts: int, fills: list[Fill], pairs: list[int], rebate: float, active: bool) -> None:
        last = fills[-1].ts if fills else start_ts
        with self.lock:
            self.db.execute(
                "INSERT INTO fills (wallet, fetched_at, start_ts, last_ts, active, rebate, pairs, data, error) VALUES (?,?,?,?,?,?,?,?,NULL) ON CONFLICT(wallet) DO UPDATE SET fetched_at=excluded.fetched_at, start_ts=excluded.start_ts, "
                "last_ts=excluded.last_ts, active=excluded.active, rebate=excluded.rebate, pairs=excluded.pairs, data=excluded.data, error=NULL",
                (wallet, now, start_ts, last, int(active), rebate, json.dumps(pairs), encode(fills)))
            self.db.commit()

    def built(self) -> dict[str, tuple[int, str | None, bool]]:
        """wallet -> (fetched_at, snapshot key built under, active)"""
        return {r[0]: (r[1], r[2], bool(r[3])) for r in self._q("SELECT wallet, fetched_at, built_key, active FROM fills WHERE error IS NULL")}

    def mark_built(self, wallet: str, key: str) -> None:
        with self.lock:
            self.db.execute("UPDATE fills SET built_key=? WHERE wallet=?", (key, wallet))
            self.db.commit()

    def save_error(self, wallet: str, now: int, err: str) -> None:
        with self.lock:
            self.db.execute("UPDATE fills SET error=?, fetched_at=? WHERE wallet=?", (err[:500], now, wallet))
            self.db.commit()

    # -- markets (MarketCache store interface); the tracker's resolved markets are read too
    def markets(self, cids: list[str]) -> dict[str, Market]:
        out: dict[str, Market] = {}
        for i in range(0, len(cids), 500):
            chunk = cids[i : i + 500]
            q = f"SELECT * FROM markets WHERE condition_id IN ({','.join('?' * len(chunk))})"
            rows = list(self._q(q, chunk))
            missing = set(chunk) - {r["condition_id"] for r in rows}
            if missing:
                with self.tracker() as con:
                    rows += list(con.execute(f"SELECT * FROM markets WHERE condition_id IN ({','.join('?' * len(missing))})", list(missing)))
            for r in rows:
                out[r["condition_id"]] = Market(r["condition_id"], True, r["closed_ts"], json.loads(r["prices"]), r["neg_risk_id"])
        return out

    def save_markets(self, ms: list[Market]) -> None:
        with self.lock:
            self.db.executemany("INSERT OR REPLACE INTO markets VALUES (?,?,?,?)", [(m.cid, m.closed_ts, json.dumps(m.prices), m.neg_risk_id) for m in ms])
            self.db.commit()

    # -- snapshots
    def snapshot_keys(self, wallet: str, skey: str) -> dict[int, bool]:
        """t -> label known"""
        return {r[0]: r[1] is not None for r in self._q("SELECT t, label FROM snapshots WHERE wallet=? AND skey=?", (wallet, skey))}

    def save_snapshots(self, wallet: str, skey: str, rows: list[tuple]) -> None:
        """rows: (t, n, excluded, features, label)"""
        with self.lock:
            self.db.executemany(
                "INSERT INTO snapshots VALUES (?,?,?,?,?,?,?) ON CONFLICT(wallet, t, skey) DO UPDATE SET label=excluded.label",
                [(wallet, t, skey, n, int(ex), json.dumps(f), json.dumps(lb) if lb is not None else None) for t, n, ex, f, lb in rows])
            self.db.commit()

    def labelled(self, skey: str) -> list[dict]:
        out = []
        for r in self._q("SELECT wallet, t, excluded, features, label FROM snapshots WHERE skey=? AND label IS NOT NULL", (skey,)):
            lb = json.loads(r["label"])
            out.append({"wallet": r["wallet"], "t": r["t"], "excluded": bool(r["excluded"]), "features": json.loads(r["features"]), "safe": lb["safe"], "label": lb})
        return out

    def snapshot_counts(self, skey: str) -> tuple[int, int]:
        return self._q("SELECT COUNT(*), COUNT(label) FROM snapshots WHERE skey=?", (skey,)).fetchone()

    # -- models and scores
    def latest_model(self, skey: str) -> dict | None:
        r = self._q("SELECT version, model FROM models WHERE skey=? ORDER BY version DESC LIMIT 1", (skey,)).fetchone()
        if r is None:
            return None
        m = json.loads(r["model"])
        m["version"] = r["version"]
        return m

    def save_model(self, m: dict, skey: str) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO models (trained_at, skey, method, rows, model) VALUES (?,?,?,?,?)",
                                  (m["trained_at"], skey, m["method"], m["rows"], json.dumps(m, default=_json_default)))
            self.db.commit()
            return cur.lastrowid

    def save_score(self, wallet: str, now: int, skey: str, version: int | None, active: bool, status: str, safety: float | None, a: dict, contrib: list) -> None:
        sm, rr = a["summary"], a["ratio"]
        rep = {"exclusions": a["exclusions"], "ratio": rr, "summary": sm, "features": a["features"], "contributions": contrib, "sample": a["sample"],
               "baseline": a.get("baseline"), "rules_version": M.RULES_VERSION, "style": M.style_of(a["features"]),
               "exp_ret": a.get("exp_ret"), "score": a.get("score"), "score_pct": a.get("score_pct"), "p_safe": a.get("p_safe"),
               "p_profit": a.get("p_profit"), "usd14": a.get("usd14"), "rank": a.get("rank")}
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO scores VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (wallet, now, skey, version, int(active), status, safety, rr["n"], rr["n_min"], rr["n_max"],
                 json.dumps(M.hard_fail(a["exclusions"])),
                 sm["copy_pnl30"], sm["copy_mdd30"], sm["own_pnl30"], sm["slope30"], sm["r2_30"], sm["trades_day"], sm["active_days"],
                 sm["max_streak"], sm["positions30"], sm["last_buy"], json.dumps(rep, default=_json_default)))
            self.db.commit()


def _json_default(o):
    if isinstance(o, float) and math.isinf(o):
        return None
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(type(o))


def _clean(x):
    """JSON-safe copy: inf/nan -> None"""
    if isinstance(x, float):
        return None if math.isinf(x) or math.isnan(x) else x
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    return x


class Job:
    def __init__(self, store: ModelStore, workers: int = 6, client: Client | None = None, shard: int = 0, shards: int = 1):
        """Several processes can share the work (Python runs one core per process): shard i of k takes the wallets
        whose address hashes to i; shard 0 alone trains, and reports the combined progress."""
        self.store = store
        self.shard, self.shards = shard, shards
        self.client = client or Client(RateLimiter({k: max(1, v // shards) for k, v in LIMITS.items()}))
        self.workers = workers
        self.markets = MarketCache(store)
        self.model: dict | None = None
        self.stop = threading.Event()
        self.inflight: set[str] = set()
        self.lock = threading.Lock()
        self.done = self.errors = 0
        self.started = time.time()
        self.events: list[float] = []

    # ---- one wallet
    def fetch(self, wallet: str, now: int, active: bool) -> dict:
        old = self.store.load(wallet)
        start = max(old["last_ts"], now - KEEP) if old else now - FIRST_LOAD
        rows, truncated = [], False
        for n, page in enumerate(self.client.pages("activity", user=wallet, start=start), 1):
            rows += page
            if n >= MAX_PAGES:
                truncated = True
                break
        new, pairs = fills_from_rows(rows)
        if old and not truncated:
            seen = {(f.ts, f.token, f.side, f.usdc, f.shares) for f in old["fills"] if f.ts >= start}
            fills = [f for f in old["fills"] if f.ts >= now - KEEP] + [f for f in new if (f.ts, f.token, f.side, f.usdc, f.shares) not in seen]
            pairs = sorted(set([p for p in old["pairs"] if p >= now - KEEP] + pairs))
            start_ts = max(old["start_ts"], now - KEEP)
        else:
            fills = new
            start_ts = new[0].ts if truncated and new else start
        stats = self.client.user_stats(wallet) or {}
        pnl = stats.get("all_time_pnl") or {}
        reb = float(pnl.get("maker_rebate") or 0) + float(pnl.get("taker_rebate") or 0)
        real = abs(float(pnl.get("realized_pnl") or 0))
        rebate = reb / (real + reb) if real + reb > 0 else 0.0
        self.store.save(wallet, now, start_ts, fills, pairs, rebate, active)
        return {"fills": fills, "pairs": pairs, "rebate": rebate, "start_ts": start_ts}

    def process(self, wallet: str, active: bool, local: bool = False) -> None:
        """Fetch new fills (or, with `local`, only rebuild from the stored ones), then snapshots and today's score."""
        now = int(time.time())
        try:
            d = self.store.load(wallet) if local else self.fetch(wallet, now, active)
            if d is None:
                return
            cids = list(dict.fromkeys(f.cid for f in d["fills"]))
            mk = self.markets.get(self.client, cids)
            s = model_settings(self.store.settings())
            key = skey_of(s)
            self.snapshots(wallet, d, mk, s, key, now)
            self.store.mark_built(wallet, key)
            if active:
                self.score(wallet, d, mk, s, key, now)
            with self.lock:
                self.done += 1
                self.events.append(time.time())
        except Exception as e:  # noqa: BLE001 - one wallet's failure must not stop the job
            with self.lock:
                self.errors += 1
            self.store.save_error(wallet, now, f"{type(e).__name__}: {e}")
            if not isinstance(e, OSError) and "ApiError" not in type(e).__name__:
                traceback.print_exc()

    def snapshots(self, wallet: str, d: dict, mk: dict, s: dict, key: str, now: int) -> None:
        have = self.store.snapshot_keys(wallet, key)
        created = self.store.created(wallet)
        rows = []
        for t in M.snapshot_dates(d["start_ts"], now):
            known = t + M.SETTLE <= now
            if t in have and (have[t] or not known):
                continue
            a = M.assess(wallet, d["fills"], d["pairs"], d["rebate"], M.as_of(mk, t), s, t, d.get("start_ts"), created)
            if a["sample"] < M.MIN_SAMPLE:
                continue
            lb = M.label(d["fills"], mk, s, a["ratio"]["n"], t) if known else None
            if known and lb is None:
                continue
            excluded = bool(M.hard_fail(a["exclusions"])) or not a["ratio"]["copyable"]
            rows.append((t, a["ratio"]["n"], excluded, _clean(a["features"]), lb))
        if rows:
            self.store.save_snapshots(wallet, key, rows)

    def score(self, wallet: str, d: dict, mk: dict, s: dict, key: str, now: int) -> None:
        a = _clean(M.assess(wallet, d["fills"], d["pairs"], d["rebate"], mk, s, now, d.get("start_ts"), self.store.created(wallet)))
        self.save_scored(wallet, a, key, now)

    def save_scored(self, wallet: str, a: dict, key: str, now: int) -> None:
        safety, contrib, er = apply_model(self.model, a)
        self.store.save_score(wallet, now, key, self.model["version"] if self.model else None, True, M.status_of(a, er, a.get("p_profit")), safety, a, contrib)

    def save_scored_many(self, items: list[tuple[str, dict]], key: str, now: int, batch: int = 2000) -> None:
        for i in range(0, len(items), batch):
            chunk = items[i : i + batch]
            for (w, a), (safety, contrib, er) in zip(chunk, apply_models(self.model, [a for _, a in chunk])):
                self.store.save_score(w, now, key, self.model["version"] if self.model else None, True, M.status_of(a, er, a.get("p_profit")), safety, a, contrib)

    # ---- training
    def maybe_train(self, force: bool = False) -> bool:
        s = model_settings(self.store.settings())
        key = skey_of(s)
        cur = self.store.latest_model(key)
        if self.model is None or self.model.get("version") != (cur or {}).get("version"):
            self.model = cur
        if self.shard:
            return False
        total, labelled = self.store.snapshot_counts(key)
        if labelled < MIN_TRAIN_ROWS:
            return False
        due = force or cur is None or time.time() - cur["trained_at"] > RETRAIN_AGE or labelled >= RETRAIN_GROWTH * cur["rows"]
        if not due:
            return False
        rows = self.store.labelled(key)
        names = sorted({k for r in rows for k in r["features"]})
        t0 = time.time()
        m = M.train(rows, names)
        m["settings"] = s
        m["train_seconds"] = round(time.time() - t0, 1)
        m["version"] = self.store.save_model(m, key)
        self.model = m
        wf = m["walk_forward"]
        print(f"{time.strftime('%H:%M:%S')}  {M.MODEL} v{m['version']}: {m['rows']:,} rows, {m['dates']} weeks, method {m['method']}, "
              f"walk-forward AUC corr {_f(wf['corr'], 'auc')} ridge {_f(wf['ridge'], 'auc')} ({m['train_seconds']} s)", flush=True)
        wr = (m.get("walk_forward_ret") or {}).get("summary") or {}
        if wr:
            print("    return model, unseen weeks: " + ", ".join(f"{k} {v['ret'] * 100:+.1f}% (n={v['n']:,})" for k, v in wr.items() if v.get("ret") is not None), flush=True)
        self.rescore(key, s)
        return True

    def rescore(self, key: str, s: dict) -> None:
        """New weights apply to stored assessments at once; no API calls."""
        m = self.model
        rows = list(self.store._q("SELECT wallet, scored_at, active, report FROM scores WHERE skey=?", (key,)))
        for i in range(0, len(rows), 2000):
            chunk = rows[i : i + 2000]
            reps = [json.loads(r["report"]) for r in chunk]
            for r, rep, (safety, contrib, er) in zip(chunk, reps, apply_models(m, reps)):
                rep["contributions"] = contrib
                rep["style"] = M.style_of(rep["features"])
                with self.store.lock:
                    self.store.db.execute("UPDATE scores SET safety=?, model_version=?, status=?, report=? WHERE wallet=?",
                                          (safety, m["version"], M.status_of(rep, er, rep.get("p_profit")), json.dumps(rep, default=_json_default), r["wallet"]))
            with self.store.lock:
                self.store.db.commit()

    def reassess(self) -> None:
        """Exclusion rules changed: re-judge every scored wallet from its stored history (shard 0, once per rules version)."""
        if self.store.meta("rules_version") == M.RULES_VERSION:
            return
        s = model_settings(self.store.settings())
        key = skey_of(s)
        wallets = [r[0] for r in self.store._q("SELECT wallet FROM scores WHERE active = 1 AND COALESCE(json_extract(report, '$.rules_version'), 0) != ?", (M.RULES_VERSION,))]
        print(f"{time.strftime('%H:%M:%S')}  exclusion rules v{M.RULES_VERSION}: re-judging {len(wallets):,} scored wallets from stored history", flush=True)
        for w in wallets:
            if self.stop.is_set():
                return
            d = self.store.load(w)
            if d is None:
                continue
            try:
                mk = self.markets.get(self.client, list(dict.fromkeys(f.cid for f in d["fills"])))
                self.score(w, d, mk, s, key, int(time.time()))
            except Exception as e:  # noqa: BLE001
                print(f"re-judge {w}: {type(e).__name__}: {e}", flush=True)
        self.store.set_meta("rules_version", M.RULES_VERSION)
        print(f"{time.strftime('%H:%M:%S')}  re-judged {len(wallets):,} wallets", flush=True)

    # ---- loop
    def due(self, now: int) -> list[tuple[str, bool]]:
        s = self.store.settings()
        active, idle = self.store.candidates(now, s)
        built = self.store.built()
        fetched = {w: b[0] for w, b in built.items()}
        mine = (lambda w: int(w[2:10], 16) % self.shards == self.shard) if self.shards > 1 else (lambda w: True)
        active, idle = [w for w in active if mine(w)], [w for w in idle if mine(w)]
        key = skey_of(model_settings(s))
        # stored wallets whose snapshots were built under another key (label/features changed): rebuild locally, first
        a_set = set(active)
        out = [(w, w in a_set, True) for w, (f_at, k, act) in built.items() if mine(w) and k != key and now - f_at < ACTIVE_REFRESH]
        redo = {w for w, _, _ in out}
        rest = [(w, True, False) for w in active if w not in redo and now - fetched.get(w, 0) >= ACTIVE_REFRESH]
        rest += [(w, False, False) for w in idle if w not in redo and now - fetched.get(w, 0) >= IDLE_REFRESH]
        # never-fetched active wallets first, then the stale ones
        rest.sort(key=lambda x: (not x[1], x[0] in fetched))
        out += rest
        self._counts = (len(active), len(idle), sum(w in fetched for w in active), sum(w in fetched for w in idle))
        return out

    def status(self) -> dict:
        now = time.time()
        with self.lock:
            self.events = [e for e in self.events if now - e < 600]
            rate = len(self.events) / 10
        s = model_settings(self.store.settings())
        total, labelled = self.store.snapshot_counts(skey_of(s))
        a, i, _, _ = getattr(self, "_counts", (0, 0, 0, 0))
        fa, fi = (self.store._q("SELECT COALESCE(SUM(active = 1), 0), COALESCE(SUM(active = 0), 0) FROM fills WHERE error IS NULL").fetchone())
        m = self.model
        others = [self.store.meta(f"status{k}") or {} for k in range(1, self.shards)] if not self.shard else []
        others = [o for o in others if now - o.get("at", 0) < 300]
        rate += sum(o.get("per_min", 0) for o in others)
        a += sum(o.get("active", 0) for o in others)
        i += sum(o.get("idle", 0) for o in others)
        return {"at": int(now), "uptime_s": int(now - self.started), "active": a, "active_loaded": fa, "idle": i, "idle_loaded": fi,
                "per_min": round(rate, 1), "shards": self.shards, "done": self.done, "errors": self.errors, "snapshots": total, "labelled": labelled,
                "model_version": m["version"] if m else None, "api_calls": self.client.calls}

    def run(self, duration: float | None = None, report_every: float = 60.0) -> None:
        self.maybe_train()
        if self.shard == 0:
            threading.Thread(target=self.reassess, name="m0112-reassess", daemon=True).start()
        end = time.time() + duration if duration else None
        last_report = last_train = 0.0
        queue: list[tuple[str, bool]] = []
        last_due = 0.0
        with ThreadPoolExecutor(self.workers, thread_name_prefix="m0112") as pool:
            futures = set()
            while not self.stop.is_set() and (end is None or time.time() < end):
                now = time.time()
                if not queue and now - last_due > 120:
                    queue = self.due(int(now))
                    last_due = now
                while queue and len(futures) < self.workers * 2:
                    w, active, local = queue.pop(0)
                    futures.add(pool.submit(self.process, w, active, local))
                futures = {f for f in futures if not f.done()}
                if now - last_train > 600:
                    last_train = now
                    try:
                        self.maybe_train()
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                if now - last_report > report_every:
                    last_report = now
                    st = self.status()
                    self.store.set_meta(f"status{self.shard}" if self.shard else "status", st)
                    print(f"{time.strftime('%H:%M:%S')}  m0112 | active {st['active_loaded']:,}/{st['active']:,} loaded | training-only {st['idle_loaded']:,}/{st['idle']:,} "
                          f"| {st['per_min']}/min err {st['errors']} | snapshots {st['snapshots']:,} labelled {st['labelled']:,} | model v{st['model_version'] or '-'}", flush=True)
                time.sleep(0.5)
            self.stop.set()


def apply_model(model: dict | None, a: dict) -> tuple[float | None, list, float | None]:
    """Score one assessment in place: (safety column, reasons, expected return). See apply_models."""
    return apply_models(model, [a])[0]


def apply_models(model: dict | None, reps: list[dict]) -> list[tuple[float | None, list, float | None]]:
    """Score assessments in place, in one batch. Since 28 Nov 2026 the `safety` column holds the chance (%) that copying the
    wallet for the next 14 days ends in profit; exp_ret is the typical copy return per $, usd14 the typical $ result at the
    bankroll, rank = chance x return (what bots A and B sort by), and the old safe-fortnight probability is p_safe (bot C)."""
    if not reps:
        return []
    if not model or not (model.get("gbm") or model.get("ret")):
        for a in reps:
            a.update(exp_ret=None, score=None, score_pct=None, p_safe=None, baseline=None, p_profit=None, usd14=None, rank=None)
        return [(None, [], None)] * len(reps)
    out = []
    if model.get("gbm"):
        preds = M.predict_gbm(model["gbm"], [a["features"] for a in reps])
        for a, r in zip(reps, preds):
            p, _ = M.predict(model, a["features"])
            a.update(exp_ret=r["exp_ret"], usd14=r["usd14"], p_profit=r["p_profit"], rank=r["rank"], score=r["rank"], score_pct=None,
                     p_safe=round(p * 100, 1), baseline=model["gbm"].get("base_ret"))
            out.append((round(r["p_profit"] * 100, 1), r["reasons"], r["exp_ret"]))
        return out
    for a in reps:  # a model trained before 28 Nov 2026: the percentile return model
        r = M.predict_return(model["ret"], a["features"])
        p, _ = M.predict(model, a["features"])
        a.update(exp_ret=r["exp_ret"], score=r["score"], score_pct=r["score_pct"], p_safe=round(p * 100, 1), baseline=r["baseline"], p_profit=None, usd14=None, rank=None)
        out.append((round(r["exp_ret"] * 100, 2), r["lines"], r["exp_ret"]))
    return out


# ------------------------------------------------------------------ one-off parallel rebuild (new snapshot key)

_RB: dict = {}


def _rb_init(m0112_path: str, tracker_path: str, s: dict, key: str, now: int) -> None:
    _RB.update(store=ModelStore(m0112_path, tracker_path), s=s, key=key, now=now)


def _rb_one(item: tuple[str, bool]) -> tuple[str, bool, list, dict | None, str | None]:
    """Snapshots (and, for an active wallet, today's assessment) from stored fills and stored markets only."""
    wallet, active = item
    st, s, key, now = _RB["store"], _RB["s"], _RB["key"], _RB["now"]
    try:
        d = st.load(wallet)
        if d is None:
            return wallet, active, [], None, None
        mk = st.markets(list(dict.fromkeys(f.cid for f in d["fills"])))
        have = st.snapshot_keys(wallet, key)
        created = st.created(wallet)
        rows = []
        for t in M.snapshot_dates(d["start_ts"], now):
            known = t + M.SETTLE <= now
            if t in have and (have[t] or not known):
                continue
            a = M.assess(wallet, d["fills"], d["pairs"], d["rebate"], M.as_of(mk, t), s, t, d.get("start_ts"), created)
            if a["sample"] < M.MIN_SAMPLE:
                continue
            lb = M.label(d["fills"], mk, s, a["ratio"]["n"], t) if known else None
            if known and lb is None:
                continue
            excluded = bool(M.hard_fail(a["exclusions"])) or not a["ratio"]["copyable"]
            rows.append((t, a["ratio"]["n"], excluded, _clean(a["features"]), lb))
        today = _clean(M.assess(wallet, d["fills"], d["pairs"], d["rebate"], mk, s, now, d.get("start_ts"), created)) if active else None
        return wallet, active, rows, today, None
    except Exception as e:  # noqa: BLE001
        return wallet, active, [], None, f"{type(e).__name__}: {e}"


def rebuild(store: ModelStore, procs: int = 12) -> None:
    """Rebuild every stored wallet's snapshots under the current key in `procs` processes, train, and score the active
    wallets: the new model is ready in about an hour instead of waiting for the daily refresh. Run with the job stopped."""
    import multiprocessing as mp

    s = model_settings(store.settings())
    key = skey_of(s)
    now = int(time.time())
    # every stored wallet, also those whose last fetch failed (their stored fills are still good)
    items = [(r[0], bool(r[2])) for r in store._q("SELECT wallet, built_key, active FROM fills") if r[1] != key]
    print(f"{time.strftime('%H:%M:%S')}  rebuilding {len(items):,} wallets under {key} in {procs} processes", flush=True)
    todays: dict[str, dict] = {}
    t0, done, errs = time.time(), 0, 0
    with mp.get_context("spawn").Pool(procs, initializer=_rb_init, initargs=(str(store.path), str(store.tracker_db), s, key, now)) as pool:
        for wallet, active, rows, today, err in pool.imap_unordered(_rb_one, items, chunksize=4):
            done += 1
            if err:
                errs += 1
                continue
            if rows:
                store.save_snapshots(wallet, key, rows)
            store.mark_built(wallet, key)
            if today is not None:
                todays[wallet] = today
            if done % 500 == 0:
                print(f"{time.strftime('%H:%M:%S')}  {done:,}/{len(items):,} wallets, {errs} errors, {time.time() - t0:,.0f} s", flush=True)
    print(f"{time.strftime('%H:%M:%S')}  rebuilt {done:,} wallets ({errs} errors) in {time.time() - t0:,.0f} s; training", flush=True)
    job = Job(store, workers=1)
    if not job.maybe_train(force=True):
        print("not enough labelled snapshots to train", flush=True)
        return
    job.save_scored_many(list(todays.items()), key, now)
    store.set_meta("rules_version", M.RULES_VERSION)
    print(f"{time.strftime('%H:%M:%S')}  scored {len(todays):,} active wallets with model v{job.model['version']}", flush=True)


def _f(d, k):
    return f"{d[k]:.3f}" if d and d.get(k) is not None else "—"
