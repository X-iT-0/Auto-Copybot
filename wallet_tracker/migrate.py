"""Move the whole system to another server with as little data as possible (3 Dec 2026).

`export` reads data/ (read-only, while every service keeps running) and writes a bundle folder. `restore` turns a bundle
back into a data/ folder that the unchanged code runs on. Nothing in data/ is converted, vacuumed or deleted: the
database freeze of 1 Dec 2026 still holds for the live files.

What goes into the bundle, and why (inventory of 3 Dec 2026):

- history_full.db (22.6 GiB, the downloaded histories) -> histories.pack.db.zst. Each wallet's JSON keeps its rows
  byte for byte; only its own list of 66-character market ids is replaced by numbers into one shared market table, and
  the result is compressed with zstd instead of zlib. About half the size, and `restore` rebuilds the exact same JSON.
- Source data that cannot be computed again locally, each copied with VACUUM INTO (a consistent snapshot of a live
  file) and compressed with zstd: history_delta.db (rows since the snapshot, sync state; its delta_ts index is dropped
  and rebuilt on first open), tracker.db, m0112.db (paper-bot ledgers, model data), auth.db.
- Small derived files that are slow to rebuild or depend on the date they were made: resolutions.db (results learned
  from redeems), positions.db (with the pending redeem follow-ups), candidates.db, walkforward.db, copy_weights.json,
  strategy.db, stage4.db, checks.db, refresh_state.json.
- Left out: timeline.db, brackets.db, verdicts.db (rebuilt on the new server: about 61, 27 and 7 minutes), universe.db
  (the leaderboard walk, 43 minutes, only needed to download every history again), old versions and backups, logs.
- Never in the bundle: proxy.txt and .env. They hold secrets; copy them by hand.

Order matters while services run: refresh_state.json is copied first and history_delta.db last, so the new server's
first refresh round recalculates every wallet that changed while the bundle was made.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
import zlib
from pathlib import Path

PACK = "histories.pack.db"
LEVEL = 9  # zstd level for the histories: 3 Dec benchmark, ratio 0.54 of zlib at ~15 MB/s per process (15: 0.51 at 3 MB/s)
FILE_LEVEL = 6  # zstd level for whole database files

# (file, what it is). Copied in this order (see the module docstring).
COPY = [
    ("refresh_state.json", "refresh's watermark: copied first, so nothing that changes during the export is skipped"),
    ("copy_weights.json", "the fitted copy-score weights (depend on the walk-forward run date)"),
    ("positions.db", "open-positions index and pending redeem follow-ups (rebuild 15 min, but the follow-ups are a queue)"),
    ("candidates.db", "today's copy and observe lists (rebuild 9 min)"),
    ("checks.db", "results of the daily checks"),
    ("walkforward.db", "walk-forward picks, depend on the run date (rebuild 10 min, different result)"),
    ("strategy.db", "strategy profiles (rebuild 10 h)"),
    ("stage4.db", "stage-4 replay results"),
    ("resolutions.db", "market results learned from redeems (rebuild 30 min plus positions --build)"),
    ("auth.db", "the web UI's sign-in account"),
    ("tracker.db", "tracked wallets, Gamma market results, categories, dashboard settings"),
    ("m0112.db", "paper-bot ledgers, live fills, model snapshots and scores, Gamma market results"),
    ("history_delta.db", "history rows since the snapshot, sync state and catch-up position: copied last"),
]
SKIP = {
    "timeline.db": "derived: `timeline --procs 12` (about 61 min); the site does not read it",
    "brackets.db": "derived: `brackets --procs 12` (about 27 min)",
    "verdicts.db": "derived: `verdicts` (about 7 min)",
    "universe.db": "leaderboard walk, 43 min to redo; only needed to download every history again",
    "history_full.rar": "a manual backup of history_full.db",
    "timeline_v1.db": "old version, no code reads it",
    "strategy_v1.db": "old version, no code reads it",
    "walkforward.before-weights.db": "old version, no code reads it",
    "walkforward_exits.db": "one-off research output, no code reads it",
    "history/": "28 Nov CSV export, no code reads it",
    "proxy.txt": "SECRET: copy by hand",
    "tracker.log": "old log",
    "tracker.until-2026-11-27.log": "old log",
    "tracker.err.log": "old log",
}
DROP_INDEXES = {"history_delta.db": ["delta_ts"]}  # recreated by Delta() on first open (CREATE INDEX IF NOT EXISTS)

PACK_SCHEMA = """
CREATE TABLE hist (
    wallet TEXT PRIMARY KEY, fetched_at INTEGER NOT NULL, first_ts INTEGER, last_ts INTEGER, rows INTEGER NOT NULL,
    capped INTEGER NOT NULL, counts TEXT NOT NULL,
    data BLOB NOT NULL,      -- zstd of  [ids] + the original JSON from ',"r":' on  (empty when the original was empty)
    error TEXT, skipped TEXT
);
CREATE TABLE markets (id INTEGER PRIMARY KEY, condition_id TEXT NOT NULL, title TEXT, slug TEXT, event_slug TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _zstd():
    from compression import zstd  # Python 3.14+

    return zstd


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=60)


