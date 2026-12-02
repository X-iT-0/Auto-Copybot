"""Command line: python -m wallet_tracker <command>. The everyday set is `start` (see README, "Run it").

    start    [--pipeline] [--no-model]             everything below in one terminal: up, live and 4 m0112 shards
    up       [--port 8780]                         tracker + web UI in one process
    live     [--port 8781]                         live engine + the three paper bots (+ web UI)
    m0112    --shard I/N [--workers 8] [--port 0]  COPY-M0112 model job beside the tracker (one process per shard)
    run      [--seed] [--workers N]                tracker only;  serve [--port 8780]: web UI and API only
    list     [--limit N]                           top wallets by PnL, in the terminal
    copy     <wallet> ... [--json]                 the 33 copy checks for a wallet, run now
    bot      --kill | --unkill                     paper bots' kill switch
    account  [--reset]                             the web UI's sign-in account (--reset: forgotten password)
    universe [--history]                           plan v2 stage 0: every wallet that ever traded, their whole histories
    timeline [--procs 6]                           plan v2 stage 1: timelines and current phase
    strategy [--procs 8]                           plan v2 stage 2: strategy profile of the stage-1 candidates
    resolutions [--procs 12]                       market resolutions from every loaded wallet's redeems
    brackets [--procs 12]                          per-wallet stats by bet size x price, 1d..all
    verdicts [--procs 12]                          copy / reduce / skip per wallet and band (after brackets)
    stage4 [--procs 12]                            copy replay of the shortlist at $1,000 per wallet -> stage4.db
    walkforward [--procs 12] [--limit N]           pick wallets on past dates by evidence, copy 14 days -> walkforward.db
    candidates [--procs 12]                        copy / observe list judged on evidence today, any age -> candidates.db
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .paths import DEFAULT_DB
from .polymarket.client import Client
from .tracker.engine import Tracker
from .tracker.store import Store


def cmd_run(args: argparse.Namespace) -> int:
    store = Store(args.db)
    t = Tracker(store, workers=args.workers, poll_seconds=args.poll)
    if args.seed:
        print(f"seeded {t.seed_leaderboards():,} wallets from the PnL leaderboards", flush=True)
    print(f"tracking: db {args.db}, {args.workers} workers, feed every {args.poll}s" + (f", for {args.duration}s" if args.duration else ", Ctrl+C to stop"), flush=True)
    s = t.run(duration=args.duration, report_every=args.report)
    print(json.dumps(s, indent=1))
    store.close()
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """Top wallets by realized PnL among those with metrics."""
    store = Store(args.db)
    print(json.dumps(store.counts(), indent=1))
    rows = store.db.execute("SELECT * FROM wallets WHERE metrics_at IS NOT NULL ORDER BY total_pnl DESC LIMIT ?", (args.limit,)).fetchall()
    for r in rows:
        print(f"{r['wallet']}  age {r['age_days'] or 0:.0f} d  pnl ${r['total_pnl']:,.0f}  win {r['win_rate'] or 0:.0%}  dd ${r['max_drawdown']:,.0f}  "
              f"vol ${r['volume_usdc'] or 0:,.0f}  markets {r['market_count']}  cash ${r['cash'] or 0:,.0f}  {r['categories'].strip(',')}")
    store.close()
    return 0


def cmd_copy(args: argparse.Namespace) -> int:
    """Run the copy-trading check now for the given wallets, with the settings saved in the dashboard."""
    from .copycheck.replay import MarketCache, check_wallet

    sys.stdout.reconfigure(encoding="utf-8")  # the checklist uses ≥, ¢ and ×
    store = Store(args.db)
    s, client, markets = store.copy_settings(), Client(), MarketCache(store)
    for w in args.wallets:
        rep = check_wallet(client, w.lower(), markets, s)
        if args.json:
            print(json.dumps(rep, indent=1, default=str))
            continue
        sm = rep["summary"]
        print()
        print(f"{w}  ratio 1:{s['ratio']:g}  min ${s['min_order']:g}  slippage {s['slippage'] * 100:g}c  bankroll ${s['bankroll']:,.0f}")
        print(f"  {'TARGET' if sm['failed'] == 0 else 'not a target'}: {sm['failed']} of {sm['total']} checks failed, {sm['na']} n/a")
        for c in rep["checks"]:
            mark = "pass" if c["passed"] else "n/a " if c["passed"] is None else "FAIL"
            print(f"  {mark}  {c['group']:<13} {c['label']:<62} {c['shown']:>30}   {c['rule']}")
    store.close()
    return 0


def _check_ui() -> None:
    from .paths import WEB_DIST

    if not (WEB_DIST / "index.html").exists():
        print("note: the web UI is not built, so only the API is served. Build it with: cd web && npm install && npm run build", flush=True)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server.app import create_app

    _check_ui()
    print(f"Wallet Tracker UI on http://{args.host}:{args.port}  (db {args.db})", flush=True)
    uvicorn.run(create_app(args.db), host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_up(args: argparse.Namespace) -> int:
    """Tracker and web UI in one process: the everyday command."""
    import threading

    import uvicorn

    from .server.app import create_app

    _check_ui()
    store = Store(args.db)
    t = Tracker(store, workers=args.workers, poll_seconds=args.poll)
    if store.counts()["total"] == 0:
        print(f"empty database: seeded {t.seed_leaderboards():,} wallets from the PnL leaderboards", flush=True)
    server = uvicorn.Server(uvicorn.Config(create_app(args.db), host=args.host, port=args.port, log_level="warning"))
    threading.Thread(target=server.run, name="web", daemon=True).start()
    print(f"Wallet Tracker on http://{args.host}:{args.port}  |  db {args.db}  |  Ctrl+C to stop", flush=True)
    s = t.run(duration=args.duration, report_every=args.report)
    server.should_exit = True
    print(json.dumps(s, indent=1))
    store.close()
    return 0


def cmd_m0112(args: argparse.Namespace) -> int:
    """COPY-M0112 job beside a running tracker: loads fills, learns weights, scores; serves the UI on its own port."""
    import threading

    from .model.job import Job, ModelStore

    sys.stdout.reconfigure(encoding="utf-8")
    store = ModelStore(args.db.parent / "m0112.db", args.db)
    shard, shards = (int(x) for x in args.shard.split("/"))
    job = Job(store, workers=args.workers, shard=shard, shards=shards)
    if args.rebuild:
        from .model.job import rebuild

        rebuild(store, args.rebuild)
        return 0
    if args.train:
        print("trained" if job.maybe_train(force=True) else "not enough labelled snapshots yet", flush=True)
        return 0
    server = None
    if args.port:
        import uvicorn

        from .server.app import create_app

        _check_ui()
        server = uvicorn.Server(uvicorn.Config(create_app(args.db), host=args.host, port=args.port, log_level="warning"))
        threading.Thread(target=server.run, name="web", daemon=True).start()
        print(f"COPY-M0112 job, UI on http://{args.host}:{args.port}/m0112  |  {args.workers} workers  |  Ctrl+C to stop", flush=True)
    try:
        job.run(duration=args.duration)
    except KeyboardInterrupt:
        job.stop.set()
    if server:
        server.should_exit = True
    store.close()
    return 0


def cmd_live(args: argparse.Namespace) -> int:
    """Live, read-only view of the COPY-M0112 target wallets (stage 2), with the web UI."""
    import uvicorn

    from .bots.live import Live
    from .server.app import create_app

    _check_ui()
    from .bots.paper import NAMES, PaperBot

    live = Live(args.db.parent)
    live.refresh_targets()
    live.bots = {n: PaperBot(live, args.db.parent, n) for n in NAMES}
    for b in live.bots.values():
        b.start()
    live.start()
    print(f"COPY-M0112 live view on http://{args.host}:{args.port}/live  |  Ctrl+C to stop", flush=True)
    uvicorn.run(create_app(args.db, live=live), host=args.host, port=args.port, log_level="warning")
    live.stop.set()
    return 0


def cmd_bot(args: argparse.Namespace) -> int:
    """Kill switch for the paper bot from the command line (the bot itself runs in `live`)."""
    from .bots.paper import set_kill

    set_kill(args.db.parent, args.kill)
    print(f"kill switch {'ON: the bot places no new orders' if args.kill else 'off'}")
    return 0


def cmd_account(args: argparse.Namespace) -> int:
    from .server.auth import AuthStore

    store = AuthStore(args.db.parent / "auth.db")
    try:
        if args.reset:
            n = store.delete_all()
            print(f"deleted {n} account(s) and every session: open the web UI to create a new one", flush=True)
        else:
            row = store.db.execute("SELECT email, name, created_at FROM users ORDER BY id LIMIT 1").fetchone()
            print(f"account: {row['name']} <{row['email']}>" if row else "no account yet: open the web UI to create one", flush=True)
    finally:
        store.close()
    return 0


def cmd_universe(args: argparse.Namespace) -> int:
    """Stage 0 of plan v2: list every wallet that has ever traded, from the all-time leaderboard (resumable)."""
    from .history.universe import History, Universe, load_histories, queue, walk
    from .polymarket.client import LIMITS, RateLimiter

    uni = Universe(args.db.parent / "universe.db")
    if args.status:
        import sqlite3

        hist = History(args.db.parent / "history_full.db")
        print("universe |", uni.counts())
        print("history  |", hist.counts())
        done = {w for (w,) in hist.db.execute("SELECT wallet FROM hist")}
        for lo, hi in ((1e6, 1e15), (1e5, 1e6), (1e4, 1e5), (1e3, 1e4), (0, 1e3)):
            ws = [w for (w,) in uni.db.execute("SELECT wallet FROM board WHERE board='all:VOLUME' AND volume>=? AND volume<?", (lo, hi))]
            n = sum(1 for w in ws if w in done)
            print(f"  volume ${lo:>11,.0f}+: {n:>9,} of {len(ws):>9,} handled ({n / max(len(ws), 1):.1%})")
        return 0
    if args.history:
        hist = History(args.db.parent / "history_full.db")
        client = Client(RateLimiter({**LIMITS, "activity": args.rate, "_all": max(LIMITS["_all"], args.rate)}))
        import sqlite3

        tr = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        extra = [r[0] for r in tr.execute("SELECT wallet FROM wallets")]
        tr.close()
        todo = queue(uni, extra, hist.done(), args.min_volume)
        i, k = (int(x) for x in args.shard.split("/"))
        if k > 1:  # Python uses one core per process: run k processes, each takes the wallets whose address hashes to i
            todo = [w for w in todo if int(w[2:10] or "0", 16) % k == i]
        print(f"history | shard {i}/{k}: {len(todo):,} wallets to load (biggest volume first), {args.threads} threads, at most {args.rate} calls / 10 s", flush=True)
        stats = load_histories(hist, client, todo, threads=args.threads)
        print("history |", stats, hist.counts(), flush=True)
        return 0
    client = Client()
    for sort_by in args.boards:
        r = walk(uni, client, "all", sort_by, restart=args.restart, max_pages=args.max_pages)
        print(f"universe | {r['board']}: {r['status']}, {r.get('rows', 0):,} rows in {r.get('pages', 0):,} pages", flush=True)
    print("universe |", uni.counts(), flush=True)
    return 0


def cmd_timeline(args: argparse.Namespace) -> int:
    """Stage 1 of plan v2: each loaded wallet's timeline, indicators, trends and current phase -> timeline.db."""
    from .history.timeline import run

    run(args.db.parent, procs=args.procs, limit=args.limit, full=args.full)
    return 0


