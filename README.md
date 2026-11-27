# Wallet Tracker

Lists every Polymarket wallet seen trading, with its numbers, and lets you filter them. Data comes from Polymarket's public Data API v2 and Gamma API, plus a public Polygon RPC for cash balances; no keys.

The page at http://127.0.0.1:8780 has a filter panel on the left and a table of matching wallets. Click an address to open its profile on future.news in a new tab; the copy button next to it copies the full address. Filters live in the page URL, so a filtered view can be bookmarked.

| Filter | What it measures |
| --- | --- |
| Category | the wallet has at least one market in any ticked category (Gamma event tags: Sports, Politics, Crypto, Esports, Iran, Weather, Finance, Culture, Tech, Geopolitics, Economy, Mentions) |
| Wallet Age | days since the earlier of the profile join date and the first activity |
| Cash | pUSD + USDC.e held in the wallet, read on chain |
| Volume | all-time traded volume, USD |
| Market Count | distinct markets held, open or closed |
| Avg Bet | average amount paid into a position (entry price x shares bought) |
| PnL | Polymarket's all-time realized PnL for the wallet (user-stats `realized_pnl`): trading profit after fees, without maker/taker rebates, rewards or open positions |
| Win Rate | share of all closed positions with PnL above 0, resolved-but-unredeemed losers included (enter as a percent) |
| Max Drawdown | largest peak-to-trough fall of Polymarket's daily realized-PnL curve (`/v2/user-pnl`), all time |

Amount boxes accept `2.5k` and `1m`. Wallets with more than 50,000 positions are measured on their newest 50,000 (shown with a `+` after the market count).

Metrics are loaded for every wallet, then refreshed when the wallet trades again (at most every 6 hours) and every 3 days regardless. On a database from the earlier rules-only version, every wallet is queued once for metrics on the first start.

The C1-C10 rules from the earlier version still work from the command line (`score`), but no longer decide which wallets are listed.

## Copy targets (the home page)

Finds wallets worth copy trading at your size. Settings live in the sidebar (defaults: ratio **1:30**, **$1** minimum order, **3¢** slippage, **$1,000** bankroll); saving new ones re-checks every candidate.

**Stage 1**, from stored metrics, no API calls: traded in the last 2 days, all-time PnL above 0, average bet ≥ ratio × minimum order, at most 200 trades a day over the wallet's life.

**Stage 2**, `wallet_tracker/copytrade.py`, once a day per candidate: loads 90 days of fills and the resolution of every market, rebuilds positions, and replays them as a copier would (each buy ÷ ratio, filled slippage worse, skipped under the minimum order; sells followed in proportion; $1/$0 at resolution). Then 33 checks, mostly over the last 30 days:

| Group | Checks |
|---|---|
| Copyable | ≥ 20 active days of 30, last buy ≤ 48 h, ≤ 100 fills a day, rebates < 10% of PnL, no merge/split/convert, ≥ 30 finished positions |
| Sizing | 10th-percentile position ÷ ratio ≥ minimum order, 90th ÷ 10th percentile ≤ 10×, ≤ 10% of buy dollars too small to copy |
| Entry price | no position averaging above 80¢, ≤ 10% of buy dollars above 70¢, dollar-weighted entry 40–65¢ |
| Results | win rate − (entry + slippage) ≥ 5 pts, win-rate 95% lower bound ≥ 55%, 10d win rate not 10 pts under 30d, copy PnL > 0, profit in ≥ 2 of 3 ten-day blocks |
| Losses | losing streak ≤ 4 (30d) and ≤ 5 (90d), worst streak ≤ 25% of bankroll, copy drawdown ≤ 20% of bankroll, most money tied up in open copies ≤ bankroll, copy PnL ÷ drawdown ≥ 2 |
| Clean trading | ≤ 5% of markets/events hedged (both sides, or several outcomes of one event), ≤ 15% sold before resolution, ≤ 10% partly sold |
| Composure | bet-size variation ≤ 1.0, next bet after a loss ≤ 1.3× after a win, no burst of buys after losses, ≤ 10% averaged down, largest ≤ 5× median, ≤ 5% below 10¢, steady daily pace |