# ---------------------------------------------------------------- one history blob


def pack_blob(blob: bytes, ids: dict, zc) -> bytes:
    """zlib JSON {"cids":[...],"r":[...]} -> zstd of '[i,j,...]' + ',"r":[...]}'. A market id missing from `ids` is
    kept as its string inside the list, so nothing is ever lost."""
    if not blob:
        return b""
    s = zlib.decompress(blob)
    cut = s.index(b'],"r":')
    cids = json.loads(s[8:cut + 1])  # s starts with {"cids":
    head = json.dumps([ids.get(c, c) for c in cids], separators=(",", ":")).encode()
    return zc.compress(head + s[cut + 1:], mode=zc.FLUSH_FRAME)


def unpack_blob(data: bytes, cid_of) -> bytes:
    """The inverse of pack_blob: the original zlib JSON (same JSON text; zlib level 6 as History.save)."""
    if not data:
        return b""
    zstd = _zstd()
    s = zstd.decompress(data)
    cut = s.index(b'],"r":')
    ids = json.loads(s[:cut + 1])
    cids = [cid_of(i) if isinstance(i, int) else i for i in ids]
    return zlib.compress(b'{"cids":' + json.dumps(cids, separators=(",", ":")).encode() + s[cut + 1:], 6)


# ---------------------------------------------------------------- export: histories

_IDS: dict = {}
_SRC: Path | None = None


def _init_pack(src: str) -> None:
    global _IDS, _SRC
    _SRC = Path(src)
    c = _ro(_SRC)
    _IDS = {cid: rid for rid, cid in c.execute("SELECT rowid, condition_id FROM market_meta")}
    c.close()


def _pack_range(r: tuple) -> list:
    zstd = _zstd()
    lo, hi = r
    zc = zstd.ZstdCompressor(level=LEVEL)
    c = _ro(_SRC)
    out = []
    for row in c.execute("SELECT wallet, fetched_at, first_ts, last_ts, rows, capped, counts, data, error, skipped FROM hist "
                         "WHERE rowid >= ? AND rowid < ?", (lo, hi)):
        out.append((*row[:7], pack_blob(row[7], _IDS, zc), row[8], row[9]))
    c.close()
    return out