def cmd_resolutions(args: argparse.Namespace) -> int:
    """Market resolutions read from the REDEEM rows of every loaded history -> resolutions.db (read by timeline and strategy)."""
    from .history.resolutions import run

    run(args.db.parent, procs=args.procs)
    return 0


def cmd_brackets(args: argparse.Namespace) -> int:
    """Per-wallet statistics by bet size and price band for 1, 3, 7, 14, 30, 60, 90 days and all time -> brackets.db."""
    from .history.brackets import run

    run(args.db.parent, procs=args.procs, limit=args.limit, full=args.full)
    return 0


def cmd_verdicts(args: argparse.Namespace) -> int:
    """Copy verdict per wallet and bet size x price band (copy / reduce / skip) from brackets.db -> verdicts.db."""
    from .history.verdicts import run

    run(args.db.parent, procs=args.procs)
    return 0


def cmd_stage4(args: argparse.Namespace) -> int:
    """Stage 4 of plan v2: replay copying the shortlist at $1,000 per wallet, ratio chosen on the earlier 60 days -> stage4.db."""
    from .copycheck.stage4 import run

    run(args.db.parent, procs=args.procs)
    return 0


def cmd_walkforward(args: argparse.Namespace) -> int:
    """Walk-forward test: wallets picked every 7 days over the last 90 on what was known then, copied for 14 days -> walkforward.db."""
    from .copycheck.walkforward import run

    run(args.db.parent, procs=args.procs, limit=args.limit)
    return 0


