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


## Sign-in

The web UI is behind a local account (`data/auth.db`). The first visit creates it in three steps: email and password, display name and
an optional Polymarket address (public, read-only; empty uses `POLYMARKET_ADDRESS` from `.env`), then the auto-lock time. After that
the page asks you to sign in. After 30 minutes without a click, key press or scroll (changeable in **Account settings**, under your
name in the top bar), every page locks until you enter the password again; background refreshes don't count as activity, and the
bots keep running. Every `/api` route needs a signed-in, unlocked session.

Forgot the password: `python -m wallet_tracker account --reset` deletes the account, and the next visit creates a new one.

## Copy wallets (the home page)

Every wallet that traded in the last 90 days gets a **copy score** (rule of 2 Dec 2026): points for its class in 14 measures, added up.

| List | Rule |
|---|---|
| **Copy** | score 50+, not losing over the last 30 days, under 15% of its buy money at 95¢+ |
| **Observe** | score 25+ (or 50+ but fails one of the two hard rules) |
| not on a list | no profit (all time or 30 days), fewer than 10 finished bets, no edge (z under 1.5), or a score under 25 |

The measures (`wallet_tracker/copycheck/profile.py`), each known on any past date from what had happened before it:
- **profit by timeframe**: which of 3, 7, 14, 30 days and all time made money; a wallet under 30 days old gets the same five,
  scaled to its age (12 days old: 2, 4, 7, 10, 12). Classes: all five, only the 3 days lost, recent profit but low all time, 3-14
  days profit but 30 days low, mixed;
- **PnL / Vol by timeframe** (realized PnL ÷ the money its finished positions cost): 10%+ or 5%+ over the first 3, 4 or all 5;
  and over its **last 25 positions**, for wallets that trade on few days;
- **active days**, **win rate**, **max drawdown** (in typical bets), **hedge share**, **early exits** that don't pay a copy
  (sold under 3¢ above the buy price), **losing streaks** (longest run, and 5+ in a row once or more), all over 90 days;
- **evidence** (z of bets held to resolution, or money z of all finished positions), **finished positions**, **age**,
  **buy money at 95¢+**, and the **pause** it just came back from (3-7, 7-14, 14-30, 30+ days).

The points are fitted, not chosen (`copycheck/weights.py`): every wallet picked in the walk-forward test (`copycheck/walkforward.py`,
11 past dates, plus buys ending a pause of 3+ days) was copied with $1,000 for the next 14 days, and a ridge regression of that copy
PnL on the classes gives each class its points: how many dollars more such a copy made than the measure's worst class, every other
measure held equal. Each date is checked with points fitted on the other dates only:

| Picked on past dates | Copy PnL per $1,000, 14 days | Profitable | Dates positive |
|---|---|---|---|
| Score 50+, both hard rules (the Copy list) | +$241 (1,404 picks) | 70% | 11 of 11 |
| Rule of 1 Dec 2026 (five pass/fail checks) | +$131 (7,769 picks) | 64% | 11 of 11 |
| Every wallet tested | +$13 (184,135 picks) | 55% | 11 of 11 |

Refit after a new walk-forward: `python -m wallet_tracker walkforward`, then `weights` (prints every class's points and the check,
saves `data/copy_weights.json`), then `candidates`. The page shows the same table and every measure's points under "How the score is
weighted"; each wallet's drawer shows its score, the two hard rules, its five timeframes and its points per measure.

### Copy targets (the 33 copy checks)

Finds wallets worth copy trading at your size. Settings live in the sidebar (defaults: ratio **1:30**, **$1** minimum order, **3¢** slippage, **$1,000** bankroll); saving new ones re-checks every candidate.

**Stage 1**, from stored metrics, no API calls: traded in the last 2 days, all-time PnL above 0, average bet ≥ ratio × minimum order, at most 200 trades a day over the wallet's life.

**Stage 2**, `wallet_tracker/copycheck/replay.py`, once a day per candidate: loads 90 days of fills and the resolution of every market, rebuilds positions, and replays them as a copier would (each buy ÷ ratio, filled slippage worse, skipped under the minimum order; sells followed in proportion; $1/$0 at resolution). Then 33 checks, mostly over the last 30 days:

| Group | Checks |
|---|---|
| Copyable | ≥ 20 active days of 30, last buy ≤ 48 h, ≤ 100 fills a day, rebates < 10% of PnL, no merge/split/convert, ≥ 30 finished positions |
| Sizing | 10th-percentile position ÷ ratio ≥ minimum order, 90th ÷ 10th percentile ≤ 10×, ≤ 10% of buy dollars too small to copy |
| Entry price | no position averaging above 80¢, ≤ 10% of buy dollars above 70¢, dollar-weighted entry 40–65¢ |
| Results | win rate − (entry + slippage) ≥ 5 pts, win-rate 95% lower bound ≥ 55%, 10d win rate not 10 pts under 30d, copy PnL > 0, profit in ≥ 2 of 3 ten-day blocks |
| Losses | losing streak ≤ 4 (30d) and ≤ 5 (90d), worst streak ≤ 25% of bankroll, copy drawdown ≤ 20% of bankroll, most money tied up in open copies ≤ bankroll, copy PnL ÷ drawdown ≥ 2 |
| Clean trading | ≤ 5% of markets/events hedged (both sides, or several outcomes of one event), ≤ 15% sold before resolution, ≤ 10% partly sold |
| Composure | bet-size variation ≤ 1.0, next bet after a loss ≤ 1.3× after a win, no burst of buys after losses, ≤ 10% averaged down, largest ≤ 5× median, ≤ 5% below 10¢, steady daily pace |

A **target** fails no check; checks without enough data show n/a and do not count. Each wallet's side panel on Copy wallets shows every check with its number and rule, or run `python -m wallet_tracker copy <wallet>`. Thresholds are in `evaluate()` in `copycheck/replay.py`.

## COPY-M0112 (model, stage 1)

Design and decisions: `docs/WALLET-TRACKER-DOCS.md` (Part 1). Code: `wallet_tracker/model/m0112.py` (exclusions, ratio, features, label, training) and `wallet_tracker/model/job.py` (the job). It runs as its own processes beside the tracker, which it never stops: it reads `data/tracker.db` and keeps its own `data/m0112.db`.

```
python -m wallet_tracker m0112 --shard 0/4 --workers 8              # trains, scores, serves the UI on :8781
python -m wallet_tracker m0112 --shard 1/4 --workers 8 --port 0     # likewise 2/4 and 3/4: Python uses one core per process
python -m wallet_tracker m0112 --train --port 0                     # retrain now (otherwise weekly, or when labelled rows grow by 25%)
```

Its wallets and model are on the **Copy wallets** page (Wallets and Model tabs; `/m0112` links still work).

- Candidates: traded in the last 2 days, all-time PnL above 0, average bet at least the minimum order, not a bot; plus up to 3,000 wallets that stopped trading in the last 45 days, for training only. History: 150 days on first load, kept up to 200 days.
- Exclusions X1-X6 as in the design doc, with these details: X4 "on record" is the last 90 days, and "frequent streaks of 3" also needs at least two of them; X3 allows up to 15% of buys at 95¢+.
- The safety factor uses correlation weights learned per trading style (by average entry price); each wallet's side panel shows its style and how its factor is built from every weighted indicator. A safe fortnight needs copy profit of at least 2% of the money put in, drawdown at most 10% of bankroll and no 5-loss streak.
- Snapshots every Thursday with 60 days of history before them; the label is the copy replay of the next 14 days (positions finished within 21). The exclusions gate wallets and are not inputs of the safety factor.

## Live engine (COPY-M0112 stage 2, read-only)

```
python -m wallet_tracker live --port 8781      # the live engine, the paper bots and the whole web UI
```

`wallet_tracker/bots/live.py` watches the wallets the paper bots suggest or copy, and hands every new fill to the bots:
- **fills** are read on-chain every 1.5 s: the `OrderFilled` events of Polymarket's three exchange contracts (0xe111…, 0xe222…, 0xe333…), filtered by the wallet as the order's maker, from the free public Polygon node. The Data API is polled too, as a backstop.
- **order books** come from Polymarket's market websocket, for every market a watched wallet or a bot holds or just traded; the bots price each copy against them.

No orders are placed. Fills are kept in `data/m0112.db` (`live_fills`).

## Paper bot (COPY-M0112 stage 3, no real orders)