def export_histories(src: Path, dest: Path, procs: int = 12, log=print, chunk: int = 2000) -> dict:
    """history_full.db -> dest (an uncompressed SQLite file; the caller compresses it)."""
    from multiprocessing import Pool

    c = _ro(src)
    mx = c.execute("SELECT MAX(rowid) FROM hist").fetchone()[0] or 0
    n_hist = c.execute("SELECT COUNT(*) FROM hist").fetchone()[0]
    out = sqlite3.connect(dest)
    out.executescript(PACK_SCHEMA)
    out.execute("PRAGMA journal_mode=OFF")
    out.execute("PRAGMA synchronous=OFF")
    with out:
        out.executemany("INSERT INTO markets VALUES (?,?,?,?,?)",
                        c.execute("SELECT rowid, condition_id, title, slug, event_slug FROM market_meta"))
    c.close()
    stats = {"wallets": 0, "rows": 0, "in_bytes": 0, "out_bytes": 0, "loose_ids": 0}
    t0 = last = time.time()
    ranges = [(lo, lo + chunk) for lo in range(0, mx + 1, chunk)]
    with Pool(procs, initializer=_init_pack, initargs=(str(src),)) as pool:
        for batch in pool.imap_unordered(_pack_range, ranges):
            with out:
                out.executemany("INSERT INTO hist VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
            stats["wallets"] += len(batch)
            stats["rows"] += sum(b[4] for b in batch)
            stats["out_bytes"] += sum(len(b[7]) for b in batch)
            if time.time() - last > 60:
                last = time.time()
                log(f"export | histories {stats['wallets']:,} of {n_hist:,} wallets, {stats['out_bytes'] / 1e9:.2f} GB so far, "
                    f"{stats['wallets'] / (time.time() - t0) * 60:,.0f}/min")
    with out:
        out.execute("INSERT INTO meta VALUES ('format', 'wallet_tracker history pack v1')")
        out.execute("INSERT INTO meta VALUES ('source_wallets', ?)", (str(n_hist),))
    out.close()
    if stats["wallets"] != n_hist:
        raise RuntimeError(f"packed {stats['wallets']:,} wallets but history_full.db has {n_hist:,}")
    stats["seconds"] = round(time.time() - t0)
    return stats


def verify_pack(src: Path, pack: Path, sample: int = 3000) -> dict:
    """Decode a random sample from the pack and compare it with history_full.db row by row (decode_rows)."""
    import random

    from .history.universe import decode_rows

    a, b = _ro(src), _ro(pack)
    cid = dict(b.execute("SELECT id, condition_id FROM markets"))
    mx = a.execute("SELECT MAX(rowid) FROM hist").fetchone()[0]
    rng = random.Random(1203)
    wallets = [w for (w,) in (a.execute("SELECT wallet FROM hist WHERE rowid=?", (rng.randint(1, mx),)).fetchone() or (None,)
                              for _ in range(sample)) if w]
    biggest = [w for (w,) in a.execute("SELECT wallet FROM hist ORDER BY rows DESC LIMIT 20")]
    bad, rows = [], 0
    for w in dict.fromkeys(wallets + biggest):
        x = a.execute("SELECT fetched_at, first_ts, last_ts, rows, capped, counts, data, error, skipped FROM hist WHERE wallet=?", (w,)).fetchone()
        y = b.execute("SELECT fetched_at, first_ts, last_ts, rows, capped, counts, data, error, skipped FROM hist WHERE wallet=?", (w,)).fetchone()
        if y is None or x[:6] != y[:6] or x[7:] != y[7:]:
            bad.append(w)
            continue
        ra = decode_rows(x[6]) if x[6] else []
        rb = decode_rows(unpack_blob(y[6], cid.__getitem__)) if y[6] else []
        rows += len(ra)
        if ra != rb:
            bad.append(w)
    a.close()
    b.close()
    return {"wallets": len(set(wallets + biggest)), "rows": rows, "mismatched": bad}


# ---------------------------------------------------------------- export: whole files


def _compress_file(src: Path, dest: Path, level: int = FILE_LEVEL) -> None:
    zstd = _zstd()
    with open(src, "rb") as f, zstd.open(dest, "wb", level=level) as g:
        shutil.copyfileobj(f, g, 16 << 20)


def _decompress_file(src: Path, dest: Path) -> None:
    zstd = _zstd()
    with zstd.open(src, "rb") as f, open(dest, "wb") as g:
        shutil.copyfileobj(f, g, 16 << 20)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(16 << 20), b""):
            h.update(block)
    return h.hexdigest()


def snapshot_db(src: Path, tmp: Path, drop_indexes=()) -> dict:
    """A consistent copy of a live SQLite file (VACUUM INTO: the source is only read), minus rebuildable indexes."""
    if tmp.exists():
        tmp.unlink()
    c = _ro(src)
    c.execute("VACUUM INTO ?", (str(tmp),))
    c.close()
    counts = {}
    t = sqlite3.connect(tmp)
    if drop_indexes:
        for ix in drop_indexes:
            t.execute(f"DROP INDEX IF EXISTS {ix}")
        t.commit()
        t.execute("VACUUM")
    for (name,) in t.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        counts[name] = t.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    t.close()
    return counts


