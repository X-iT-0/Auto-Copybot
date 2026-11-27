# COPY-M0112 — design for review

**Status (26 Nov 2026):** proposals accepted; stage 1 built and running (see README, "COPY-M0112"). Stage 2 (live view) built and running (README, "Live view"): detection uses the free public Polygon node, filtered by contract address, so no paid RPC was needed. Stage 3 (paper bot) built and running (README, "Paper bot"); shadow and paper are one mode: every decision is priced against the live book and kept, with a simulated balance. Decisions taken where the proposal left a choice:
- X4 "on record" = the last 90 days (user, 26 Nov 2026).
- X3 loosened (user-approved): excluded above 15% of buys (by count or dollars) at 95¢+, or a median buy at 95¢+.
- "Safe" fortnight now also needs copy profit of at least 2% of the money put in, after slippage (accepted 26 Nov 2026): near-certain buying no longer counts as safe just because no loss came yet.
- Weights per trading style (low under 45¢, mid 45–70¢, high 70¢+ average entry): each style's correlations, shrunk toward the all-wallet ones while a style has few snapshots. Raw entry price is not an input; it picks the style. New style-neutral indicators: copy return per dollar, edge after slippage over 90 days, wins one loss wipes out, worst single loss against 90-day profit.
- Weights: correlation method (recommended and accepted): every stable indicator keeps a weight, so a wallet's safety factor is shown as the average wallet's safety plus each indicator's push (weight × distance from average). Ridge is still tested for comparison.
- X4 "frequent 3-loss streaks" also needs at least 2 such streaks (one streak in a short sample is not "frequent").
- The exclusions are gates only, not inputs of the safety factor: with almost every wallet excluded, the model otherwise learned that excluded behaviour (95¢+ buying) looks safe.
- The ridge regression uses only the indicators whose correlation keeps its sign between periods, and only weights that point the same way as that correlation.

COPY-M0112 decides, for each tracked wallet, whether copying it is safe, at what ratio, and how strongly. It has three layers:

1. **Hard exclusions.** Any one of them removes the wallet, whatever its other numbers are.
2. **Safety factor (0–100).** The weights come from the history of every wallet tracked so far. Each indicator is weighted by how well it predicted the result of copying over the following two weeks.
3. **Per-wallet settings.** Each wallet gets its own copy ratio, slippage allowance and limits, instead of one 1:30 / $1 / 3¢ for everyone.

Two parts are built on top of the model, in later stages:

- a **trading bot** that copies the selected wallets;
- a **live screen** that shows those wallets' trades against the real-time order book.

The tracker keeps running throughout. The model trainer and the bot run as separate processes that read the tracker's database, so nothing in this plan requires stopping it.

Where things stand today: 6,015 wallets have a copy-check report. 420 of them pass the current versions of the hedging, early-exit, losing-streak, activity, drawdown and partial-exit checks. The stricter rules below will leave fewer.

---

## 1. Hard exclusions

A wallet that trips any rule here is excluded. Each rule is measured over the wallet's loaded history (90 days today) unless it says otherwise. Every number is a starting proposal for you to confirm.

| # | Rule | Exact test (proposal) | Today's check |
|---|---|---|---|
| X1 | Hedges | Any market where it held both outcomes, or any event where it held two or more outcomes at once. Positions too small to copy at your ratio are ignored. | ≤ 5% allowed |
| X2 | Closes before resolution | More than 2% of positions sold before the market resolved. Sells at 97¢ or higher are not counted, because that is the same as waiting for resolution. | ≤ 15% |
| X3 | Buys at 95¢+ | More than 5% of buys (by count or by dollars) at 95¢ or higher, or a median buy at 95¢ or higher. | covered only by the 80¢ check |
| X4 | Losing streaks | Any streak of 6 or more losses on record; or 2 or more streaks of 4 within 90 days; or more than 3 streaks of 3+ per 100 finished positions. | ≤ 4 (30 d), ≤ 5 (90 d) |
| X5 | Excessive drawdown | Copy drawdown at the wallet's own ratio (section 3) above 20% of bankroll, or 30-day PnL ÷ drawdown below 1.5. | ≤ 20% |
| X6 | Inactive | Traded on fewer than 15 of the last 30 days. | ≥ 20 of 30 |

Open questions on the table:

- **X4, "on record":** does this mean the 90 days we load now, or the wallet's whole history? Whole history costs more API calls per wallet, but it is doable.
- **X6 vs. the current check:** X6 is your "more than half" rule, so it is softer than today's 20-of-30. The 20-of-30 check would move into the safety factor as a scored indicator.