Runs inside `python -m wallet_tracker live`; the **Paper bot** page shows it. Every target fill the live view detects is decided as the real bot will and filled against the live order book, with a simulated account (the bankroll from the copy settings):
- copies the wallets with safety ≥ 30 (or the top 10% by rank, a setting on the page); the bankroll is split equally between them, so a wallet's ratio is at least its peak open money ÷ its share;
- buys: price cap = their price + slippage (at most 80¢, nothing at 95¢+), fill-and-kill against the asks, trimmed to the wallet's share, total exposure and cash; their taker fee rate is applied;
- sells: the same fraction of the copy as they sold, against the bids down to their price − slippage; a sell under 97¢ before resolution pauses the wallet, as does a hedge or 4 losing copy positions in a row (resume on the page);
- resolution: settled at the market's payout; a daily loss stop (5% of bankroll) blocks new buys until 00:00 UTC.

Kill switch: the button on the page, or `python -m wallet_tracker bot --kill` (`--unkill` to release). Every decision, with its reason, is kept in `data/m0112.db` (`bot_decisions`, `bot_positions`, `bot_events`, `bot_equity`).

## Run it

One command starts everything: the tracker (`up`, :8780), the live engine with the paper bots (`live`, :8781) and the COPY-M0112 model job (4 `m0112` shards), in one terminal. Or double-click `start.cmd`.

```
python -m wallet_tracker start                # every service; open http://127.0.0.1:8781
python -m wallet_tracker start --pipeline     # also run the plan v2 stages once: timeline -> ... -> weights -> candidates
python -m wallet_tracker start --no-model     # without the m0112 job
```

Each line of output starts with the service's name and is also appended to `logs/<name>.log`. A service that stops on its own is started again (after 5 s, longer after repeated quick crashes). Ctrl+C stops all of them; a second Ctrl+C kills any that are slow to stop. The whole-history load (`universe --history`) is not included: it runs for days and is started separately.

To run one part on its own, for example the tracker and its web UI together:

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
python -m wallet_tracker account                  # the web UI's account (--reset: forgotten password)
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
python -m ruff check wallet_tracker tests   # lint (rules in pyproject.toml)
cd web && npm install && npm test     # web tests (next to the code they cover: *.test.tsx)
cd web && npm run build               # rebuild the UI that `serve` hosts (web/dist)
cd web && npm run dev                 # UI with hot reload on :5173, using the API on :8780
```

## Layout

| Path | What |
| --- | --- |
| `wallet_tracker/__main__.py` | the command line (`python -m wallet_tracker <command>`) |
| `wallet_tracker/launcher.py` | `start`: runs every service as a child process, restarts crashed ones, stops all on Ctrl+C |
| `start.cmd` | double-click to run `start` |
| `wallet_tracker/paths.py` | where `data/`, `.env` and the built UI live |
| `wallet_tracker/polymarket/` | `client.py`: Data API, Gamma and Polygon RPC client, kept under the published rate limits |
| `wallet_tracker/tracker/` | `engine.py` feed poller, metric workers, refresh policy · `store.py` SQLite store and work queue · `metrics.py` one wallet's dashboard metrics · `pnl.py` win rate and drawdown maths |
| `wallet_tracker/copycheck/` | `replay.py`: fills to positions, the copier replay at your ratio, the 33 copy checks |
| `wallet_tracker/model/` | `m0112.py` COPY-M0112 hard rules, ratio, features, models · `job.py` the job that loads, trains and scores |
| `wallet_tracker/history/` | plan v2 stages 0-1: `universe.py` every wallet that ever traded, `timeline.py` per-wallet timelines |
| `wallet_tracker/bots/` | `live.py` live engine (fills, order books) · `paper.py` the three paper bots · `account.py` your account from `.env` |
| `wallet_tracker/server/` | `app.py` the FastAPI web API · `auth.py` local sign-in, sessions, auto-lock |
| `tests/` | Python tests, one file per module (`test_<module>.py`) |
| `web/src/pages/` | one file per page: Copy wallets (home), Paper bot, All wallets, Account |
| `web/src/components/` | shared pieces (`Layout`, `FilterPanel`, `ui`) and one folder per page: `copy-wallets/`, `bot/`, `auth/`, `account/` |
| `web/src/lib/` | `api.ts` API client and hooks · `types.ts` API shapes · `format.ts` number formats · `m0112.ts` model vocabulary · `filters.ts` |
| `web/src/styles/` | `tokens.css` colors and sizes · `app.css` every component's styles |
| `docs/` | design and research: COPY-M0112, its PnL research, picks review, plan v2 |
| `data/`, `logs/` | databases and run output (not committed) |

Notes from building it:
- The trade feed is cached by Polymarket's CDN for up to 5 minutes, so each poll uses a request parameter that changes every second.
- There is no public websocket of trades by wallet; "live" means polling the global feed every 5 seconds, with no gaps.