def export(data_dir: Path, out: Path, procs: int = 12, log=print, skip_histories: bool = False) -> dict:
    """Write the bundle (see the module docstring). Reads data_dir only."""
    data_dir, out = Path(data_dir), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "tmp"
    tmp.mkdir(exist_ok=True)
    man = {"made_at": int(time.time()), "made_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
           "source": str(data_dir), "files": {}, "skipped": {}}
    t0 = time.time()
    for name, why in COPY:
        src = data_dir / name
        if not src.exists():
            man["skipped"][name] = "not present"
            continue
        t = time.time()
        if name.endswith(".json"):
            shutil.copy2(src, out / name)
            man["files"][name] = {"what": why, "bytes": src.stat().st_size, "sha256": _sha(out / name), "stored_as": name}
        else:
            snap = tmp / name
            counts = snapshot_db(src, snap, DROP_INDEXES.get(name, ()))
            size = snap.stat().st_size
            sha = _sha(snap)
            _compress_file(snap, out / f"{name}.zst")
            snap.unlink()
            man["files"][name] = {"what": why, "source_bytes": src.stat().st_size, "bytes": size, "sha256": sha,
                                  "stored_as": f"{name}.zst", "stored_bytes": (out / f"{name}.zst").stat().st_size,
                                  "tables": counts, "dropped_indexes": DROP_INDEXES.get(name, [])}
        log(f"export | {name}: {man['files'][name].get('stored_bytes', man['files'][name]['bytes']) / 1e6:,.1f} MB in {time.time() - t:,.0f} s")
    if not skip_histories:
        t = time.time()
        pack = tmp / PACK
        if pack.exists():
            pack.unlink()
        st = export_histories(data_dir / "history_full.db", pack, procs=procs, log=log)
        log(f"export | histories packed: {st}")
        v = verify_pack(data_dir / "history_full.db", pack)
        log(f"export | check: {v['wallets']:,} wallets, {v['rows']:,} rows decoded and compared, {len(v['mismatched'])} mismatched")
        if v["mismatched"]:
            raise RuntimeError(f"pack check failed for {v['mismatched'][:5]}")
        size, sha = pack.stat().st_size, _sha(pack)
        _compress_file(pack, out / f"{PACK}.zst", level=3)  # the blobs are compressed already; this packs the market table
        pack.unlink()
        man["files"]["history_full.db"] = {
            "what": "every wallet's downloaded history, repacked (restore rebuilds history_full.db)",
            "source_bytes": (data_dir / "history_full.db").stat().st_size, "bytes": size, "sha256": sha,
            "stored_as": f"{PACK}.zst", "stored_bytes": (out / f"{PACK}.zst").stat().st_size,
            "wallets": st["wallets"], "rows": st["rows"], "check": {k: v[k] for k in ("wallets", "rows")}, "seconds": round(time.time() - t)}
    for p in sorted(data_dir.iterdir()):
        n = p.name + ("/" if p.is_dir() else "")
        if p.name in dict(COPY) or p.name == "history_full.db" or p.name.endswith(("-wal", "-shm", ".lock")):
            continue
        man["skipped"][n] = SKIP.get(n, SKIP.get(p.name, "not needed by any service"))
    man["seconds"] = round(time.time() - t0)
    man["stored_bytes"] = sum(f.stat().st_size for f in out.iterdir() if f.is_file())
    (out / "manifest.json").write_text(json.dumps(man, indent=1))
    (out / "RESTORE.md").write_text(RESTORE_MD)
    shutil.rmtree(tmp, ignore_errors=True)
    log(f"export | done: {man['stored_bytes'] / 1e9:.2f} GB in {out}, {man['seconds'] / 60:.0f} min")
    return man


# ---------------------------------------------------------------- restore


_CID: dict = {}
_PACK: Path | None = None


def _init_unpack(pack: str) -> None:
    global _CID, _PACK
    _PACK = Path(pack)
    c = _ro(_PACK)
    _CID = dict(c.execute("SELECT id, condition_id FROM markets"))
    c.close()


def _unpack_range(r: tuple) -> list:
    lo, hi = r
    c = _ro(_PACK)
    out = [(*x[:7], unpack_blob(x[7], _CID.__getitem__), x[8], x[9]) for x in
           c.execute("SELECT wallet, fetched_at, first_ts, last_ts, rows, capped, counts, data, error, skipped FROM hist "
                     "WHERE rowid >= ? AND rowid < ?", (lo, hi)).fetchall()]
    c.close()
    return out


