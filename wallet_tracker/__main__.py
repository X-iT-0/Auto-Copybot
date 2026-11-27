"""Command line.

    python -m wallet_tracker up    [--port 8780] [--duration S]           tracker + web UI in one process
    python -m wallet_tracker run   [--seed] [--duration S] [--workers N]   live tracker (Ctrl+C to stop)
    python -m wallet_tracker serve [--port 8780]                          API + web UI
    python -m wallet_tracker list  [--limit N]                             top wallets by PnL
    python -m wallet_tracker copy  <wallet> ... [--json]                   copy-trading checklist, run now
    python -m wallet_tracker score <wallet> ... [--full] [--json]          score wallets once
    python -m wallet_tracker m0112 [--port 8781] [--workers 6]           COPY-M0112 model job (+ web UI), beside the tracker
    python -m wallet_tracker live  [--port 8781]                         live view of the target wallets, paper bot (+ web UI)
    python -m wallet_tracker bot --kill | --unkill                       paper bot kill switch
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

from .api import Client
from .history import load_and_score
from .rules import RULE_LABELS
from .store import Store
from .tracker import Tracker


def cmd_score(args: argparse.Namespace) -> int:
    client = Client()
    out = []
    for w in args.wallets:
        t0 = time.time()
        calls0 = client.calls
        h, ev = load_and_score(client, w, early_exit=not args.full)
        info = {
            "wallet": ev.wallet,
            "qualifies": ev.qualifies,
            "group": ev.group,
            "complete": ev.complete,
            "age_days": ev.age_days,
            "closed_positions": len(h.closed),
            "fills_loaded": len(h.fills),
            "api_calls": client.calls - calls0,
            "seconds": round(time.time() - t0, 1),
            "rules": {k: dataclasses.asdict(r) for k, r in ev.results.items()},
        }
        out.append(info)
        if not args.json:
            verdict = f"QUALIFIES ({ev.group})" if ev.qualifies else ("fails" if ev.failed else "incomplete")
            print(f"\n{ev.wallet}  {verdict}  age {ev.age_days} d, {len(h.closed)} closed, {info['api_calls']} calls, {info['seconds']} s")
            for k, r in ev.results.items():
                print(f"  {'PASS' if r.passed else 'FAIL'}  {k:<4} {RULE_LABELS[k]:<46} {r.value!s:<12} {r.detail}")
            if not ev.complete:
                print("  (stopped at the first failed stage; use --full for every rule)")
    if args.json:
        json.dump(out, sys.stdout, indent=1)
    return 0


DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "tracker.db"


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
    from .copytrade import MarketCache, check_wallet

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
    from .server import WEB_DIST

    if not (WEB_DIST / "index.html").exists():
        print("note: the web UI is not built, so only the API is served. Build it with: cd web && npm install && npm run build", flush=True)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server import create_app

    _check_ui()
    print(f"Wallet Tracker UI on http://{args.host}:{args.port}  (db {args.db})", flush=True)
    uvicorn.run(create_app(args.db), host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_up(args: argparse.Namespace) -> int:
    """Tracker and web UI in one process: the everyday command."""
    import threading

    import uvicorn

    from .server import create_app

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

    from .m0112_job import Job, ModelStore

    sys.stdout.reconfigure(encoding="utf-8")
    store = ModelStore(args.db.parent / "m0112.db", args.db)
    shard, shards = (int(x) for x in args.shard.split("/"))
    job = Job(store, workers=args.workers, shard=shard, shards=shards)
    if args.train:
        print("trained" if job.maybe_train(force=True) else "not enough labelled snapshots yet", flush=True)
        return 0
    server = None
    if args.port:
        import uvicorn

        from .server import create_app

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

    from .live import Live
    from .server import create_app

    _check_ui()
    from .bot import PaperBot

    live = Live(args.db.parent, top=args.top)
    live.refresh_targets()
    live.bot = PaperBot(live, args.db.parent)
    live.bot.start()
    live.start()
    print(f"COPY-M0112 live view on http://{args.host}:{args.port}/live  |  Ctrl+C to stop", flush=True)
    uvicorn.run(create_app(args.db, live=live), host=args.host, port=args.port, log_level="warning")
    live.stop.set()
    return 0


def cmd_bot(args: argparse.Namespace) -> int:
    """Kill switch for the paper bot from the command line (the bot itself runs in `live`)."""
    from .bot import set_kill

    set_kill(args.db.parent, args.kill)
    print(f"kill switch {'ON: the bot places no new orders' if args.kill else 'off'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m wallet_tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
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
    s = sub.add_parser("score", help="score one or more wallets against C1-C8")
    s.add_argument("wallets", nargs="+")
    s.add_argument("--full", action="store_true", help="load everything and check every rule (no early exit)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_score)
    m = sub.add_parser("m0112", help="COPY-M0112 model job (runs beside the tracker)")
    m.add_argument("--db", type=Path, default=DEFAULT_DB, help="the tracker's database; the model keeps m0112.db next to it")
    m.add_argument("--host", default="127.0.0.1")
    m.add_argument("--port", type=int, default=8781, help="web UI port, 0 for none")
    m.add_argument("--workers", type=int, default=6)
    m.add_argument("--duration", type=float, help="stop after this many seconds")
    m.add_argument("--train", action="store_true", help="train once now and exit")
    m.add_argument("--shard", default="0/1", help="i/k: this process takes the wallets hashing to i of k (start k of them; 0 trains and serves)")
    m.set_defaults(func=cmd_m0112)
    lv = sub.add_parser("live", help="live view of the COPY-M0112 target wallets, with the web UI (stage 2, no orders)")
    lv.add_argument("--db", type=Path, default=DEFAULT_DB)
    lv.add_argument("--host", default="127.0.0.1")
    lv.add_argument("--port", type=int, default=8781)
    lv.add_argument("--top", type=float, default=10.0, help="also watch the top N%% by rank")
    lv.set_defaults(func=cmd_live)
    bt = sub.add_parser("bot", help="paper bot kill switch (the bot runs inside `live`)")
    bt.add_argument("--db", type=Path, default=DEFAULT_DB)
    g = bt.add_mutually_exclusive_group(required=True)
    g.add_argument("--kill", action="store_true", help="stop all new orders")
    g.add_argument("--unkill", dest="kill", action="store_false", help="allow orders again")
    bt.set_defaults(func=cmd_bot)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