A **target** fails no check; checks without enough data show n/a and do not count. Targets rank by copy PnL ÷ copy drawdown. Click a row for every check with its number and rule, or run `python -m wallet_tracker copy <wallet>`. Thresholds are in `evaluate()` in `copytrade.py`.

## COPY-M0112 (model, stage 1)

Design and decisions: `docs/COPY-M0112.md`. Code: `wallet_tracker/m0112.py` (exclusions, ratio, features, label, training) and `wallet_tracker/m0112_job.py` (the job). It runs as its own processes beside the tracker, which it never stops: it reads `data/tracker.db` and keeps its own `data/m0112.db`.

```
python -m wallet_tracker m0112 --shard 0/4 --workers 8              # trains, scores, serves the UI on :8781
python -m wallet_tracker m0112 --shard 1/4 --workers 8 --port 0     # likewise 2/4 and 3/4: Python uses one core per process
python -m wallet_tracker m0112 --train --port 0                     # retrain now (otherwise weekly, or when labelled rows grow by 25%)
```

The page is **COPY-M0112** in the top bar (Wallets and Model tabs). A tracker started before this code existed doesn't have its API routes; use port 8781 until the tracker is next restarted.

- Candidates: traded in the last 2 days, all-time PnL above 0, average bet at least the minimum order, not a bot; plus up to 3,000 wallets that stopped trading in the last 45 days, for training only. History: 150 days on first load, kept up to 200 days.
- Exclusions X1-X6 as in the design doc, with these details: X4 "on record" is the last 90 days, and "frequent streaks of 3" also needs at least two of them; X3 allows up to 15% of buys at 95¢+.
- The safety factor uses correlation weights learned per trading style (by average entry price); each wallet's side panel shows its style and how its factor is built from every weighted indicator. A safe fortnight needs copy profit of at least 2% of the money put in, drawdown at most 10% of bankroll and no 5-loss streak.
- Snapshots every Thursday with 60 days of history before them; the label is the copy replay of the next 14 days (positions finished within 21). The exclusions gate wallets and are not inputs of the safety factor.

## Live view (COPY-M0112 stage 2, read-only)

```
python -m wallet_tracker live --port 8781      # the whole web UI plus the Live page; run model shard 0 with --port 0 beside it
```

The **Live** page watches the "Copy" wallets (threshold 30), the top 10% by rank, and any wallet pinned on the page:
- **fills** are read on-chain every 1.5 s: the `OrderFilled` events of Polymarket's three exchange contracts (0xe111…, 0xe222…, 0xe333…), filtered by the wallet as the order's maker, from the free public Polygon node. The Data API is polled too, as a backstop and to measure how much later it shows the same fill. The page shows both delays.
- **order books and trades** come from Polymarket's market websocket, for every market a watched wallet holds or just traded.
- **your copy**: for each target buy, what a copy at that wallet's ratio would have paid against the live asks, capped at their price + slippage (never above 80¢, nothing at 95¢+), and how much would have stayed unfilled.

No orders are placed; that is stage 3. Fills are kept in `data/m0112.db` (`live_fills`) for the stage-3 comparison.

## Paper bot (COPY-M0112 stage 3, no real orders)

Runs inside `python -m wallet_tracker live`; the **Paper bot** page shows it. Every target fill the live view detects is decided as the real bot will and filled against the live order book, with a simulated account (the bankroll from the copy settings):
- copies the wallets with safety ≥ 30 (or the top 10% by rank, a setting on the page); the bankroll is split equally between them, so a wallet's ratio is at least its peak open money ÷ its share;
- buys: price cap = their price + slippage (at most 80¢, nothing at 95¢+), fill-and-kill against the asks, trimmed to the wallet's share, total exposure and cash; their taker fee rate is applied;
- sells: the same fraction of the copy as they sold, against the bids down to their price − slippage; a sell under 97¢ before resolution pauses the wallet, as does a hedge or 4 losing copy positions in a row (resume on the page);
- resolution: settled at the market's payout; a daily loss stop (5% of bankroll) blocks new buys until 00:00 UTC.

Kill switch: the button on the page, or `python -m wallet_tracker bot --kill` (`--unkill` to release). Every decision, with its reason, is kept in `data/m0112.db` (`bot_decisions`, `bot_positions`, `bot_events`, `bot_equity`).