## 2. Safety factor (learned weights)

### What it predicts

The model answers one question: *"If I start copying this wallet today, will the next 14 days be safe?"*

- **Safe** means: copy PnL ≥ 0, copy drawdown ≤ 10% of bankroll, and no losing streak of 5 or more.
- The safety factor is that probability, shown as 0–100.

A second, continuous label is kept alongside it: forward copy PnL ÷ drawdown. It is used to check that the weights also rank wallets well, and not only sort them into safe/unsafe.

### Training data

The training data comes from the wallets already tracked.

- **Snapshots.** Each wallet is cut into weekly snapshots at dates T.
- **Features.** Each snapshot's features are computed only from fills before T.
- **Label.** The label comes from the copy replay of fills between T and T+14. Only positions whose market resolved by T+21 are counted, so unresolved positions do not blur the outcome.
- **Fills store.** This needs a local store of each wallet's fills. Today a check loads the fills, writes a report and discards them. Stage 1 adds a `fills` table.

With 90 days of history there are about 8 usable snapshots per wallet. Across ~6,000 wallets that is ~40,000 training rows.

### Indicators (features)

- **Existing checks:** all 33 of today's checks, as raw numbers rather than pass/fail.
- **Recent results (your priority for long-standing wallets):**
  - 30-day PnL;
  - the slope of the daily cumulative PnL line over 30 days, from a linear fit, per day, divided by bankroll;
  - the R² of that line, which measures how straight and steady the climb is;
  - the 10-day slope compared with the 30-day slope.
- **Activity:** trades per day. More is better once everything else passes.
- **Self-relative indicators:** the last 10 days compared with the wallet's own 90-day baseline (z-scores) for bet size, entry price, win rate and pace. These catch a wallet whose behaviour is changing even while its absolute numbers still look fine. This is how "the values differ for each wallet" is handled: a wallet is judged against its own normal as well as against fixed limits.

### Weights

The weighting follows your method.

1. **Correlations.** Compute each indicator's Spearman correlation with the label, on training data only.
2. **Drop noisy indicators.** Remove any indicator whose correlation flips sign between time periods.
3. **Correct for overlap.** Indicators that move together would otherwise count twice. An example is win rate and edge. So the weights are also fitted jointly, with a ridge logistic regression.
4. **Choose the method.** Whichever of the two (correlation weights or joint fit) predicts better in walk-forward testing becomes the live method. Both weight tables are shown for review.

### Validation

- **Walk-forward testing.** Train on weeks 1…k, test on week k+1, then repeat. No test week is ever seen in training.
- **Calibration.** "Safety 80" should mean that about 80% of such wallets actually were safe. Calibration is checked against this.
- **Retraining.** The model retrains weekly. The weights and their test scores are saved with a version number, so any change can be compared before it goes live.

### Known biases

- **Survivorship.** We only know wallets that are still trading. Wallets that blew up and stopped are under-represented, so the model will be somewhat optimistic.
- **Limitation.** Partial fix: wallets that stopped trading are kept in the data, with their final stretch labelled unsafe.

## 3. Per-wallet settings (toward 1:1)

You want to copy as close to 1:1 as your balance allows. For each wallet the model works out the allowed range of copy ratios (1:n):

- **Lowest usable n** (closest to 1:1): the wallet's peak open exposure in the last 90 days ÷ your bankroll, rounded up. All of its open positions must fit in your account at once.
- **Highest usable n:** the wallet's 10th-percentile bet ÷ your minimum order, so that 90% of copies still clear the minimum.
- **Result:**
  - The wallet is copied at the lowest usable n.
  - If the lowest usable n is above the highest, the wallet is **not copyable at your bankroll**. It is listed as such, not hidden.
  - n is never below 1.

**Slippage per market.** At 1:1 your order is as large as the trader's and arrives right after theirs, so it walks further into the book than a 1:30 copy would. The flat 3¢ is replaced by a per-market estimate:

- For past trades: the price impact of an order of your size, worked out from the trades around it.
- Live: the real book.

A wallet that trades thin markets at a size your copy can't fill near its price scores lower.

## 4. Trading bot (stage 3–4)

The bot is a separate process: `python -m wallet_tracker bot`.

### Detecting trades

How fast the bot sees a target's trade decides most of its slippage.