def restore(bundle: Path, data_dir: Path, procs: int = 12, log=print) -> dict:
    """Rebuild data_dir from a bundle. Refuses to overwrite any existing file."""
    from multiprocessing import Pool

    from .history.universe import HIST_SCHEMA

    bundle, data_dir = Path(bundle), Path(data_dir)
    man = json.loads((bundle / "manifest.json").read_text())
    data_dir.mkdir(parents=True, exist_ok=True)
    clash = [n for n in man["files"] if (data_dir / n).exists()]
    if clash:
        raise SystemExit(f"restore | refusing to overwrite existing files in {data_dir}: {', '.join(clash)}")
    t0 = time.time()
    for name, f in man["files"].items():
        if name == "history_full.db":
            continue
        src = bundle / f["stored_as"]
        if f["stored_as"].endswith(".zst"):
            _decompress_file(src, data_dir / name)
        else:
            shutil.copy2(src, data_dir / name)
        if _sha(data_dir / name) != f["sha256"]:
            raise SystemExit(f"restore | {name}: checksum differs from the manifest")
        log(f"restore | {name} ok")
    if "history_full.db" in man["files"]:
        f = man["files"]["history_full.db"]
        tmp = data_dir / (PACK + ".tmp")
        _decompress_file(bundle / f["stored_as"], tmp)
        if _sha(tmp) != f["sha256"]:
            raise SystemExit("restore | history pack: checksum differs from the manifest")
        p = _ro(tmp)
        mx = p.execute("SELECT MAX(rowid) FROM hist").fetchone()[0] or 0
        markets = p.execute("SELECT condition_id, title, slug, event_slug FROM markets ORDER BY id").fetchall()
        p.close()
        dest = sqlite3.connect(data_dir / "history_full.db")
        dest.executescript(HIST_SCHEMA)
        dest.execute("PRAGMA journal_mode=WAL")
        with dest:
            dest.executemany("INSERT INTO market_meta VALUES (?,?,?,?)", markets)
        del markets
        n = rows = 0
        with Pool(procs, initializer=_init_unpack, initargs=(str(tmp),)) as pool:
            for batch in pool.imap(_unpack_range, [(lo, lo + 2000) for lo in range(0, mx + 1, 2000)]):
                with dest:
                    dest.executemany("INSERT INTO hist VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                n += len(batch)
                rows += sum(b[4] for b in batch)
        dest.close()
        tmp.unlink()
        if n != f["wallets"] or rows != f["rows"]:
            raise SystemExit(f"restore | history_full.db: {n:,} wallets / {rows:,} rows, the manifest says {f['wallets']:,} / {f['rows']:,}")
        log(f"restore | history_full.db ok: {n:,} wallets, {rows:,} rows")
    log(f"restore | done in {(time.time() - t0) / 60:.0f} min. Next: copy proxy.txt and .env by hand, then see RESTORE.md")
    return {"seconds": round(time.time() - t0)}


RESTORE_MD = """# Restoring the Wallet Tracker on a new server

1. Install Python 3.14+ (its built-in zstd is used), Node 20+, and the project's code at the same git version.
   `pip install -e .` (or the project's requirements), then `cd web && npm install && npm run build`.
2. Copy this bundle folder to the new server.
3. `python -m wallet_tracker restore --from <bundle folder>` writes `data/`. It refuses to overwrite existing files and
   checks every file against `manifest.json`.
4. Copy by hand (they are secrets and are never in the bundle): `data/proxy.txt` and `.env`.
5. Rebuild the derived tables. They can run while the services run, but they compete for CPU:
   `python -m wallet_tracker brackets --procs 12`  (about 27 min)
   `python -m wallet_tracker verdicts`             (about 7 min)
   `python -m wallet_tracker timeline --procs 12`  (about 61 min; only research reads it)
6. `python -m wallet_tracker start` (or start.cmd). Sync continues each wallet from its `synced_to`, the catch-up pass
   continues from its position, and the first refresh round recalculates every wallet that changed since the export.
7. Check the Status page after the first daily checks.

`manifest.json` lists every file with its size, checksum and row counts, and every file left out with the reason.
"""