def cmd_candidates(args: argparse.Namespace) -> int:
    """The copy and observe lists, every recently active wallet judged on its evidence today, whatever its age -> candidates.db."""
    from .copycheck.walkforward import candidates

    candidates(args.db.parent, procs=args.procs)
    return 0


def cmd_strategy(args: argparse.Namespace) -> int:
    """Stage 2 of plan v2: strategy profile (hedge, martingale, all-in, specialist...) of the stage-1 candidates -> strategy.db."""
    from .history.strategy import run

    run(args.db.parent, procs=args.procs, limit=args.limit)
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    from .launcher import start

    return start(args.db, shards=args.shards, workers=args.workers, up_port=args.up_port, live_port=args.live_port,
                 pipeline=args.pipeline, no_model=args.no_model)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m wallet_tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("start", help="every service in one terminal: up, live and the m0112 shards (Ctrl+C stops all)")
    st.add_argument("--db", type=Path, default=DEFAULT_DB)
    st.add_argument("--shards", type=int, default=4, help="m0112 processes")
    st.add_argument("--workers", type=int, default=8, help="m0112 workers per process")
    st.add_argument("--up-port", type=int, default=8780)
    st.add_argument("--live-port", type=int, default=8781)
    st.add_argument("--no-model", action="store_true", help="skip the m0112 job")
    st.add_argument("--pipeline", action="store_true", help="also run the plan v2 analysis stages once, in order")
    st.set_defaults(func=cmd_start)
    r = sub.add_parser("run", help="run the live tracker")
    r.add_argument("--db", type=Path, default=DEFAULT_DB)
    r.add_argument("--workers", type=int, default=32)
    r.add_argument("--poll", type=float, default=5.0, help="seconds between feed polls")
    r.add_argument("--duration", type=float, help="stop after this many seconds")
    r.add_argument("--report", type=float, default=30.0, help="seconds between status lines")
    r.add_argument("--seed", action="store_true", help="also queue wallets from the PnL leaderboards")
    r.set_defaults(func=cmd_run)
    cp = sub.add_parser("copy", help="copy-trading checklist for wallets, run now")
    cp.add_argument("wallets", nargs="+")
    cp.add_argument("--db", type=Path, default=DEFAULT_DB)
    cp.add_argument("--json", action="store_true")
    cp.set_defaults(func=cmd_copy)

    up = sub.add_parser("up", help="tracker and web UI together (seeds an empty database)")
    up.add_argument("--db", type=Path, default=DEFAULT_DB)
    up.add_argument("--host", default="127.0.0.1")
    up.add_argument("--port", type=int, default=8780)
    up.add_argument("--workers", type=int, default=32)
    up.add_argument("--poll", type=float, default=5.0, help="seconds between feed polls")
    up.add_argument("--duration", type=float, help="stop after this many seconds")
    up.add_argument("--report", type=float, default=30.0, help="seconds between status lines")
    up.set_defaults(func=cmd_up)
    sv = sub.add_parser("serve", help="serve the API and web UI")
    sv.add_argument("--db", type=Path, default=DEFAULT_DB)
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8780)
    sv.set_defaults(func=cmd_serve)
    ls = sub.add_parser("list", help="show the top wallets by realized PnL")
    ls.add_argument("--db", type=Path, default=DEFAULT_DB)
    ls.add_argument("--limit", type=int, default=30)
    ls.set_defaults(func=cmd_list)
    m = sub.add_parser("m0112", help="COPY-M0112 model job (runs beside the tracker)")
    m.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; the model keeps m0112.db next to it")
    m.add_argument("--host", default="127.0.0.1")
    m.add_argument("--port", type=int, default=8781, help="web UI port, 0 for none")
    m.add_argument("--workers", type=int, default=6)
    m.add_argument("--duration", type=float, help="stop after this many seconds")
    m.add_argument("--train", action="store_true", help="train once now and exit")
    m.add_argument("--rebuild", type=int, metavar="PROCS", help="rebuild every snapshot under the current key in PROCS processes, train, score, exit (job stopped)")
    m.add_argument("--shard", default="0/1", help="i/k: this process takes the wallets hashing to i of k (start k of them; 0 trains and serves)")
    m.set_defaults(func=cmd_m0112)
    lv = sub.add_parser("live", help="live view of the COPY-M0112 target wallets, with the web UI (stage 2, no orders)")
    lv.add_argument("--db", type=Path, default=DEFAULT_DB)
    lv.add_argument("--host", default="127.0.0.1")
    lv.add_argument("--port", type=int, default=8781)
    lv.set_defaults(func=cmd_live)
    un = sub.add_parser("universe", help="plan v2 stage 0: every wallet that ever traded, from the all-time leaderboard")
    un.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; universe.db is kept next to it")
    un.add_argument("--boards", nargs="+", default=["VOLUME", "PNL"], choices=["VOLUME", "PNL"])
    un.add_argument("--max-pages", type=int, help="stop each walk after this many pages (it resumes next time)")
    un.add_argument("--restart", action="store_true", help="walk from the first page again")
    un.add_argument("--status", action="store_true", help="show how far discovery and the history load have got")
    un.add_argument("--history", action="store_true", help="load every listed wallet's whole history into history_full.db (resumable)")
    un.add_argument("--threads", type=int, default=8)
    un.add_argument("--rate", type=int, default=250, help="activity calls per 10 s for this process")
    un.add_argument("--min-volume", type=float, default=0.0, help="only wallets with at least this all-time volume")
    un.add_argument("--shard", default="0/1", help="i/k: this process loads the wallets hashing to i of k (start k of them, splitting --rate)")
    un.set_defaults(func=cmd_universe)
    tl = sub.add_parser("timeline", help="plan v2 stage 1: timelines and current phase of the loaded wallets")
    tl.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; timeline.db is kept next to it")
    tl.add_argument("--procs", type=int, default=6)
    tl.add_argument("--limit", type=int, help="build at most this many wallets")
    tl.add_argument("--full", action="store_true", help="recalculate every wallet, not only new or changed histories")
    tl.set_defaults(func=cmd_timeline)
    sg = sub.add_parser("strategy", help="plan v2 stage 2: strategy profile of the stage-1 candidates")
    sg.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; strategy.db is kept next to it")
    sg.add_argument("--procs", type=int, default=8)
    sg.add_argument("--limit", type=int, help="profile at most this many wallets")
    sg.set_defaults(func=cmd_strategy)
    rs = sub.add_parser("resolutions", help="market resolutions from every loaded wallet's redeems")
    rs.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; resolutions.db is kept next to it")
    rs.add_argument("--procs", type=int, default=12)
    rs.set_defaults(func=cmd_resolutions)
    bk = sub.add_parser("brackets", help="per-wallet stats by bet size and price band, 1 day to all time")
    bk.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; brackets.db is kept next to it")
    bk.add_argument("--procs", type=int, default=12)
    bk.add_argument("--limit", type=int, help="build at most this many wallets")
    bk.add_argument("--full", action="store_true", help="recalculate every wallet, not only new or changed histories")
    bk.set_defaults(func=cmd_brackets)
    vd = sub.add_parser("verdicts", help="copy / reduce / skip per wallet and bet size x price band")
    vd.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; verdicts.db is kept next to it")
    vd.add_argument("--procs", type=int, default=12)
    vd.set_defaults(func=cmd_verdicts)
    s4 = sub.add_parser("stage4", help="copy replay of the shortlist at $1,000 per wallet")
    s4.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; stage4.db is kept next to it")
    s4.add_argument("--procs", type=int, default=12)
    s4.set_defaults(func=cmd_stage4)
    wfp = sub.add_parser("walkforward", help="pick wallets on past dates by evidence (any age), copy each for 14 days")
    wfp.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; walkforward.db is kept next to it")
    wfp.add_argument("--procs", type=int, default=12)
    wfp.add_argument("--limit", type=int, help="test at most this many wallets")
    wfp.set_defaults(func=cmd_walkforward)
    cd = sub.add_parser("candidates", help="copy / observe list judged on evidence today, any age")
    cd.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; candidates.db is kept next to it")
    cd.add_argument("--procs", type=int, default=12)
    cd.set_defaults(func=cmd_candidates)
    bt = sub.add_parser("bot", help="paper bot kill switch (the bot runs inside `live`)")
    bt.add_argument("--db", type=Path, default=DEFAULT_DB)
    g = bt.add_mutually_exclusive_group(required=True)
    g.add_argument("--kill", action="store_true", help="stop all new orders")
    g.add_argument("--unkill", dest="kill", action="store_false", help="allow orders again")
    bt.set_defaults(func=cmd_bot)
    ac = sub.add_parser("account", help="the web UI's sign-in account (data/auth.db)")
    ac.add_argument("--db", type=Path, default=DEFAULT_DB)
    ac.add_argument("--reset", action="store_true", help="delete the account (forgotten password); the next visit to the UI creates a new one")
    ac.set_defaults(func=cmd_account)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