| Source | Delay | Notes |
|---|---|---|
| Data API trade feed (what the tracker uses now) | 5–15 s | Already built. Too slow for 1:1 in fast markets. |
| Polygon `OrderFilled` events from Polymarket's exchange contracts, filtered by the target's proxy wallet | ~2–4 s | Needs a websocket RPC endpoint. Public ones drop connections, so a paid one (Alchemy or similar) is recommended. |

The plan uses on-chain events for detection and the Data API feed as a backstop.

### On a target's buy

1. **Check.** The wallet is active and passes every hard rule, and its safety factor is above the threshold (proposed 70).
2. **Size.** Their spend ÷ the wallet's n. Skip if under your minimum order.
3. **Price cap.** Their fill price + that market's allowed slippage. The cap never goes above 80¢, and nothing is bought at 95¢ or higher.
4. **Order.** Send a fill-and-kill limit order at the cap through Polymarket's CLOB API. Whatever doesn't fill at or under the cap is dropped, never chased.
5. **Log.** Record the target fill, the copy fill, the delay and the price difference.

### On a target's sell or hedge

Selling before resolution and hedging are hard exclusions. If a selected wallet starts doing either:

- the bot follows the sell in proportion, so it is not left holding alone;
- it marks the wallet **paused**;
- it shows the event on the live screen for you to decide.

### At resolution

Winning shares are redeemed automatically.

### Risk limits

These are enforced by the bot, not just displayed:

- total open exposure ≤ bankroll; per-wallet exposure ≤ its share of the bankroll;
- a daily loss stop;
- the wallet is paused after 4 consecutive copy losses;
- no new copies when a wallet's safety factor drops below the threshold;
- one kill switch, on the screen and in the CLI, that stops all new orders.

### Keys

- The wallet's private key is read from an environment variable or the Windows credential store.
- It is never written to the database, logs or the web UI.
- CLOB API credentials are derived from the key at start-up.

### Modes, in order

| Mode | What it does |
|---|---|
| shadow | Decides and prices every copy against the real live book, but sends no orders. Measures the true delay and slippage. |
| paper | Same, and also keeps a simulated balance. |
| live-small | Real orders, with exposure capped at a small amount you choose. |
| live | Full settings. |

## 5. Live screen (stage 2)

The live screen is a new "Live" page in the existing web UI.

- **Targets list.** Each selected wallet with its safety factor, ratio, status (copying / paused / excluded and why), today's copy PnL and open exposure.
- **Order book.** For the market the selected wallet is trading:
  - a live bid/ask ladder from Polymarket's CLOB market websocket;
  - the target's resting orders marked where they are visible;
  - the price cap your copy would use.
- **Trade tape.** The market's trades as they happen. The target's fills are highlighted, with the bot's copy (shadow or real) beside each one: delay, price paid against theirs, and shares filled against intended.
- **Positions.** The target's open positions next to yours, with current price and PnL.
- **Controls.** Pause or resume a wallet, and the kill switch.

How it works: the server keeps one upstream websocket subscription per market that any target holds, and relays it to the browser over a local websocket (`/ws/live`).

## 6. Stages and review gates

Each stage ends with something you can look at. The next stage starts only after you have reviewed it.

| Stage | Builds | You review |
|---|---|---|
| 1 — Model | `fills` store, hard exclusions X1–X6, training data, weights, safety factor, per-wallet ratio. Shown as new columns and a "Model" panel on Copy targets. | The weight table, the walk-forward results, the calibration chart, and which wallets come out on top and why. |
| 2 — Live screen | The Live page with real-time order book and tape for target wallets. Read-only. | Whether the screen shows what you need, and the measured detection delay. |
| 3 — Bot, shadow and paper | Bot process, decisions logged against the live book, no orders. | Shadow results against what the model expected: real slippage, skipped copies, and limit events. |
| 4 — Bot, live | Real orders. live-small first, then full. | First live days against shadow; then raising the limits. |

## 7. Decisions needed before stage 1

1. **Thresholds in X1–X6.** Accept as proposed, or give your numbers. For X2 specifically: should sells at 97¢ or higher be allowed?
2. **X4 "on record".** The 90 days loaded today, or the whole wallet history (slower to load)?
3. **What counts as "safe" for training.** The proposal is 14 days ahead, copy PnL ≥ 0, drawdown ≤ 10% of bankroll, and no streak of 5. Or give yours.
4. **Safety threshold for copying.** Proposed: 70.
5. **For stage 2 onward:** are you willing to use a paid Polygon RPC for 2–4 s detection, or start with the 5–15 s feed?