## Run it

From this folder, one command runs the tracker and the web UI together:

```
python -m wallet_tracker up
```

Open http://127.0.0.1:8780. Ctrl+C stops it; starting it again carries on where it left off (everything is in `data/tracker.db`). The first start on an empty database also queues the wallets on Polymarket's PnL leaderboards.

Every 30 seconds it prints a status line:

```
08:54:21  feed 4,156 trades lag 10s gaps 0 err 0 | wallets 3,536 backlog 2,752 | scored 783 (300/min, 1802 calls/min, err 1) | with metrics 1,204
```

Healthy looks like: `lag` under about 30 s, `gaps 0`, a few `err` per hour at most (Polymarket timeouts on very large wallets, retried after 10 minutes). The backlog is large at first (every known wallet needs its metrics once) and shrinks as the workers catch up.

The same two parts can also run separately, for example to keep the UI up while restarting the tracker:

```
python -m wallet_tracker run [--seed]    # tracker only
python -m wallet_tracker serve           # web UI and API only (port 8780)
```

Other commands:

```
python -m wallet_tracker list --limit 30          # top wallets by PnL, in the terminal
python -m wallet_tracker copy 0xabc...           # copy-trading checklist for a wallet, run now
python -m wallet_tracker score <wallet> --full    # check one wallet against the old C1-C10 rules
```

## When something looks wrong

| You see | Meaning and fix |
| --- | --- |
| Header says "Tracker stopped" | The UI is up but the tracker isn't (only `serve` is running, or the tracker exited). Start `up` or `run`. |
| `lag` keeps growing | The feed isn't advancing. Check the internet connection; `err` in the feed part counts failed polls. |
| `gaps` above 0 | More than 20 pages of trades arrived between two polls, so some were skipped. Lower `--poll` (default 5 s). |
| Many score errors | Polymarket is slow or refusing. The client already backs off; if it persists, lower `--workers` (default 32). |
| "the web UI is not built" | Run `cd web && npm install && npm run build` once. |
| Port 8780 in use | Add `--port 8790` (or any free port). |

To start over, stop the tracker and delete `data/tracker.db` (plus `tracker.db-wal` and `tracker.db-shm`). The database grows with every wallet seen in the feed (under 1 KB each; about 0.4 KB measured in testing), so expect a few hundred MB after weeks of running.

## Develop

```
python -m pytest                      # Python tests
cd web && npm install && npm test     # web tests
cd web && npm run build               # rebuild the UI that `serve` hosts (web/dist)
cd web && npm run dev                 # UI with hot reload on :5173, using the API on :8780
```

## Layout

| Path | What |
| --- | --- |
| `wallet_tracker/m0112.py`, `m0112_job.py` | COPY-M0112: exclusions, per-wallet ratio, learned safety factor; the job that loads, trains and scores |
| `wallet_tracker/bot.py` | paper copy bot: decisions, simulated fills, limits, kill switch (stage 3) |
| `wallet_tracker/live.py` | live view: on-chain fill detection, order books, copy estimates (stage 2) |
| `wallet_tracker/copytrade.py` | copy-trading check: fills to positions, copier replay, the 33 checks |
| `wallet_tracker/metrics.py` | loads one wallet's dashboard metrics and categories |
| `wallet_tracker/rules.py` | PnL, win rate and drawdown maths; the old C1-C10 rules |
| `wallet_tracker/history.py` | rule scoring for the `score` command |
| `wallet_tracker/api.py` | API client (Data API, Gamma, Polygon RPC), kept under published rate limits |
| `wallet_tracker/tracker.py` | feed poller, metric workers, refresh policy |
| `wallet_tracker/store.py` | SQLite store (also the work queue and the event-category cache) |
| `wallet_tracker/server.py` | FastAPI app: status, and the filtered wallet list |
| `web/` | React UI: Copy targets (home) and All wallets (filter panel and table) |

Notes from building it:
- The trade feed is cached by Polymarket's CDN for up to 5 minutes, so each poll uses a request parameter that changes every second.
- There is no public websocket of trades by wallet; "live" means polling the global feed every 5 seconds, with no gaps.
