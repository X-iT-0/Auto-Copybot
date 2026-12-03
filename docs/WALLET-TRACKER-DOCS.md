# Wallet Tracker — design, research and plans

The design, research and plan documents, in date order. Each part keeps its original title as its first heading.

## Contents

- [Part 1 — COPY-M0112 design (26 Nov 2026)](#part-1--copy-m0112-design-26-nov-2026)
- [Part 2 — PnL indicator research (27–28 Nov 2026)](#part-2--pnl-indicator-research-2728-nov-2026)
- [Part 3 — Review of the 28 Nov picks](#part-3--review-of-the-28-nov-picks)
- [Part 4 — COPY-M0112 v2 plan (29 Nov – 1 Dec 2026)](#part-4--copy-m0112-v2-plan-29-nov--1-dec-2026)
- [Part 5 — Wallet histories: audit and live-update plan (2 Dec 2026)](#part-5--wallet-histories-audit-and-live-update-plan-2-dec-2026)


---

# Part 1 — COPY-M0112 design (26 Nov 2026)

## COPY-M0112 — design for review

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

### 1. Hard exclusions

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

### 2. Safety factor (learned weights)

#### What it predicts

The model answers one question: *"If I start copying this wallet today, will the next 14 days be safe?"*

- **Safe** means: copy PnL ≥ 0, copy drawdown ≤ 10% of bankroll, and no losing streak of 5 or more.
- The safety factor is that probability, shown as 0–100.

A second, continuous label is kept alongside it: forward copy PnL ÷ drawdown. It is used to check that the weights also rank wallets well, and not only sort them into safe/unsafe.

#### Training data

The training data comes from the wallets already tracked.

- **Snapshots.** Each wallet is cut into weekly snapshots at dates T.
- **Features.** Each snapshot's features are computed only from fills before T.
- **Label.** The label comes from the copy replay of fills between T and T+14. Only positions whose market resolved by T+21 are counted, so unresolved positions do not blur the outcome.
- **Fills store.** This needs a local store of each wallet's fills. Today a check loads the fills, writes a report and discards them. Stage 1 adds a `fills` table.

With 90 days of history there are about 8 usable snapshots per wallet. Across ~6,000 wallets that is ~40,000 training rows.

#### Indicators (features)

- **Existing checks:** all 33 of today's checks, as raw numbers rather than pass/fail.
- **Recent results (your priority for long-standing wallets):**
  - 30-day PnL;
  - the slope of the daily cumulative PnL line over 30 days, from a linear fit, per day, divided by bankroll;
  - the R² of that line, which measures how straight and steady the climb is;
  - the 10-day slope compared with the 30-day slope.
- **Activity:** trades per day. More is better once everything else passes.
- **Self-relative indicators:** the last 10 days compared with the wallet's own 90-day baseline (z-scores) for bet size, entry price, win rate and pace. These catch a wallet whose behaviour is changing even while its absolute numbers still look fine. This is how "the values differ for each wallet" is handled: a wallet is judged against its own normal as well as against fixed limits.

#### Weights

The weighting follows your method.

1. **Correlations.** Compute each indicator's Spearman correlation with the label, on training data only.
2. **Drop noisy indicators.** Remove any indicator whose correlation flips sign between time periods.
3. **Correct for overlap.** Indicators that move together would otherwise count twice. An example is win rate and edge. So the weights are also fitted jointly, with a ridge logistic regression.
4. **Choose the method.** Whichever of the two (correlation weights or joint fit) predicts better in walk-forward testing becomes the live method. Both weight tables are shown for review.

#### Validation

- **Walk-forward testing.** Train on weeks 1…k, test on week k+1, then repeat. No test week is ever seen in training.
- **Calibration.** "Safety 80" should mean that about 80% of such wallets actually were safe. Calibration is checked against this.
- **Retraining.** The model retrains weekly. The weights and their test scores are saved with a version number, so any change can be compared before it goes live.

#### Known biases

- **Survivorship.** We only know wallets that are still trading. Wallets that blew up and stopped are under-represented, so the model will be somewhat optimistic.
- **Limitation.** Partial fix: wallets that stopped trading are kept in the data, with their final stretch labelled unsafe.

### 3. Per-wallet settings (toward 1:1)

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

### 4. Trading bot (stage 3–4)

The bot is a separate process: `python -m wallet_tracker bot`.

#### Detecting trades

How fast the bot sees a target's trade decides most of its slippage.

| Source | Delay | Notes |
|---|---|---|
| Data API trade feed (what the tracker uses now) | 5–15 s | Already built. Too slow for 1:1 in fast markets. |
| Polygon `OrderFilled` events from Polymarket's exchange contracts, filtered by the target's proxy wallet | ~2–4 s | Needs a websocket RPC endpoint. Public ones drop connections, so a paid one (Alchemy or similar) is recommended. |

The plan uses on-chain events for detection and the Data API feed as a backstop.

#### On a target's buy

1. **Check.** The wallet is active and passes every hard rule, and its safety factor is above the threshold (proposed 70).
2. **Size.** Their spend ÷ the wallet's n. Skip if under your minimum order.
3. **Price cap.** Their fill price + that market's allowed slippage. The cap never goes above 80¢, and nothing is bought at 95¢ or higher.
4. **Order.** Send a fill-and-kill limit order at the cap through Polymarket's CLOB API. Whatever doesn't fill at or under the cap is dropped, never chased.
5. **Log.** Record the target fill, the copy fill, the delay and the price difference.

#### On a target's sell or hedge

Selling before resolution and hedging are hard exclusions. If a selected wallet starts doing either:

- the bot follows the sell in proportion, so it is not left holding alone;
- it marks the wallet **paused**;
- it shows the event on the live screen for you to decide.

#### At resolution

Winning shares are redeemed automatically.

#### Risk limits

These are enforced by the bot, not just displayed:

- total open exposure ≤ bankroll; per-wallet exposure ≤ its share of the bankroll;
- a daily loss stop;
- the wallet is paused after 4 consecutive copy losses;
- no new copies when a wallet's safety factor drops below the threshold;
- one kill switch, on the screen and in the CLI, that stops all new orders.

#### Keys

- The wallet's private key is read from an environment variable or the Windows credential store.
- It is never written to the database, logs or the web UI.
- CLOB API credentials are derived from the key at start-up.

#### Modes, in order

| Mode | What it does |
|---|---|
| shadow | Decides and prices every copy against the real live book, but sends no orders. Measures the true delay and slippage. |
| paper | Same, and also keeps a simulated balance. |
| live-small | Real orders, with exposure capped at a small amount you choose. |
| live | Full settings. |

### 5. Live screen (stage 2)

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

### 6. Stages and review gates

Each stage ends with something you can look at. The next stage starts only after you have reviewed it.

| Stage | Builds | You review |
|---|---|---|
| 1 — Model | `fills` store, hard exclusions X1–X6, training data, weights, safety factor, per-wallet ratio. Shown as new columns and a "Model" panel on Copy targets. | The weight table, the walk-forward results, the calibration chart, and which wallets come out on top and why. |
| 2 — Live screen | The Live page with real-time order book and tape for target wallets. Read-only. | Whether the screen shows what you need, and the measured detection delay. |
| 3 — Bot, shadow and paper | Bot process, decisions logged against the live book, no orders. | Shadow results against what the model expected: real slippage, skipped copies, and limit events. |
| 4 — Bot, live | Real orders. live-small first, then full. | First live days against shadow; then raising the limits. |

### 7. Decisions needed before stage 1

1. **Thresholds in X1–X6.** Accept as proposed, or give your numbers. For X2 specifically: should sells at 97¢ or higher be allowed?
2. **X4 "on record".** The 90 days loaded today, or the whole wallet history (slower to load)?
3. **What counts as "safe" for training.** The proposal is 14 days ahead, copy PnL ≥ 0, drawdown ≤ 10% of bankroll, and no streak of 5. Or give yours.
4. **Safety threshold for copying.** Proposed: 70.
5. **For stage 2 onward:** are you willing to use a paid Polygon RPC for 2–4 s detection, or start with the 5–15 s feed?

---

# Part 2 — PnL indicator research (27–28 Nov 2026)

## COPY-M0112 research: which indicators actually predict copy-trading PnL

*Prepared 27 Nov 2026 for your review before the criteria are re-established. Nothing in the live tracker, model or paper bot has been changed.*

---

### 0. Summary

1. **The biggest single factor is execution cost, not any wallet indicator.**
   - On the same trades, the wallets made **+2.9%** themselves.
   - A copier who fills 3¢ worse on every trade would have made **−1.1%**. At 1¢ worse it would have made **+2.4%**; at the same price, **+4.7%**.
   - The current model assumes 3¢. The paper bot's first 14 real copies filled on average **0.06¢** worse than the target. That sample is too small to rely on, but it suggests 3¢ is far too pessimistic.
2. **The old model was not aiming at PnL.**
   - It estimated the chance of a "safe fortnight": at least +2% return, at most 10% drawdown, no losing streak of 5 or more, all assuming 3¢ slippage.
   - That target rewards wallets that rarely lose, not wallets that make money for a copier.
   - I should have tested the target against PnL directly before building on it. This research does that.
3. **The indicators you named:**
   - **Total PnL in dollars:** no predictive value. A big PnL says the wallet is *big*, not that it is *good*.
   - **PnL relative to volume** (the inverse of your Volume ÷ PnL ratio): predictive. Wallets that keep more than 6¢ of profit per $1 traded gave copiers **+6.3%** vs **+3.0%** for the weakest 20%. The top group beat the bottom group in **10 of 10 weeks**.
   - **Cash in open positions:** no predictive value in dollars. Relative to the wallet's daily volume it was predictive (+6.6% vs +1.9%, 10 of 10 weeks).
4. **Your revised rules, tested at 1¢:**
   - **Buys at 95¢+ (B% / D%) ≤ 5%:** raises return from +2.4% to +3.9%.
   - **Hedge rate ≤ 5%** and **sold under 95¢ ≤ 5%:** raise the win rate but *not* the return across all wallets. They help only for certain price styles (section 5).
5. **Several of your earlier priorities do not hold up in the data:**
   - **More buys per day is worse:** wallets with ≤ 1.4 buys/day returned +4.3%, those with ≥ 20/day +1.4%. The low-activity group won in 10 of 10 weeks.
   - **High win rate means *lower* return:** the top 20% by win rate returned +0.6%, the bottom 20% +5.9%.
   - **Losing streaks and drawdown predict a bumpier ride, not a lower return.**
6. **Combining indicators works better than any single one.**
   - I learned the weights on the first 5 weeks and tested them on the next 5, which the model had not seen.
   - Picking the **top 25 wallets each week** returned **+10.2%** per fortnight on the money copied, against **+2.5%** for all wallets, at 1¢ slippage.
   - At 3¢ slippage the same pick returned +1.0%.
   - The sample is small (125 wallet-fortnights), so treat this as promising, not proven.

---

### 1. What was measured

**Data**
- Every tracked wallet that had a snapshot: **65,259 wallet-fortnights** from **9,810 wallets**.
- 10 weekly start dates, **3 Sep – 5 Nov 2026**, with results followed to 26 Nov.

**Method**
- For each wallet and each start date T, every indicator was computed **only from trades before T**. Nothing from the future leaks into the indicators.
- Then I replayed copying that wallet for the next 14 days, exactly as the bot would:
  - ratio 1:n from a $1,000 bankroll;
  - $1 minimum order;
  - every buy and sell mirrored;
  - each position held until resolution or until the wallet sold.
- The replay was run three times: filling **3¢**, **1¢** and **0¢** worse than the wallet.

**Outcomes measured**

| Outcome | Meaning |
|---|---|
| **Copy return** | Copy PnL ÷ money the copy spent, over the fortnight. The main measure: it does not depend on the wallet's size. |
| **Copy win rate** | Share of wallet-fortnights in which the copy made money. |
| **Median $ PnL** | The typical result, in dollars, if that wallet alone had its own $1,000 bankroll. |

**Reading the tables**
- **Top 20% / bottom 20%:** each week, wallets are ranked by the indicator. The copy returns of the highest 20% and lowest 20% are compared.
- **Weeks won:** in how many of the 10 weeks the better end beat the other. 10 of 10 means the indicator worked every single week; 5 of 10 means it is a coin flip.
- **Correlation:** −1 to +1. It measures how strongly a higher indicator goes with a higher copy return, across all 65,259 rows. Values around ±0.1 are the strongest any single indicator reached; ±0.03 or less is noise.

**Unless stated otherwise, all figures below are at 1¢ slippage**, the closest to what the paper bot has measured so far.

---

### 2. Finding 1: execution cost decides whether copying pays

#### Own result vs copy result, same trades

| | Wallet's own | Copy, 3¢ worse | Copy, 1¢ worse | Copy, same price |
|---|---|---|---|---|
| Return per $ | **+2.9%** | **−1.1%** | **+2.4%** | **+4.7%** |
| Fortnights in profit | 69% | 51% | 64% | 72% |
| Wallet won, copier lost | — | 18% of cases | 6% | 1% |

#### By the wallet's average entry price

| Average entry | Wallet's own | Copy at 3¢ | Copy at 1¢ | Copy at 0¢ |
|---|---|---|---|---|
| under 30¢ | +23.9% | **−7.8%** | +12.7% | +38.0% |
| 30–45¢ | +3.7% | −3.1% | +4.1% | +8.6% |
| 45–60¢ | +3.5% | −1.3% | +3.6% | +6.4% |
| 60–70¢ | +5.0% | −1.2% | +3.3% | +6.0% |
| 70–80¢ | +2.9% | −1.6% | +2.2% | +4.4% |
| 80–90¢ | +2.7% | −1.4% | +1.5% | +3.1% |
| 90–100¢ | +0.5% | −0.0% | +0.6% | +1.0% |

**Why this matters**
- At 3¢, every price style loses money for the copier. Only the near-certain 90¢+ buyers break even, and only because they lose so rarely.
- That is why the old model kept drifting toward 95¢ buyers. It was correctly reacting to a slippage assumption that is probably wrong.
- At 1¢, every style is profitable to copy, and low-price wallets are the most profitable.

**The paper bot's measurement so far:**
- 14 copies, average fill **0.06¢** worse than the target, all filled in full, typically 1.5–2.5 s after the target's trade.
- Two caveats:
  - 14 fills is far too few.
  - The paper bot does not yet model a real order's own latency or competition for the same liquidity.
- **Measuring real slippage per wallet, over 1–2 weeks of paper trading, is the most valuable next step.** Every other number in this report shifts with it.

---

### 3. Finding 2: what the old model was optimizing, and why it went wrong

- **Its target** was "will the next 14 days be *safe*": return ≥ 2%, drawdown ≤ 10% of bankroll, and no losing streak of 5+, all at 3¢ slippage.
- **What it learned from that target** was mostly "avoid anything that loses often". Under 3¢ slippage, the wallets that lose least are near-certain buyers and very-low-activity wallets. Those are rarely the ones that make the most money.
- **The hard rules were so strict** (sold before resolution ≤ 2%, longest losing streak ≤ 5, and others) that only **51 wallets** ever passed in 10 weeks: 89 wallet-fortnights out of 65,259.
- **Those few did well:** +8.4% at 1¢. But too few pass to copy at any useful scale.
- **The change I propose:** aim the model directly at **expected copy return at the measured slippage**, and keep only the hard rules that improve that return.

---

### 4. Indicator by indicator

The full table of all 64 indicators is in the appendix. The ones that matter are below, grouped by meaning.

#### 4a. Profit quality (the indicators you asked about)

| Indicator | Better end | Copy return, better 20% | Copy return, worse 20% | Weeks won | Verdict |
|---|---|---|---|---|---|
| **Wallet's own return on money in, 90d** (PnL ÷ cost) | ≥ 9.5% | **+6.9%** | +3.1% | **10 of 10** | Strong; use it |
| **PnL ÷ volume, 90d** (inverse of your Volume ÷ PnL) | ≥ 6.1¢ kept per $1 traded | **+6.3%** | +3.0% | **10 of 10** | Strong; use it |
| **Volume ÷ PnL** (profitable wallets only) | ≤ 10.75 (trades under $11 to earn $1) | **+8.2%** | +0.8% (≥ $248 traded per $1) | **10 of 10** | Strong; same information as the row above |
| Wallet's own return, 30d | ≥ 10% | +6.0% | +4.2% | 6 of 10 | Weaker than 90d: 30 days is noisy |
| **Total PnL, $** (all history we hold, up to 150 days) | — | +2.3% | +2.6% | 5 of 10 | **No value.** Measures size, not skill |
| Wallet's own PnL, 90d, $ | — | +2.4% | +2.5% | 5 of 10 | No value, same reason |
| **Cash in open positions, $** (cost of positions still open) | — | +2.4% | +1.9% | 8 of 10 | Weak |
| **Open positions ÷ daily volume** | ≥ 3.5 days of volume held open | **+6.6%** | +1.9% | **10 of 10** | Strong: wallets that hold positions rather than churn them |

> **"Cash Val" as Polymarket shows it** (the wallet's actual USDC balance) is not in the trade history, so it cannot be tested backwards. We can read it live from the chain for each wallet if you want it as a display field. What *can* be tested is the money a wallet has in open positions, shown above.

#### 4b. The copy replay of the last 30 days

| Indicator | Copy return, better 20% | Copy return, worse 20% | Weeks won |
|---|---|---|---|
| Copy return per $, last 30 days | +5.0% | +2.9% | 8 of 10 |
| Daily PnL slope of the copy, 30 days | +2.8% | +1.5% | **10 of 10** |
| Copy PnL ÷ copy drawdown | +1.9% | +0.7% | 8 of 10 |

These are the strongest single indicators by correlation (≈ +0.10) and very consistent from week to week. Even so, the size of the edge is modest.

#### 4c. Activity (your priorities: trades/day, active days)

| Indicator | Copy return, low 20% | Copy return, high 20% | Weeks low beat high |
|---|---|---|---|
| **Buys per day** | **+4.3%** (≤ 1.4/day) | +1.4% (≥ 20/day) | **10 of 10** |
| Fills per day | +4.2% | +1.4% | 10 of 10 |
| Volume traded, 90d | **+7.8%** (< $1.3k) | +1.6% (> $96k) | 8 of 10 |
| Days active of last 30 | +3.2% | +2.0% | 8 of 10 |

**The data contradicts "higher trades/day is better".**
- Very active wallets (scalpers, bots, market makers) live on thin margins per trade, and a copier's execution cost eats those margins.
- Their copies were profitable more often, but by much less.
- If you still prefer active wallets for practical reasons (more frequent signals), that is a legitimate choice. It should then be a stated preference, not a weight we pretend the data supports.

#### 4d. Risk and behaviour (your exclusions)

| Indicator | Copy return, low 20% | Copy return, high 20% | Fortnights in profit, low vs high |
|---|---|---|---|
| Copy drawdown ÷ bankroll | +3.1% | +2.0% | 85% vs 52% |
| Longest losing streak, 90d | +1.2% | **+3.7%** | 84% vs 50% |
| Sold under 95¢ before resolution | +2.3% | +2.6% | 78% vs 52% |
| Hedge rate | +1.9% | +2.6% | 77% vs 53% |
| **Share of PnL from maker rebates** | +2.2% | **+0.1%** | 72% vs 51% |
| **Win rate, 30d** | +5.9% | **+0.6%** | 48% vs 87% |
| Average entry price | +5.6% (< 49¢) | +1.0% (> 99.7¢) | 48% vs 93% |

**How to read this group:**
- Most risk indicators change *how often* a copy loses, not *how much it earns overall*.
- Low-drawdown, short-streak, high-win-rate wallets are smooth but earn little.
- Wallets with long streaks are mostly low-price buyers. They lose often and win big.
- **Exception: rebate earners.** Wallets with more than 5% of their PnL from maker rebates gave copiers essentially **zero** (+0.1%; the top group won 0 of 10 weeks). They are market makers, whose profit comes from being the maker, which a copier cannot reproduce. **This should become a hard exclusion.**

**This is the central trade-off for you to decide (section 9):** smooth and small, or bumpy and larger.

---

### 5. Your revised rules, tested

#### 5a. Each rule across all wallets (1¢, with 3¢ in brackets)

| Rule | Wallet-fortnights kept | Copy return | Fortnights in profit |
|---|---|---|---|
| No rule (all wallets) | 100% | +2.39% (−1.09%) | 64% |
| Hedge rate ≤ 5% | 66% | +2.12% (−0.52%) | 69% |
| Sold under 95¢ ≤ 5% | 52% | +2.09% (−0.20%) | 73% |
| B% ≤ 5% and D% ≤ 5% | 47% | **+3.92%** (−1.72%) | 54% |
| **All three of your rules** | 15% (≈ 1,000 wallets a week) | **+3.87%** (−0.55%) | 57% |
| … + longest streak, 90d ≤ 8 | 12% | +4.13% (+0.13%) | 58% |
| … + copy drawdown ≤ 20% | 8% | **+5.48%** (+1.39%) | 59% |
| … + active ≥ 15 of 30 days | 5% | +3.37% (−0.53%) | 58% |
| Current rules, as built | 0.1% (51 wallets in 10 weeks) | +8.45% (+4.58%) | 61% |

#### 5b. The thresholds differ by price style

You asked for each threshold to be "recommended by the model". A threshold cannot be learned from a single wallet's own history; there is only one value per wallet. What the data *can* give is a threshold per **price style**:
- **low:** buys mostly under 45¢;
- **mid:** 45–70¢;
- **high:** 70¢ and up.

Copy return, at 1¢, for wallets at or under the threshold vs over it:

| Rule | Low style | Mid style | High style |
|---|---|---|---|
| Sold under 95¢ ≤ 5% (**Y**) | **+12.3% vs +4.0%**: strongly helps | +3.4% vs +3.7%: no effect | +0.8% vs +1.4%: slightly hurts |
| Hedge rate ≤ 5% (**X**) | +5.2% vs +8.3%: hurts | **+4.3% vs +2.7%**: helps | +0.8% vs +1.6%: hurts |
| B% ≤ 5% (count) | +6.7% vs +7.2%: no effect | +3.6% vs +3.3%: no effect | **+2.2% vs +0.8%**: helps |
| D% ≤ 5% (dollars) | +6.8% vs +4.5%: helps | +3.6% vs +3.2%: small help | **+1.8% vs +0.9%**: helps |

**Suggested starting values for your review:**

| | Low style | Mid style | High style |
|---|---|---|---|
| **X** hedge rate | no limit | **≤ 5%** | no limit |
| **Y** sold under 95¢ | **≤ 5%** | no limit (or a loose 30%) | no limit |
| **B** buys at 95¢+ by count | no limit | no limit | **≤ 5%** |
| **D** buys at 95¢+ by dollars | **≤ 5%** | **≤ 5%** | **≤ 5%** |
| Rebates share of PnL (new) | **≤ 5%** | **≤ 5%** | **≤ 5%** |

The low-style figures rest on fewer wallets and some very large wins. They are the least certain numbers in this report.

---

### 6. Combining indicators: an honest out-of-sample test

**Method**
- On the **first 5 weeks only**, each indicator's weight was set to its correlation with copy return. Indicators under ±0.05 were dropped.
- Each wallet's score = Σ weight × (its percentile rank that week − 50%).
- The score was then applied, unchanged, to the **last 5 weeks**, which it had never seen.

**Weights learned (1¢)**
- **Positive:** copy return 30d +0.13, PnL slope 30d +0.12, copy PnL 30d +0.12, PnL ÷ drawdown +0.11, 10-day periods in profit +0.11, own return 30d +0.08, PnL ÷ volume +0.06, own return 90d +0.06, win rate +0.06.
- **Negative:** steadiness of the climb (R²) −0.09, Volume ÷ PnL −0.08, rebates −0.07, losing streaks −0.06, lottery-ticket buying −0.06, copies under the $1 minimum −0.05.

**Results on the test weeks** (36,825 wallet-fortnights):

| Selection each week | Wallet-fortnights | Copy return | In profit | Median $ (own $1,000 bankroll) |
|---|---|---|---|---|
| All wallets | 36,825 | +2.5% | 65% | +$1.80 |
| Top 50% by score | 18,414 | +2.9% | 76% | +$1.89 |
| Top 20% | 7,367 | +3.8% | 71% | +$6.68 |
| Top 5% | 1,844 | +6.8% | 64% | +$15.12 |
| **Top 25 wallets** | 125 | **+10.2%** | 71% | **+$37.26** |
| **Top 10 wallets** | 50 | **+8.4%** | 76% | **+$36.34** |
| Your three rules, then top 10% by score | 618 | +7.9% | 61% | +$5.21 |

**Two warnings**
- **The top-10 and top-25 rows rest on only 50–125 wallet-fortnights.** One or two big winners can move them a lot. The broad rows (top 5% and 20%) are the reliable ones, and they show the same direction.
- **A score trained on dollar PnL** instead of return picked near-certain buyers: 89% in profit but only +0.5% return. Training on **return per dollar** is the right choice.

---

### 7. About the z-score

You are right that it is an unnecessary number to show.
- **What it was:** the number of "typical gaps" a wallet sits above or below the average wallet. It was only an internal step to put dollars, percentages and counts on one scale before applying weights. It never compared the wallet against anything else.
- **What I propose instead:** each indicator is shown as a **percentile**: "this wallet is better than 82% of tracked wallets this week".
- **How the score would read:** Score = Σ weight × percentile points. Every line then reads as plain English, e.g. "PnL ÷ volume: better than 91% of wallets × weight 0.06 = +2.5 points".

---

### 8. Limits of this research

- **History is short.**
  - 10 weekly start dates in one market period (Sep–Nov 2026).
  - The same wallet appears in up to 10 overlapping rows.
  - The week-by-week "weeks won" counts are the best guard against this; prefer indicators that win 9–10 of 10.
- **The replay is idealized.**
  - Fixed slippage on every fill, with no limit on depth and no latency.
  - The real bot also skips buys over 80¢ and hedges, and pauses wallets. The replay does not.
- **Long holds are under-counted.** Positions still open 21 days after the start are left out, which favours fast-resolving wallets.
- **Dollar results come from a $1,000 bankroll per wallet** at that wallet's ratio, so some wallets are copied at 1:100+ and many of their small trades fall under $1. The median dollar figures are typical results, not the total for a portfolio.
- **Total PnL covers at most the 150 days of history we store**, not the wallet's lifetime PnL as Polymarket shows it.

---

### 9. Decisions for you

1. **Slippage.** Measure it for 1–2 weeks with the paper bot, per wallet, before final weights. Until then, should the model use **1¢** instead of 3¢?
2. **Target.** Replace "safe fortnight" with **expected copy return per $ over the next 14 days**?
3. **Smooth vs large.** Choose one:
   - **(a)** Maximize return. Accept bumpier wallets: low win rate, long streaks.
   - **(b)** Maximize return, subject to a minimum win rate (e.g. ≥ 55% of positions) and a drawdown cap sized to your bankroll.
   - **(c)** Keep favouring smooth wallets, accepting lower returns.
4. **Hard rules.** Accept or edit the per-style table in section 5b, including the new **rebates ≤ 5%** exclusion. Should the old streak and active-days rules become information only?
5. **Buys per day.** The data says fewer is better. Keep it as a data-driven weight, or set your own preference?
6. **Score display.** Percentiles × weights instead of z-scores (section 7)?
7. **Cash balance.** Add the wallet's live USDC balance (read from the chain) as a display field?

Once you set these, I will rebuild the model on the new target and show the before/after for the current Copy wallets and for 0xdb976ec8….

---

### 10. Your decisions, as applied (27 Nov 2026)

| # | Your decision | What now runs |
|---|---|---|
| 1 | Slippage: a scientific recommendation is wanted; no Polynode for now | The model assumes **1¢**. See 10a for why, and for how it will be replaced by measured values |
| 2 | Target = expected copy return | The model ranks by **expected copy return per $ over the next 14 days**. The old safe-fortnight model is kept only for bot C |
| 3 | Run (a), (b) and (c) side by side | **Three paper bots**, one tab each on the Paper bots page; each has its own copy list and its own $1,000 account |
| 4 | Accept the per-style table; streak and active-days rules for information only | Hard rules **X / Y / B / D / R** as in 5b. **S** (streaks), **M** (drawdown) and **A** (active days) are shown, never exclude |
| 4 | Cash must be enough to recover losses; never all-in | Each bot caps every buy at **5% of equity**, at most **10% of equity in one market**, and always keeps **20% of equity in cash**; all three can be changed per bot |
| 5 | Keep buys/day, but check again | Checked again (10b): the finding holds, so it stays a learned weight |
| 6 | Percentiles × weights | Every indicator is shown as "better than N% of wallets × weight = points"; no z-scores anywhere |
| 7 | Wallet cash from the chain | Every watched wallet's cash (**pUSD**, Polymarket's collateral since the 2026 exchange, plus any USDC.e) is read every 5 minutes |

**Bot rules**

| Bot | Suggested wallets |
|---|---|
| **A · Max return** | The 10 highest expected returns that pass the hard rules. No pause after losing streaks |
| **B · Return, guarded** | The same, among wallets with a 90-day win rate ≥ 55% and a 30-day copy drawdown ≤ 20% of the bankroll. Pauses a wallet after 4 losing copies in a row |
| **C · Smooth** | The 10 highest by the old safe-fortnight model. Pauses after 4 losses |

- Each list started with the model's suggestions. Use **Add** on a suggestion row, **Add all**, or **Remove from list** on a wallet's block.
- A wallet that fails a hard rule in the next daily model run is no longer bought; its open copies still follow its sells.

**The new model (v14), tested on weeks it had not seen**
- Trained on 71,637 wallet-fortnights at 1¢ slippage.
- Each week's picks come from a model trained only on earlier weeks whose results were already known.

| Selection each week | Copy return per fortnight |
|---|---|
| Every wallet | +2.5% |
| Top 20% by expected return | +5.7% |
| Wallets passing the hard rules | +6.4% |
| Passing, top 25 | +8.9% (125 wallet-fortnights) |
| Passing, top 10 | +8.5% (50 wallet-fortnights) |

**What to watch**
- At the top, the model's expected return levels off at about +14% for low-price-style wallets. Above that point it cannot tell wallets apart, so it orders them by their underlying score.
- Bots A and B are therefore mostly **low-style** wallets: buyers under 45¢, who lose often and win big. That is what the data rewards, and it is also the least certain group (section 5b). Bot C mixes in mid-style wallets.
- The three accounts will show over the coming weeks whether this holds.

#### 10a. Slippage: what it is made of, and the recommendation

**What slippage is made of.** A copy pays more than the wallet for three reasons:

1. **Their trade used up the best price.** When the wallet buys as a taker, it takes the cheapest asks. The copy buys from whatever is left.
2. **Delay.** The copy decides about 1.8 s after the wallet's block, the median on the public Polygon node. The book can move in between.
3. **Size against depth.** At 1:n, most copies are $1–50, small against the book. This part is usually tiny.

**What the paper bots measure.** Each bot walks the real order book at the moment it decides, so all three components are in its numbers. The one thing missing is competition from other copiers for the same asks.

**Measured so far:**
- 14 filled copies, about 0.06¢ worse than the wallet on average.
- But **10 of the 24 copyable buys found no ask at all** in the recorded book at the cap.
- Whether those 10 are gaps in our book feed or genuinely missed fills is not yet known. The bots now count them as skips ("nothing offered"), so they show up.

**Why 1¢ for now:**
- Each 1¢ of slippage costs about 1.7 points of copy return (section 2).
- The break-even for the average wallet is near 2¢.
- 1¢ sits well above everything measured so far, yet below the point where every price style turns negative.
- It is deliberately conservative until real data replaces it.

**How it gets replaced** (once the bots have 1–2 weeks of fills):
- **Slippage per price style** = the dollar-weighted average of (copy fill − their price) over filled buys, plus the cost of missed fills, counted as the move over the next minute.
- **Per wallet,** shrunk toward its style: wallet estimate = (n × the wallet's own average + 20 × the style's average) ÷ (n + 20), where n is the wallet's number of filled copies. A wallet with few copies keeps the style's figure.
- **Retrain** when a style's measured value differs from 1¢ by more than 0.5¢. A full rebuild and retrain takes about 10 minutes and does not stop the tracker.

**Polynode, or any faster feed.** It shortens only component 2, the delay. Every bot decision records the seconds between their block and our decision. After 1–2 weeks we can test whether slippage grows with that delay:
- If it does, a faster feed pays for itself.
- If it is flat, it does not.
- Until that test is run, paying for it is not justified.

#### 10b. Buys per day, checked again

The question: is "fewer buys/day is better" just standing in for price style, bet size or profit quality?

| Within… | Low-activity 20% | High-activity 20% | Weeks low won |
|---|---|---|---|
| Low style | +12.1% | +0.6% | 10 of 10 |
| Mid style | +4.3% | +2.3% | 7 of 10 |
| High style | +1.5% | +0.8% | 10 of 10 |
| Smallest third by bet size | +24.7% | +5.5% | 8 of 10 |
| Middle third by bet size | +4.5% | +1.3% | 9 of 10 |
| Largest third by bet size | +3.1% | +1.1% | 8 of 10 |
| Best third by PnL ÷ volume | +7.1% | +2.6% | 10 of 10 |

- After removing the effect of PnL ÷ volume, 90-day return, price style and bet size, the correlation is still −0.056. Without that adjustment it is −0.052.
- It is the same in the first five weeks (−0.044) and the last five (−0.061).
- **The effect is real and independent of the others.** It stays a learned weight.

#### 10c. An outage found while doing this

- Since about 06:20 UTC today, Polymarket's market API (gamma-api) has refused every request from this server's IP with HTTP 403.
- **Effect:** the model job failed on about 10,000 wallets, and the tracker's copy checks have stopped (its error count is rising).
- **Fallback:** the model job, the paper bots' settlement and the live view's market titles now use Polymarket's CLOB API when gamma refuses.
  - CLOB has no resolution time, so a resolved market is dated when we first saw it resolved. That date is never earlier than the truth, so there is no look-ahead.
- **The tracker** still runs its old code and gets the fallback only at its next restart. It was not restarted, as you asked.

#### 10d. Why not every selected wallet is profitable (checked 27 Nov, evening)

**1. The bots have barely started.**
- After 3.7 hours, bot A had made 3 buys and most listed wallets had not traded at all.
- The model favours low-activity wallets (10b), so signals are slow to arrive. Nothing can be judged from a few hours.

**2. Even when the model works, about 4 in 10 picked wallets lose in any fortnight.** On weeks the model had not seen:

| Pick each week | Wallet-fortnights in profit | Typical wallet (median) | Worst 10% | Best 10% | Weeks the whole pick made money |
|---|---|---|---|---|---|
| Passing the rules, top 10 | 62% | +5.1% | −60% | +64% | 4 of 5 (one week −13%) |
| Passing the rules, top 25 | 61% | +4.9% | −50% | +51% | 4 of 5 (one week −16%) |
| **All wallets passing the rules** | 60% | +3.5% | −26% | +36% | **5 of 5 (+4% to +7% every week)** |

- "Every selected wallet profitable" is not achievable with any model: single wallet-fortnights are very noisy. What can be made reliable is the **portfolio**.
- **Breadth is what made it reliable.** The whole passing set made money every week; the top-10 picks swung between −13% and +64%. Diversifying across many wallets is the same principle as never going all-in.

**3. The honest weak point: inside the passing set, the model's score barely ranks wallets.**
- The model's measured advantage (+6.4% vs +2.5% for all wallets) comes almost entirely from **the hard rules**.
- Among wallets that pass them, the score's rank correlation with the copy return was **0.00** when trained on all wallets.
- The top 20% by score did worse than the bottom 20% in 4 of 5 weeks.
- Trained only on passing wallets, the correlation was +0.07 and the top 20% won 3 of 5 weeks. That is better, but weak.
- The top-25 figure in the table above (+8.9%) rests on 125 wallet-fortnights and is **mostly noise**. Treat it as not proven.

**4. Single indicators that do rank inside the passing set**, the top 20% against the bottom 20%, over 10 weeks:

| Indicator | Top 20% | Bottom 20% | Weeks the better end won |
|---|---|---|---|
| Wallet size (copy ratio 1:n higher) | +5.5% | +1.5% | 10 of 10 |
| Losing streaks per 100 positions (more) | +8.0% | +3.3% | 10 of 10 |
| Open positions ÷ daily volume (more) | +7.2% | +4.6% | 9 of 10 |
| Bet-size variation (more) | +6.4% | +2.6% | 9 of 10 |
| Win rate, 90d (**lower**) | +6.8% | +3.3% | 9 of 10 |

These are the "lose often, win big" wallets again. The edge per indicator is real but modest (2–5 points).

**5. A display bug, found and fixed.**
- The bots' order books could keep a stale bid. A 1¢ share was briefly marked at 50.5¢, which showed **+$123 unrealized** on a $2.50 bet.
- Fixed: stale levels are now dropped using the best bid and ask that Polymarket sends with every book change, and a crossed book is no longer used for marking.
- Cash and realized P&L were never affected.

**Answer: the requirements are sufficient; the model is not wrong, but it is weaker at picking the top 10 than it looked.**
- The rules work: they doubled the return.
- The ranking inside the passing set is close to noise with 10 weeks of data.
- **Recommendation:**
  1. Copy **more wallets with smaller amounts each**, about 30 per bot instead of 10.
  2. Retrain the ranking only on wallets that pass the rules.
  3. Judge the bots on 2–4 weeks of portfolio P&L, not on single wallets.

---

### 11. Each wallet's history over time: the copy model (28 Nov 2026)

**What you asked for:** judge each wallet on its whole history, not on averages. That means its PnL over 7, 14, 30, 40 and 60 days; whether its weeks have turned profitable and stayed so; how active it is and whether that is rising; its win rate and trend; and its age.

**What was built.** About 60 trajectory indicators, computed for every wallet at every past week from trades before that week only:
- **Results:** realized PnL, return, win rate and positions finished, over 7/14/30/40/60 days.
- **Weekly curve:** profitable weeks of the last 4 and 8, the current run of profitable weeks, PnL before that run ("lost first, then profitable"), worst and best week, and the trend and steadiness of weekly PnL.
- **Daily:** share of days in profit, longest pause, slope and steadiness of the 30-day curve.
- **Activity:** active days and trades per window, and their trend (last 14 days vs the 14 before).
- **Age:** account age, days since the first trade, and the delay from creation to the first trade.

(The one-off analysis scripts were removed on 30 Nov 2026; their results are in this document.)

**Your scenarios as single filters** (72,293 wallet-fortnights, copy at 1¢):

| Scenario | Copy profitable | Copy return | Typical $ |
|---|---|---|---|
| Everyone | 64% | +2.4% | +$1.70 |
| Active 25+/30 days and profit in each of the last 4 weeks | 73% | +1.8% | +$2.70 |
| … and 30-day PnL ≥ $1,000 | 67% | +2.6% | +$18.30 |
| Lost first, then 3+ profitable weeks in a row | 81% | +1.8% | +$1.10 |
| New wallet (first trade under 7 days ago) | 59% | +2.5% | +$10.80 |

- Each idea raises how often a copy profits. On its own, though, it mostly selects favourite-buyers who earn little per $.
- New wallets are no worse than old ones.

**All indicators read together.** Gradient-boosted trees combine the trajectory indicators with the earlier ones:
- one model gives the **chance that the copy ends in profit**;
- one gives the **typical return per $** (the median, so a few huge wins don't drive it);
- one gives the **typical $ result** at the bankroll.

Wallets are ranked by chance × typical return. Model v15 on the 5 weeks it had not seen:

| Picked each week | Copied at a profit | Typical $ each | Weeks the picks made money |
|---|---|---|---|
| Top 10 | **92%** | +$180 | 5 of 5 |
| Top 25 | **86%** | +$101 | 5 of 5 |
| Top 25 passing the hard rules | **90%** | +$138 | 5 of 5 |
| Every wallet | 64% | +$1.70 | 5 of 5 |

The old percentile model managed 78% for its top 25. Profit was told apart from loss with an AUC of 0.73.

**What the picks look like** (the typical pick):
- active 28 of 30 days;
- profitable in all of the last 4 weeks;
- 30-day win rate 76%;
- 30-day PnL about $2,700;
- average bet about $70;
- buying mostly at low and mid prices.

**Rules X and Y became information only.**
- The model's best picks that failed X (hedging) or Y (sold under 95¢) were still copied at a profit 90–95% of the time.
- Picks failing D (95¢+ buys by dollars) earned only +6.6%, so **D stays a hard rule**, as do B and R.

**What changed in the running system**
- Every wallet now has three numbers: the **chance of profit**, the **typical return** and the **typical $**.
- Each wallet's panel shows its track record (7/14/30/60 days, profitable weeks, pauses, age) and **"Why this chance"**: the 6 indicators that moved its chance most, each in points of chance.
- "Copy" status needs a chance of profit of **60%+** and a typical return above 0.
- Bots A and B rank by chance × typical return, and their accounts were restarted at $1,000. Bot C keeps the old model as the baseline.

**Caveats**
- The returns assume a 1¢ fill on every copy and unlimited liquidity, so real results will be lower.
- What to trust is the ordering and the share copied at a profit. The paper bots now measure the rest.
- Market categories (for specialists such as weather traders) are not in the model yet. Polymarket throttled the bulk tag fetch, so it will be resumed at a gentler pace.
- Linking rotated wallets to the same trader is not built yet.

---

### Appendix: every indicator against copy return

Sorted by strength at 1¢. **Correlation** runs from −1 to +1: positive means a higher value went with a higher copy return. **Top 20% / bottom 20%** are the copy returns of the wallets with the highest and lowest values of the indicator, averaged over the 10 weeks. Exact duplicates of a listed indicator are left out.

| # | Indicator | Correlation at 1¢ | at 3¢ | at 0¢ | Top 20% → copy return | Bottom 20% → copy return | Weeks top beat bottom |
|---|---|---|---|---|---|---|---|
| 1 | Copy return per dollar, 30d | +0.109 | +0.184 | +0.024 | +5.0% | +2.9% | 8 of 10 |
| 2 | Copy PnL ÷ drawdown | +0.104 | +0.242 | -0.026 | +1.9% | +0.7% | 8 of 10 |
| 3 | Daily PnL slope, 30d | +0.100 | +0.181 | +0.015 | +2.8% | +1.5% | 10 of 10 |
| 4 | 10-day blocks in profit | +0.099 | +0.250 | -0.034 | +2.3% | +2.1% | 7 of 10 |
| 5 | Copy PnL 30d ÷ bankroll | +0.098 | +0.180 | +0.014 | +2.8% | +1.5% | 10 of 10 |
| 6 | Volume ÷ PnL, 90d (profitable wallets only) | -0.082 | +0.060 | -0.172 | +0.6% | +8.2% | 0 of 10 |
| 7 | Worst single loss ÷ 90d profit | +0.078 | +0.027 | +0.086 | +2.2% | +2.5% | 3 of 10 |
| 8 | Share of PnL from rebates | -0.071 | -0.172 | +0.012 | -0.0% | +2.4% | 0 of 10 |
| 9 | Wallet's own return, 30d | +0.066 | +0.002 | +0.111 | +6.0% | +4.2% | 6 of 10 |
| 10 | Steadiness of the climb (R²) | -0.065 | +0.010 | -0.092 | +0.9% | +2.9% | 0 of 10 |
| 11 | Fills per day | -0.056 | -0.170 | +0.041 | +1.4% | +3.9% | 0 of 10 |
| 12 | Buys per day | -0.052 | -0.149 | +0.030 | +1.4% | +4.1% | 0 of 10 |
| 13 | Buy dollars too small to copy | -0.047 | -0.174 | +0.063 | +5.3% | +2.6% | 5 of 10 |
| 14 | Sold before resolution share | -0.045 | -0.201 | +0.089 | +2.1% | +2.8% | 7 of 10 |
| 15 | Buy dollars under 10¢ | -0.042 | -0.202 | +0.093 | +6.0% | +1.6% | 9 of 10 |
| 16 | Open positions ÷ daily volume | +0.039 | -0.044 | +0.091 | +6.6% | +1.9% | 10 of 10 |
| 17 | Partly sold share | -0.035 | -0.169 | +0.081 | +2.2% | +2.6% | 5 of 10 |
| 18 | PnL ÷ volume, 90d (profit per $ traded) | +0.034 | -0.049 | +0.091 | +6.2% | +3.0% | 10 of 10 |
| 19 | Longest losing streak, 30d | -0.033 | -0.216 | +0.092 | +3.6% | +1.1% | 9 of 10 |
| 20 | Volume traded, 90d ($) | -0.033 | -0.094 | +0.012 | +1.6% | +7.0% | 2 of 10 |
| 21 | Wallet's own return on money in, 90d | +0.033 | -0.054 | +0.095 | +6.9% | +3.1% | 10 of 10 |
| 22 | Finished positions, 30d | -0.032 | -0.066 | -0.005 | +2.0% | +4.6% | 0 of 10 |
| 23 | X1 hedged markets | -0.032 | -0.192 | +0.086 | +1.8% | +2.6% | 4 of 10 |
| 24 | Copy drawdown ÷ bankroll | -0.030 | -0.198 | +0.095 | +1.9% | +3.6% | 7 of 10 |
| 25 | Copy edge (win rate − entry − slippage) | +0.030 | +0.019 | +0.057 | +4.5% | +2.0% | 9 of 10 |
| 26 | Win rate 10d − 90d | +0.029 | +0.061 | +0.002 | +1.9% | +2.9% | 1 of 10 |
| 27 | Buys at 95¢+ by dollars (D%), 90d | -0.028 | +0.163 | -0.160 | +0.7% | +4.3% | 1 of 10 |
| 28 | Longest losing streak, 90d | -0.028 | -0.204 | +0.092 | +3.8% | +1.2% | 10 of 10 |
| 29 | Buys at 95¢+ by count (B%), 90d | -0.027 | +0.166 | -0.160 | +0.7% | +4.3% | 1 of 10 |
| 30 | Hedge rate (hedged markets ÷ markets), 90d | -0.024 | -0.182 | +0.094 | +2.7% | +1.7% | 6 of 10 |
| 31 | Bet after loss ÷ after win | +0.024 | +0.019 | +0.022 | +2.8% | +2.0% | 9 of 10 |
| 32 | Bet size now vs its normal | +0.023 | +0.008 | +0.029 | +2.0% | +1.9% | 6 of 10 |
| 33 | Positions sold under 95¢ before resolution, 90d | -0.023 | -0.202 | +0.121 | +2.6% | +2.5% | 6 of 10 |
| 34 | Streaks of 4+, 90d | -0.022 | -0.191 | +0.092 | +2.3% | +1.4% | 9 of 10 |
| 35 | Win rate 30d, lower bound | +0.021 | +0.199 | -0.103 | +0.6% | +6.0% | 0 of 10 |
| 36 | Edge after slippage, 90d | +0.018 | +0.003 | +0.051 | +4.3% | +1.8% | 10 of 10 |
| 37 | X6 days traded of 30 | -0.016 | -0.013 | -0.011 | +2.4% | +3.0% | 3 of 10 |
| 38 | Averaged down share | -0.016 | -0.165 | +0.086 | +2.4% | +2.4% | 8 of 10 |
| 39 | Day-to-day money variation | +0.016 | -0.086 | +0.085 | +3.4% | +0.9% | 10 of 10 |
| 40 | Days of history | -0.014 | +0.017 | -0.033 | +2.7% | +2.6% | 2 of 10 |
| 41 | Wallet's own PnL, 90d ($) | +0.014 | -0.061 | +0.068 | +2.4% | +2.5% | 5 of 10 |
| 42 | Slope 10d − 30d | +0.013 | +0.019 | +0.002 | +2.3% | +2.2% | 6 of 10 |
| 43 | Pace now ÷ its normal | -0.013 | -0.085 | +0.044 | +1.6% | +4.7% | 0 of 10 |
| 44 | Highest average entry | -0.012 | +0.158 | -0.137 | +1.0% | +4.9% | 1 of 10 |
| 45 | Money in open positions now ($, cash-value proxy) | +0.012 | -0.074 | +0.068 | +2.4% | +1.9% | 8 of 10 |
| 46 | Active days (buys), 30d | -0.012 | -0.001 | -0.014 | +2.3% | +3.0% | 2 of 10 |
| 47 | Streaks of 3+ per 100 | -0.012 | -0.189 | +0.109 | +3.0% | +1.2% | 7 of 10 |
| 48 | Merges/splits, 90d | -0.007 | -0.060 | +0.030 | +0.0% | +0.0% | 0 of 0 |
| 49 | Entry price now vs its normal | -0.006 | -0.028 | +0.005 | +1.6% | +2.7% | 2 of 10 |
| 50 | Room above the minimum order | -0.006 | +0.099 | -0.089 | +1.8% | +5.1% | 0 of 10 |
| 51 | Buy dollars above 70¢ | -0.006 | +0.188 | -0.147 | +0.6% | +4.6% | 1 of 10 |
| 52 | Win rate 10d − 30d | +0.006 | +0.034 | -0.014 | +2.0% | +3.1% | 1 of 10 |
| 53 | Total PnL, all history we hold ($) | +0.006 | -0.071 | +0.064 | +2.3% | +2.6% | 5 of 10 |
| 54 | Bet size variation | +0.005 | -0.136 | +0.111 | +3.3% | +1.0% | 10 of 10 |
| 55 | Hours since last buy | +0.004 | +0.031 | -0.018 | +3.4% | +2.1% | 9 of 10 |
| 56 | Peak money tied up ÷ bankroll | +0.003 | -0.092 | +0.070 | +2.0% | +11.3% | 6 of 10 |
| 57 | Bet size range (90th ÷ 10th) | -0.003 | -0.138 | +0.103 | +2.2% | +1.5% | 8 of 10 |
| 58 | Largest ÷ median bet | +0.003 | -0.149 | +0.115 | +3.1% | +0.7% | 10 of 10 |
| 59 | Average entry price | +0.003 | +0.210 | -0.153 | +0.9% | +5.3% | 1 of 10 |
| 60 | Average buy size ($) | +0.003 | -0.000 | -0.006 | +1.9% | +6.3% | 4 of 10 |
| 61 | Copy ratio 1:n at $1,000 | -0.002 | -0.075 | +0.045 | +1.9% | +2.5% | 5 of 10 |
| 62 | Wins one loss wipes out | -0.002 | +0.173 | -0.121 | +0.6% | +3.2% | 0 of 10 |
| 63 | Buys after a loss ÷ after a win | -0.001 | -0.056 | +0.038 | +2.4% | +2.2% | 5 of 10 |
| 64 | Worst streak loss ÷ bankroll | -0.001 | -0.153 | +0.100 | +2.4% | +3.3% | 7 of 10 |

*Reproduce:* the one-off scripts (research/m0112_pnl/) were removed on 30 Nov 2026; this section records their method and results.

---

# Part 3 — Review of the 28 Nov picks

## Why the bots' wallets look weak — review of the 28 Nov 2026 picks

All numbers below are from the model database as of 28 Nov 2026. "Copy" means a replay of copying the wallet at its ratio with
**$1,000 per wallet, $1 minimum order, 1¢ slippage**, ratio at most 1:100 (your current test conditions). "Own" is the
wallet's own result.

### 1. Short answer

You are right about most of the list. **15 of the 19 wallets on the three bots fail at least one of these basic checks:**

| Check | What it means | Wallets that fail |
|---|---|---|
| Big enough to matter | average bet in the last 30 days ≥ $75 | 12 of 19 (average bets of $3–$73) |
| Long enough record | trading for ≥ 45 days | 5 of 19 (6, 16, 25, 34 and 37 days) |
| Not one lucky week | best week ≤ 50% of all-time PnL | 9 of 19 (54%–100%) |

Only 4 of the 19 pass all three: 0xcfed7cbc, 0xe0ec87e9, 0x6f2ee135 and 0xf8e40953.

These failures come from **how the target was defined**, not from bad data:

1. **The model was trained to predict "will copying it end the next 14 days above $0", not "will it make significant money".**
   A wallet that makes +$5 counts as a success, the same as one that makes +$5,000. Wallets that bet $3–$15 a time are copied at
   1:1, so their copy equals their own trading. They win often in small amounts, so they score high on that target.
2. **The ranking is per dollar (return), not in dollars.** Chance × typical return favours a wallet that turns $50 into $60 over
   one that turns $5,000 into $5,600. Nothing in the ranking rewards size, so tiny wallets are not pushed down.
3. **No floors on age, size or how the profit is spread.** The model *sees* these indicators (trading age, best week, average
   bet), but it only weighs them. Nothing forces a pick to be old enough or steady, and a high win rate outweighs a short record.
4. **Bot C uses the older model, which is worse.** Its "safe fortnight" target rewards wallets that *don't lose*: small,
   cautious, low-activity wallets. Its top 10 are separated by only 3.4 points (58.9%–62.3% predicted chance), so that list is
   close to arbitrary. 9 of its 10 wallets fail a check above.
5. **Bots A and B hold the same 10 wallets.** B's extra guards (90-day win rate ≥ 55%, drawdown ≤ 20%) are passed by all of A's
   top picks, so B adds nothing.

### 2. Wallet by wallet

`Bots` = which bots list it. `$` columns are the wallet's own PnL. `Copy 30d` = replayed copy PnL / dollars put in at its ratio.

| Wallet | Bots | 1:n | Avg bet | Age (days) | Own 7d | Own 30d | Own all-time | Best week share | Copy 30d | Win 30d | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0xcfed7cbc | A B | 38 | $454 | 63 | $4,008 | $11,885 | $21,447 | 19% | +$282 / $913 | 87% | **solid** |
| 0xe0ec87e9 | A B | 6 | $220 | 137 | $1,612 | $24,618 | $43,317 | 30% | +$3,981 / $6,078 | 69% | **solid**, very active (1,090 trades/30d) |
| 0x6f2ee135 | A B | 5 | $98 | 152 | $307 | $1,495 | $4,492 | 18% | +$290 / $622 | 80% | ok, small |
| 0x43cd4415 | A B | 23 | $755 | 140 | $15,333 | $25,198 | $27,880 | 55% | +$868 / $1,853 | 83% | mostly one week |
| 0x572e9ea1 | A B | 3 | $25 | 80 | $0 | $574 | $2,509 | 23% | +$189 / $468 | 92% | micro, quiet last week |
| 0x44d370d2 | A B | 12 | $35 | 152 | $259 | $564 | $1,089 | 24% | +$46 / $391 | 93% | micro |
| 0x4e14c39a | A B | 1 | $9 | 140 | $11 | $125 | $199 | 35% | +$119 / $239 | 82% | **micro: $199 in 140 days** |
| 0x600c8565 | A B | 1 | $10 | 46 | $60 | $117 | $158 | 38% | +$114 / $398 | 88% | **micro** |
| 0xe481101a | A B | 3 | $43 | 145 | $488 | $916 | $1,411 | 35% | +$300 / $999 | 81% | micro |
| 0xf8e40953 | A B C | 27 | $345 | 151 | $1,332 | $9,538 | $17,223 | 22% | +$322 / $534 | 92% | **solid** |
| 0x73bbbcaf | C | 39 | $898 | 83 | $16,494 | $25,554 | $30,407 | 54% | +$560 / $1,076 | 85% | half its profit came in the last week |
| 0x1a67a88b | C | 1 | $73 | 34 | $19 | $676 | $810 | 55% | +$553 / $390 | 88% | young, small |
| 0xefcab091 | C | 2 | $16 | 73 | $151 | $277 | $736 | 33% | +$132 / $382 | 93% | micro |
| 0x3d02b3bb | C | 2 | $36 | 25 | $208 | $562 | $562 | 54% | +$238 / $746 | 77% | young, micro |
| 0x3ae03323 | C | 1 | $3 | **6** | $367 | $367 | $367 | **100%** | +$255 / $51 | 75% | **6 days old, $3 bets, 8¢ lottery entries: should never be listed** |
| 0x9b14ffa5 | C | 1 | $7 | 37 | $11 | $193 | $186 | 58% | +$176 / $214 | 82% | micro |
| 0x5aaf0a3b | C | 1 | $6 | 151 | $233 | $309 | $416 | 56% | +$274 / $165 | 58% | micro |
| 0x82afb674 | C | 1 | $15 | 16 | $59 | $110 | $110 | 54% | +$87 / $124 | 80% | young, micro |
| 0xdda247bd | C | 18 | $962 | 139 | $969 | $18,089 | $18,447 | **83%** | +$981 / $1,266 | 85% | one big run; 62% of its buys copy at under $1 |

Two things stand out:

- **The micro wallets do make a copy profit**, but in tiny amounts: the $9-bet wallet 0x4e14c39a made $119 in 30 days of
  copying, and that is the whole of what it can ever give you at 1:1. You can't scale them up: they already copy at 1:1.
- **The A/B list has 4 wallets that pass the checks and 6 that don't** (5 micro wallets and 0x43cd4415, which made 55% of its profit in one week). That matches what you see on future.news.

### 3. Your wallets, for comparison

You named two wallets in this project; the eight in your old simulation are not stored here (send them and I'll add them).

| Wallet | What it is | Why the bots don't hold it |
|---|---|---|
| 0x2c335066 | A whale: $8.3M all-time PnL on $853M volume, $47,410 average bet, $9.2M cash, 709,610 trades, 416 days old | The tracker's first screen dropped it: it buys at 99.8¢ (rule C7a), so the model never saw it. Even so, its open money is far beyond $1,000 × 100: **it can't be copied in your setup.** |
| 0xdb976ec8 | Active: $51,596 own PnL in 30 days, 1,368 trades/30d, $179 average bet, 152 days old | Needs 1:105 to fit $1,000 (over your 1:100). Its copy at 1:105 made only +$63 on $574 in 30 days, 54% win rate; chance of profit 64%, safe-fortnight 10%. Its own profit is large, **but most of it does not come through to a small copy**. Its all-time PnL ($41,042) is lower than the last 30 days: it lost money before. |

This is the core tension: **wallets with large PnL are usually too large to copy with $1,000 at 1:100, or their profit doesn't
come through to a copy** (it comes from size, speed, 95¢+ buys or market making). Wallets small enough to copy at 1:1 are often
the micro wallets above. The good picks sit between the two: peak open money $5k–$100k, average bet $75–$1,000.

### 4. What a different selection would have done (test on past weeks)

At each past weekly date I picked 10 wallets with each rule, using only data before that date, among wallets that pass the hard
rules and need at most 1:100. I then measured the next 14 days of copying ($1,000 each). Last 5 weeks / all 10 weeks:

| Rule | Win % | Return | Median $ per wallet | Mean $ | Weeks up |
|---|---|---|---|---|---|
| Every eligible wallet (baseline) | 58 / 57 | 6.8% / 5.9% | $4 / $3 | $102 / $82 | 5/5, 10/10 |
| **Current model's top 10** (stored test, last 5 weeks only) | **92** | **43.8%** | **$180** | — | 5/5 |
| Micro wallets (avg bet < $75), best return | 50 / 47 | 117% / 51% | **$0 / −$2** | $169 / $93 | 5/5, 8/10 |
| Young wallets (< 45 days), best return | 58 / 57 | 73% / 43% | $9 / $9 | $289 / $200 | 5/5, 8/10 |
| Biggest 30-day PnL, nothing else | 58 / 58 | 5.2% / 4.0% | $114 / $92 | $325 / $207 | 5/5, 8/10 |
| "Significant" ¹ → biggest 30-day PnL | 52 / 62 | 3.4% / 6.0% | $18 / $93 | $201 / $307 | 4/5, 9/10 |
| **"Significant" ¹ → best PnL ÷ volume** | 58 / 65 | 27.5% / 20.5% | **$251 / $241** | **$1,515 / $978** | 5/5, 9/10 |
| "Steady" ² → biggest 30-day PnL | 64 / 65 | 6.9% / 7.0% | $106 / $169 | $400 / $374 | 5/5, 8/10 |
| **"Steady" ² → best own return 90d** | **80 / 76** | 47.1% / 27.4% | $141 / $118 | $343 / $290 | 5/5, 9/10 |

¹ 30-day PnL ≥ $5,000, 3+ of the last 4 weeks up, trading 60+ days, best week ≤ 40% of all-time PnL, 15+ active days in 30.
² 30-day PnL ≥ $1,000, 3+ of the last 4 weeks up, trading 45+ days, best week ≤ 50% of all-time PnL, 12+ active days in 30.

What this shows:

- **Micro and young wallets give you almost nothing in dollars**: a median of $0 and $9 per fortnight. Their high "return"
  comes from a few lucky hits on tiny amounts. Your complaint is confirmed by the outcomes, not only by how they look.
- **"Biggest PnL" alone is not the answer either**: median $92–$114, a 4–6% return. A big trader's profit mostly does not come
  through to a copy.
- **The best dollar results come from significant, steady wallets ranked by efficiency** (PnL per $ traded): a median of
  $241–$251 per wallet per fortnight, and the largest means. They win less often (58–65%), but the wins are large.
- **The current model's top 10 did well in that test** (92% profitable, median $180), but that test did not apply your 1:100
  limit and reports the median only. Today's list still holds 6 wallets that the outcomes above say give almost nothing in
  dollars. The model is worth keeping, with floors added, not used as it is.

Limits: 5–10 weeks is a short history (one market regime); "weeks up" counts the 10 picks together; the rules above were
designed after looking at the data once, so the true future result will be somewhat lower.

### 5. What I propose (nothing changed yet)

1. **Hard floors for every bot:** average bet ≥ $75 over 30 days, trading ≥ 45 days, best week ≤ 50% of all-time PnL,
   at least 12 active days in 30. This removes 15 of the 19 current wallets, 0x3ae03323 first.
2. **Give each bot a different job, so you compare three real strategies:**
   - **A — model:** the copy model as now, after the floors.
   - **B — significant PnL:** the "significant" filter, ranked by PnL ÷ volume (best dollar results in the test).
   - **C — steady:** the "steady" filter, ranked by own return over 90 days (best win rate in the test), replacing the old
     safe-fortnight model.
3. **Retrain the model on dollars, not only "above $0"**: rank by typical $ per fortnight instead of return per $, so a wallet
   can't rank high on $10 of profit.
4. **Your wallets:** send the eight from your simulation, and I'll run the same report on them and add them to the comparison.

After 1–2 I'd reset the three paper bots so the test starts clean under your conditions.

---

# Part 4 — COPY-M0112 v2 plan (29 Nov – 1 Dec 2026)

## COPY-M0112 v2: plan for finding wallets worth copying

Draft, 29 Nov 2026 (updated with the copy-curve test the same day). Nothing in this plan is built yet. Each stage ends with a review by you before the next one starts.

### 1. Goal

**Copy the trades of wallets with large daily, weekly, monthly and total PnL, to get similar returns at your size.**

That turns into one measurable question for every wallet, asked again every day:

> If I had copied this wallet (or the trader behind it) over the next 14 days, at a ratio between 1:1 and 1:100 with $1,000,
> how many dollars would I have made, and how sure can we be of that?

Everything below is either input to that question, or a guard against the cases where the answer can't be trusted.

**What "stable profit" can and cannot mean.** No method can *guarantee* profit: a good trader can still have a bad fortnight,
and a strategy can stop working. What the plan can do is (a) measure each wallet's expected copy result in dollars, (b) state
how much evidence stands behind it, (c) check it on weeks the model never saw, and (d) keep your account safe with the
never-all-in limits whatever a wallet does.

### 2. Principles

1. **Cover every wallet and every trade.** Old or new, big or small, no wallet is dropped before it is looked at.
   Today the tracker sees only wallets that trade while it runs, and only 25,161 of 74,282 have their fills stored.
2. **Judge the trader's *current* way of trading, not the account's lifetime total.** A wallet that lost heavily while
   learning and has been steadily profitable for 30 days is a good wallet, even if its all-time PnL is small.
3. **Judge the trader, not the address.** Wallets that belong to the same trader are linked and judged together.
4. **Exclude only what can't be copied.** Behaviour that looks risky (hedging, all-in bets) is studied and measured, not
   banned. A wallet is excluded only when copying it can't work at your size or speed.
5. **Rank in dollars at your size**, not in % or win rate alone. This fixes the micro-wallet problem found in the
   picks review (Part 3).
6. **Every indicator earns its place** by its effect on copy PnL in weeks the model didn't see.
7. **Your own account never goes all-in, and risk is limited per wallet, not per bet.** Each copied wallet has its own
   allocation ($1,000) and can never lose more than that. Account-wide guards: 20% kept in cash, and a limit on total money
   in one market across all wallets. A single copy is cut only when the target's bet is far outside its own history (e.g.
   more than 3× its previous largest). The old 5%-per-buy cap is to be dropped: it cut copy profit by 60% in the 29 Nov test
   (stage 4). Copies under $1 are rounded up to $1, so every position is copied.

### 3. Stages

| Stage | What it does | Output |
|---|---|---|
| 0 | Complete data: every wallet, every trade, deposits, withdrawals, market categories | Full per-wallet history |
| 1 | Per-wallet timeline: activity and PnL curves over time | Trajectory indicators |
| 2 | Strategy profile: how the wallet trades (directional, hedge, martingale, all-in, specialist, market maker…) | Strategy type + its measures |
| 3 | Link wallets to traders: rotated wallets, shared deposit wallets | Trader groups |
| 4 | Copy replay at your conditions, per wallet and per trader | Copy $ and % per period |
| 5 | Model: expected copy $ over 14 days and the chance of profit, with reasons | Score per wallet |
| 6 | Classification: Copy list / Observation list / Excluded | Three lists, with reasons |
| 7 | Verification: tests on unseen weeks, then forward on the paper bots | Go / no-go per list |

#### Stage 0 — Complete the data

| Gap today | What to do | How |
|---|---|---|
| Wallets are found only from the live trade feed and leaderboard | Find **every address that ever traded** on Polymarket | Read the exchange contracts' "order filled" records on Polygon from launch, in block ranges (the live view already decodes these) |
| Fills stored only for 25,161 candidates | Store fills for **all** wallets, not only those passing the first filter | Data API per wallet, newest first, at a gentle rate. Estimate: several hours to a few days for the first pass (to be measured on a sample first) |
| History limited to 150–200 days | Keep the **whole history** of each wallet | Raise the 200-day limit; store in compact per-wallet files like the `data/history` export |
| No deposits or withdrawals | Store each wallet's **money in and out**: amount, time, the address it came from or went to | pUSD / USDC.e transfer records on Polygon for each wallet |
| Creation time only | Store creation time **and** first deposit and first trade | Proxy-wallet creation record + the above |
| No market categories per fill | Tag each market with its categories (weather, sports, crypto, politics…) | Gamma tags through the proxy, slowly (it throttled at high rates on 27 Nov) |

Data rule: every trade is kept, including tiny ones, merges, splits and converts.

#### Stage 1 — Each wallet's timeline

Build each wallet's daily series from its first deposit to today: trades, active days, money in positions, realized PnL,
win rate, average entry price, bet size. From the series:

| Indicator | Windows | Why |
|---|---|---|
| PnL, volume, trades, win rate | 1, 7, 14, 30, 40, 60, 90 days and all time | Your daily / weekly / monthly / total view |
| Trend of each (rising, flat, falling) | Slope over 7, 30, 60 days | Is the trader improving or fading |
| Waiting time: creation → first deposit → first trade | — | Your "created 200 days ago, started 80 days later" case |
| Activity pattern | Active days per week, longest pause, absences per week | "Trades every day, misses about one day a week" |
| **Current phase** | Start date of the current steady phase | The key new indicator (below) |

**Current phase.** The method looks for the date where the wallet's weekly results changed character, for example
"lost in each of weeks 1–6, profitable in each of weeks 7–14". It then measures the wallet *from that date on*: phase
length, weeks profitable, PnL per day, win rate, and how steady it is. A wallet is judged mainly on its current phase, and the
phase needs a minimum length (proposed: 4 weeks) before it counts.

#### Stage 2 — How the wallet trades (strategy profile)

Each wallet gets a strategy type, measured from its trades. Each type has its own copy risks, so the model learns
separately for each.

| Type | How it's recognised | Copy question |
|---|---|---|
| Directional | Buys one side and holds to resolution | Normal case |
| **Hedge / spread** | Buys both sides of a market (or several outcomes of an event) | Does each pair lock in profit, and can a copier get both legs? |
| Early exit / trader | Sells before resolution | Can a copier sell in time? |
| **Martingale** | Bet size rises after a loss (e.g. doubles) | Does copying survive the long losing runs, with every step inside the allocation? |
| Anti-martingale / pyramiding | Bet size rises after a win | Sizing follows confidence |
| **All-in** | Single bets near the wallet's whole cash | Is the ratio stable enough to copy? |
| Specialist | Most volume and the edge are in one category (e.g. weather) | Is its edge in that category real and lasting? |
| Market maker / rebate earner | Profit mostly from rebates (over 5% of PnL, rule R) | **Ignored (your decision, 29 Nov):** excluded at the first step, with no further analysis, replay or linking |
| 95¢+ buyer | Most buys at 95¢ or more | Not copyable after slippage (rules D, B) |

**Hedging, reconsidered.** You're right that a hedge can lock in profit. Buying UP at 25¢ and later DOWN at 25¢ costs 50¢
for a pair that pays $1, so it locks in **50¢ per pair** whatever happens. In general the locked profit is **$1 − (price of
leg 1 + price of leg 2)**, and a sum over $1 locks in a loss. What to measure per hedged pair:
- combined price of the two legs, and the locked-in profit or loss;
- time between the legs (a copier must catch both);
- how often a copy would get only one leg (second leg under $1, or the price moved), which leaves a one-sided bet;
- whether the pair is closed by a merge (in `merges.csv`) or held to resolution.

A hedge wallet is copyable when its pairs usually lock in profit *after* your slippage on both legs, and a copy rarely ends
with one leg only.

**All-in, reconsidered.** You're right that at 1:n the copy doesn't go all-in: a $5,000 all-in by the target is $50 at 1:100,
and the wallet's own $1,000 allocation limits the loss in any case. Three risks remain, and the plan measures them:
- **The trader can be wiped out.** After an all-in loss the wallet often stops, so its strategy ends with your copy holding the
  loss. Measured as: how often past all-in bets lost, and what the wallet did next.
- **The ratio moves.** Bet sizes swing with the wallet's balance, so one fixed ratio over-sizes or under-sizes copies. The
  replay uses the ratio the bot would really have used at each date.
- **Big bets must fit the allocation.** If a wallet's profit comes from its largest bets, its ratio must be set so those bets
  fit its allocation, rather than cutting them (cutting them cost 60% of copy profit in the 29 Nov test).

**Martingale.** The trader doubles after each loss and recovers everything with one win. A copy only works if *every* step is
copied at the same ratio:
- the first small steps fall under $1: they are rounded up to $1, which over-sizes them a little;
- the last big steps must fit the wallet's allocation — if they don't, the copy takes the losses but misses the full recovery.

Measured as: bet size after a loss ÷ after a win, the longest doubling run, the largest run against the wallet's cash, and the
copy result with the $1 floor and the allocation applied. Martingale wallets are copied only if that replay is profitable and
no past run came close to the allocation.

**Anti-martingale chains ("let it ride").** The trader starts with a fixed stake, puts each win's whole payout into the next
position, and banks the chain after a target number of wins (e.g. $10 → $20 → … → $640 after 6 wins at 50¢). A loss at any
step costs only the first $10. What to measure:
- **Recognising a chain:** the next position's cost ≈ the previous position's payout, and it opens soon after that payout;
- the starting stake, the target length (the chain length at which the wallet always restarts) and how often chains complete;
- **win rate at each step of the chain**, and win rate weighted by dollars as well as by count (losses fall on the biggest
  bets, so a high count win rate can hide a much lower dollar win rate);
- profit per chain, and the copy replay: each copied step is stake ÷ n, so the starting stake must be at least n × $1, and
  the final step must fit the wallet's allocation.

**Win rate is judged against price.** A high win rate alone doesn't make money. Buying at 90¢ needs over 90% wins to break
even. The model uses **edge = win rate − average price paid − slippage**, per wallet and per category.

**Specialists.** For each wallet and category: number of positions, edge, PnL, and whether the edge held in every month. A
weather specialist with a steady edge over 3+ months is a candidate even if its other categories are weak; the copy can be
limited to its category.

#### Stage 3 — Link wallets to the same trader

Signals that two wallets belong to the same trader, each scored and then combined:

| Signal | Example |
|---|---|
| **Same funding wallet** | Both receive deposits from the same address |
| **Fixed deposit amount** | Every new wallet is funded with e.g. exactly $2,000 |
| **Hand-over in time** | Wallet A stops; within hours wallet B is funded and starts |
| **Money moved across** | A withdraws to the funding wallet, which then funds B |
| **Same trading fingerprint** | Same markets or categories, same hours of the day, same bet-size range, same entry-price style, same strategy type |

The result is a **trader group**: the chain of wallets one trader has used, with how sure the link is (strong = shared funding
or direct transfer, medium = fingerprint plus hand-over, weak = fingerprint only).

A new wallet then **inherits the history of its group**. A 3-day-old wallet linked strongly to a trader with 6 months of steady
profit is judged on those 6 months, plus a check that the new wallet still trades the same way.

How we know it works: on past rotations, does the old wallets' copy result predict the new wallet's? The links are used only if
they do.

#### Stage 4 — Copy replay at your conditions

For every wallet and every trader group, replay copying each trade at your conditions:
- ratio 1:1 to 1:100, $1,000 per wallet, $1 minimum order, 1¢ slippage (to be replaced by measured slippage);
- the risk limits from principle 7 (allocation per wallet, 20% cash, limit per market across wallets, $1 floor);
- hedges copied leg by leg, martingale steps copied with the $1 floor and the allocation, early sells copied;
- **copy size by position size**: a copy curve per wallet was considered instead of one flat ratio: copy size = f(the
  target's *position* size), chosen for each wallet from a few shapes (flat, tiered with a skipped tier, square root) by
  testing on its earlier weeks and checking on later ones. Every curve has a $1 floor and a ceiling set by the wallet's own $1,000 allocation. Size tiers
  are quantiles with at least 30–50 positions each. A chain or hedge pair is sized as one unit, so its steps or legs
  don't land in different tiers.
  **Tested 29 Nov on 1,914 wallets** (earlier 60% of positions to choose, later 40% to score; `data/history/copy_curves.csv`):
  - the $50 cap per buy cut copy profit from $347k to $141k;
  - rounding sub-$1 copies up to $1 copied every position and made slightly more ($353k);
  - the square-root curve made less ($128k);
  - a curve chosen per wallet made no more in dollars ($348k). Skipping tiers that lost on the earlier positions did not carry over to the later ones.

  Default: one flat ratio with a $1 floor, no % cap per buy, and risk held by the wallet's allocation.
  A size tier is skipped only with strong evidence.

**First run, 1 Dec 2026** (`python -m wallet_tracker stage4` -> `data/stage4.db`; 542 shortlisted wallets, $1,000 each with
no more than $1,000 open, ratio chosen on days 120-60 ago, scored on the last 60 days):
  - flat ratio, $1 per order: +$466k in 60 days (+$117k in 14), 79% of wallets profitable, median +$348 a wallet, 40 lost
    $500 or more; the copy captured a median 71% of the wallet's own PnL / ratio;
  - $1 rounding per fill, per order or per position barely matters in dollars (+$452k to +$474k); per position skips least
    and has the fewest big losers (32);
  - band verdicts (skip 0, reduce 1/2) made a little less (+$457k) with slightly fewer big losers (33). They let the ratio go
    lower for 315 wallets (decision 9), but that did not add profit;
  - a ratio chosen on the earlier 60 days still fitted the last 60 for only 215 of 402 wallets: copies were skipped for lack
    of money (19% on average). A ratio recalculated as the wallet's bet sizes change is the next test;
  - **caveat:** the shortlist itself was chosen on data that includes the last 60 days, so these results are flattering.
    A fair test picks the wallets as of 60 days ago.

**Walk-forward test and the new candidate rule, 1 Dec 2026** (`python -m wallet_tracker walkforward` -> `data/walkforward.db`,
`python -m wallet_tracker candidates` -> `data/candidates.db`). Wallets are judged on evidence, not age:
  - on 11 dates (every 7 days, 90 to 14 days ago) every wallet was judged only on what was known that day, whatever its age,
    and each that qualified was copied for 14 days with $1,000 and a ratio recalculated daily from its largest open money
    over the previous 30 days (copies skipped for lack of money fell from 19% to 2.4%); 97,947 picks;
  - weak evidence (z under 3) lost or broke even at every age; strong evidence paid at every age;
  - two kinds of evidence, either is enough: **bets held to resolution** (z >= 5 over 30+ bets, edge >= 3c: +$169 a pick on
    $1,000 in 14 days) or **money returned** over finished positions (money_z >= 5 over 30+ positions: +$151 a pick). The
    second covers wallets that sell before resolution or win by sizing (e.g. 0xd5bf2e7a);
  - plus no loss over the last 30 days and under half the buy money at 95c+. No activity rule (decision of 1 Dec): a pause
    is not an exit, and copying an idle wallet costs nothing; a wallet leaves the lists when its evidence weakens;
  - wallets 7-30 days old passing the rule made the most (+$297 a pick, 77% profitable, positive on 11 of 11 dates);
    under 7 days there are too few yet to tell;
  - **after a pause** (509 picks of wallets back from 7+ days without a buy): back after 7-30 days, a trimmed +$11 to +$16
    a pick and 57-59% profitable, against +$86 and 67% for wallets that kept trading; back after 30+ days, under half
    profitable. Rule (decision of 1 Dec): a paused wallet stays listed; back from 7-30 days it is copied at half size for
    14 days; back from 30+ days it moves to observe until its trades since coming back meet the copy rule on their own
    (`size_on_return` in copycheck/walkforward.py gives the size at the moment it trades again);
  - today's lists (wallets active in the last 90 days): 970 to copy (75 of them at half size after a short pause, 375
    currently paused 7+ days), 13,328 to observe (132 of them back from a 30+ day pause and not yet proven again). The
    Copy bands page and the band verdicts use the copy list.

The output is copy $ and copy % for 7, 14, 30 and 60 days, worst drawdown, longest losing run, and the share of the wallet's
own profit the copy captured. **This is the number the lists are built on.**

#### Stage 5 — The model

- **Target:** copy dollars over the next 14 days at your conditions (with the chance of profit next to it).
- **Inputs:** stages 1–4, with each indicator shown as "better than N% of wallets × weight = points" (no z-scores).
- **Learned per strategy type and per phase**, so hedgers aren't judged like directional traders.
- **Reasons shown for every wallet:** the 5 indicators that raised its score and the 5 that lowered it, in dollars.
- **Evidence level:** how many positions and weeks the score rests on. Little evidence keeps a wallet in observation, however
  good the score.

#### Stage 6 — Classification

Every wallet that has traded is in exactly one list, with its reasons. Lists are rebuilt daily.

| List | Rule (proposed values, for your decision) |
|---|---|
| **1. Copy list (fully reviewed)** | Passes the exclusions; expected copy ≥ $50 per 14 days at your conditions; chance of profit ≥ 70%; current phase ≥ 4 weeks (or a strongly linked trader group with ≥ 8 weeks); ≥ 50 resolved positions in the phase; profitable in ≥ 3 of the last 4 weeks; best week ≤ 50% of the phase's PnL; tested on the paper bots for ≥ 2 weeks without breaking its expected range |
| **2. Observation list** | Not excluded, but not yet proven: a young wallet or phase, a weak or unconfirmed link, too few positions, a new strategy type, or waiting for its paper test. Each wallet shows **what it is missing** and when it is next checked |
| **3. Excluded** | Can't be copied: rebate earners (R: removed at the first step and not studied), mostly 95¢+ buys (D, B), needs more than 1:100 with $1,000, trades faster than a copy can follow, or the copy replay loses over its whole phase. A wallet can come back only if its behaviour changes (e.g. a new phase) |

**Moving between lists:**
- Observation → Copy: all copy-list rules met, and its paper test confirmed it.
- Copy → Observation: two losing weeks in a row, a strategy change, or its activity drops below the phase norm.
- Copy → Excluded: a rule above is broken.
- A linked wallet moves with its group.

#### Stage 7 — Verification

1. **Unseen weeks:** train on earlier weeks, test on later ones. Report copy $ per list (median and mean), % of wallets
   profitable, weeks profitable, and compare with simple rules (e.g. "biggest 30-day PnL").
2. **Paper bots, forward:** the three bots run the Copy list in parallel ways (for example A = model, B = the current-phase
   leaders, C = trader groups only) for ≥ 2 weeks.
3. **Go / no-go:** the Copy list must make money in total in each test period and beat the simple rules in dollars. Only then
   do we discuss real orders (stage 4 of the original plan).

### 4. Order of work and rough time

| Step | Work | Rough time | Your review |
|---|---|---|---|
| A | Stage 0: discover every wallet, full histories, deposits/withdrawals, categories | 2–4 days building + data load running in the background | Data coverage report |
| B | Stages 1–2: timelines, current phase, strategy types (hedge, martingale, all-in, specialist) | 2–3 days | Strategy study with examples of each type |
| C | Stage 3: wallet linking | 2–3 days | Linking study: found groups, and whether they predict copy results |
| D | Stages 4–5: replay at your conditions, model on dollars | 2 days | Model report on unseen weeks |
| E | Stage 6: the three lists on the dashboard | 1–2 days | The lists, wallet by wallet |
| F | Stage 7: paper test | ≥ 2 weeks | Go / no-go |

The tracker keeps running throughout. Heavy loading runs at gentle rates so the tracker and the bots are not slowed.

### 5. Decisions

**Your answers, 30 Nov 2026:**
- 1. **Accepted:** $50 per 14 days, 70% chance, 4-week phase, 50 positions, best week ≤ 50%.
- 2. **Full history** for every wallet (in progress).
- 3. **Hedges: copy both legs.**
- 4. **Martingale and all-in wallets go onto the Copy list when their replay is profitable** (no default hold in observation).
- 5. **Specialists: copy all of their trades**, not only their specialist category.
- 7. Three wallets sent as test cases: 0x92839e2d…, 0xd5bf2e7a…, 0xd37d84a1….
- 8. Not yet: the sizing is checked in the stage-4 replay first.
- 9. Agreed: tested in the stage-4 replay.
- 6: open (recommendation given: A = model, B = steady 26+ weeks, C = your picks).
- New, from your note on 0xd5bf2e7a: **a pause is not an exit while the wallet still holds cash.** The "traded in the last 7
  days" filter is replaced by: within the wallet's own usual pause length, or cash still in the wallet (read on chain).
- New: **statistics by bet size x price** for every wallet and period (1, 3, 7, 14, 30, 60, 90 days, all time): orders, money
  in, realized PnL, win rate, average price and edge per cell, and where each wallet leaks money. Built by
  `python -m wallet_tracker brackets` into `data/brackets.db`, shown on the dashboard page "Bet size × price", and used as
  model features (which bands to copy 1:1, 1:N, or skip). Bet size bands: <$1, $1–10, $10–100, $100–500, $500–1k,
  $1k–2k, $2k–5k, $5k–10k, $10k+ (finer above $500 because those decide what a small balance can copy). Price bands:
  1–10¢, 10–30¢, 30–60¢, 60–85¢, 85–95¢, 95–100¢.

The questions as first asked:

1. **Copy-list values** in stage 6: $50 per 14 days, 70% chance, 4-week phase, 50 positions, best week ≤ 50%. Accept or edit.
2. **Full history:** fetch every wallet's whole history (longest load), or the last 365 days?
3. **Hedge wallets:** copy both legs, or only hedge wallets whose second leg usually comes within a set time (e.g. 10 minutes)?
4. **Martingale and all-in wallets:** allowed onto the Copy list when the replay is profitable, or kept in observation by
   default?
5. **Specialists:** copy only their specialist category, or all of their trades?
6. **Paper bots during step F:** which three strategies should A, B and C test?
7. **Your eight manual wallets:** send them, and they become test cases for every stage.
8. **Sizing in the paper bots:** replace the 5%-per-buy cap with the per-wallet allocation (principle 7), round copies under
   $1 up to $1, and reset the three accounts. Needs a restart of the live process, not the tracker.
9. **Still to test:** skipping losing size tiers frees money, so the remaining bets could be copied at a lower ratio. This
   needs the full replay with open-money limits (stage 4).

### Copy wallets page: one rule, one ranking (1 Dec 2026)

- The Copy wallets page now shows the copy rule's lists (candidates.db): **Copy**, **Copy at half size** (back from a 7–30 day pause), **Observe**, **Not on a list**. Each wallet shows the five checks (profit, proven edge, not losing over 30 days, under 50% of money at 95¢+, no long pause) with pass/fail and values.
- Why not M0112 statuses: of 970 evidence-rule copy wallets only 31 were M0112 "Copy"; 305 were M0112 "Excluded" or "Too big" and 586 not scored. In the walk-forward, copy picks that M0112 excludes were still profitable 65–68% of the time (trimmed +$90 to +$181 a pick), so its exclusions don't single out losers. Picks it also rates "Copy" did best (80–86% profitable), but its score reads recent PnL, so part of that is hindsight. It is shown as a second opinion.
- Rank score inside each list = mean percentile of 30-day PnL and days active of the last 30. Walk-forward, 6,226 copy picks on 11 dates, by fifth (trimmed $ per pick / share profitable): +9/61%, +40/56%, +68/61%, +105/68%, +204/75%; top 25 per date +$447, 79%. Single keys were weaker or not monotonic (held z, edge, ROI).
- Bet size × price: "Money in" renamed **Money bet** (dollars spent on buy orders); new **Return** metric = realized PnL ÷ money bet on settled orders.
- After the full rebuild (1 Dec 2026, 19:13): copy 882, half size 73, observe 13,398; not on a list 549,371 (382,534 lost money, 122,057 no real edge, 44,780 under 10 finished bets) of 563,724 scanned. Walk-forward re-run, 6,168 copy picks: rank-score fifths +9/62%, +41/55%, +67/61%, +98/68%, +207/73%; top 25 per date +$458, 78%. M0112 target picks still the best subgroup (+$388 trimmed, 81%).

---

# Part 5 — Wallet histories: audit and live-update plan (2 Dec 2026)

## Wallet histories: audit and plan for live updates (2 Dec 2026)

### 1. Audit: what is stored today

#### Where the data comes from

| Data | Source |
|---|---|
| Wallet list | Polymarket's all-time volume leaderboard. It was walked to the end on 30 Nov 02:03 UTC: 3,308,864 wallets. |
| Each wallet's history | `data-api /activity`, paged from the wallet's first row. It covers trades, redeems, merges, splits, conversions, rewards, yield and rebates. |
| Storage | `history_full.db` (24 GB): one zlib-compressed row list per wallet. |
| Download time | Each wallet was downloaded once, at some point between 30 Nov 02:09 and 1 Dec 11:41 UTC. |

Nothing has been added since. Every figure on the site (lists, grids, walk-forward) is calculated from that snapshot.

#### Completeness checks (all read-only)

| Check | Sample | Result |
|---|---|---|
| Wallets on Polymarket's leaderboard that are missing from the history | all 3,308,864 | **0 missing** |
| Our trade count vs Polymarket's own daily counter (`user-pnl`) at the last midnight before our download | 1,591 random wallets, plus 200 large ones | 1,482 exact, 94 within 1%, 14 where we have a few *more* (Polymarket's counter runs behind), 1 where we have fewer. Dollar volume matches to within 1% for 89% of wallets (median ratio 1.000). |
| Full history downloaded again and compared row by row (time, type, side, price, size, dollars, market, outcome) | 74 wallets, 497,884 rows (including the 1 wallet with fewer and the 0x1206…4528 combo wallet) | **0 rows missing, 0 extra.** The one with "fewer" was a difference in how Polymarket counts, not missing data. |
| Rows added since our download | the same 74 wallets | **9,655 new rows in 1–2 days.** This is the real gap. |

**Conclusion.** Each stored history is complete and exact up to the moment it was downloaded. The problems are that it stops there, and that a few groups of wallets have gaps.

#### Gaps found

| # | Gap | Size | Effect |
|---|---|---|---|
| G1 | **No updates after the download.** The live tracker reads every trade (about 33 a second, no gaps) but only uses them to refresh summary metrics. It never adds them to the histories. | every wallet | Lists, PnL and "last buy" fall further behind every day; 0x1206…4528 shows "2 d ago" although it is trading. |
| G2 | Wallets that first traded after the leaderboard walk | 3,463 seen by the tracker so far, and growing | No history at all, so they can never reach a list. |
| G3 | Downloads that failed (the data service gave up after 6 tries) | 90 wallets | No history. |
| G4 | Histories cut off at 500,000 rows (the oldest rows are missing) | 121 wallets | PnL and evidence are wrong for these bot-sized wallets. |
| G5 | Rebate earners skipped on purpose (rule R, 29 Nov) | 17,576 wallets | No rows stored. This is by design, but if the rule changes they would need a full download. |
| G6 | **Transaction hash and token id are not stored** | every row | Updates can't safely skip rows we already have, and we can't check rows against the blockchain. |
| G7 | Wallets with no rows at all | 537 | Fine as they are; they should be re-checked when they show up in the trade stream. |
| G8 | Referral rewards (`REFERRAL_REWARD`) are stored but left out of "other income" | 8,661 wallets | Small income missing from wallet totals. |
| G9 | Combo (parlay) markets are not marked | 186 of 955 copy wallets are mostly combos | We can't tell whether a wallet can be copied (see the 0x1206…4528 analysis). |

#### About the "empty wallet" list

**This list does not exist in the project today.** The wallet list is Polymarket's volume leaderboard, which only includes wallets that have traded. A wallet that signed up but never traded is not stored anywhere. Polymarket's data service also can't list such wallets; that would need blockchain data, such as Polymarket's wallet-creation records.

It isn't needed to get the result you want, though. The tracker already sees **every** trade within seconds. A wallet's first trade is therefore the moment it becomes known, and downloading its full history at that point captures everything before it as well. The plan does this (step S2). The effect is the same as moving a wallet off an empty list, without storing millions of empty wallets.

### 2. Limits that shape the design

- The trade stream (`/trades`) covers **trades only**. Its rows have `outcome_index` set to 999 (unknown) and no dollar amount, so they can't be stored as history rows as they are. They are used as a **signal** ("this wallet just did something"). The record itself comes from the wallet's `/activity`.
- `/activity` needs a wallet address: there is no stream of redeems, merges or yield across all wallets. A non-trading wallet's redeems can only be found by asking for that wallet, or later by reading the blockchain.
- `/activity?user=…&start=<time>` returns only the new rows. That is one request per wallet, measured at 201 rows in one hour for the busiest wallet.
- Request budget: `activity` allows 160 requests per 10 seconds, about 1.38 million a day. Each process has its own limiter today, so two processes sharing the budget must be planned for.
- How much activity there is, from 20,000 random wallets over a week: 2.8% traded, 1.0% only received yield, and 0.25% only redeemed. Across 3.3 million wallets that is about 95,000 trading wallets a week plus about 40,000 non-trading ones.

### 3. Plan

#### S1. History store: an append table next to the stored snapshot

**Done 2 Dec 2026** (`wallet_tracker/history/delta.py`, `tests/test_delta.py`):
- The tables live in their own file, `data/history_delta.db`, so `history_full.db` is not touched at all.
- The market table is named `market_ids` (a dictionary plus the combo flag); market results stay in `resolutions.db`.
- Repeats are dropped by a key made of the transaction hash and the row's values, plus `seq`: a count of identical fills within one transaction, so genuine identical fills are all kept.
- Values are stored exactly as the API gives them. Rounding them first broke matching with the snapshot for 1 row in the real-data check.
- `HistoryReader.rows(wallet)` returns snapshot plus new rows; `as_of(wallet)` returns the time the history is complete to.
- Real-data check: 20 wallets updated from their snapshot by incremental pulls (each pulled twice, overlapping), then compared with a fresh full download. 247,126 rows, 0 missing, 0 extra.
- The readers (timeline, brackets, walk-forward and the others) switch to `HistoryReader` in step 4, together with recalculating only the wallets that changed.

Keep `hist` (the downloaded snapshot) unchanged and add these tables:

```
sync    (wallet PK, synced_to INTEGER, next_due INTEGER, reason TEXT, priority INTEGER, tries INTEGER, last_error TEXT)
delta   (wallet, ts, type, side, price, size, usdc, market_id, outcome_index, tx_hash, token_id,
         UNIQUE(wallet, tx_hash, type, side, token_id, size, price))      -- new rows after the snapshot
markets (market_id INTEGER PK, condition_id UNIQUE, is_combo, neg_risk, closed_ts, payouts)   -- one market dictionary
tokens  (token_id PK, market_id, outcome_index)                           -- turns stream rows into a market and outcome
```

- `synced_to` is the time up to which the wallet is known to be complete. It starts at each wallet's `fetched_at`.
- Each pull asks for `start = synced_to − 10 min`. The UNIQUE key drops rows we already have (this is gap G6). `synced_to` only moves forward once the whole pull has been stored.
- The loader reads snapshot rows and delta rows together, so every calculation sees the full history without rewriting the 24 GB file.
- **Compaction** (weekly): fold the delta rows of changed wallets into their `hist` entry, using the new format with transaction hashes. This keeps reads fast.

#### S2. Sync process (`python -m wallet_tracker sync`, run by `up`)

| Trigger | Queue | Delay | Why |
|---|---|---|---|
| The tracker sees a trade by a known wallet | priority 1 | 2 min (grouped, so a busy bot is pulled once per round, not once per fill) | Trades show up within minutes. |
| The tracker sees a trade by an **unknown** wallet | priority 0 | right away | Downloads the full history: this is the "first trade moves it onto a list" behaviour. |
| A market resolves | priority 2: every wallet with an open position in it | after 1 hour, 1 day and 7 days | Catches redeems by wallets that no longer trade. Needs an `open_positions(market_id, wallet)` index built from the histories. |
| Safety sweep | priority 3: every wallet | every 14 days | Catches yield, rewards and anything the other triggers miss. 3.3 million requests is about 2.4 days at the full budget, so run at about 20% of it. |
| Failed, capped or empty wallets (G3, G4, G7) | priority 2 | once, then normal | Capped wallets are downloaded again in time windows (`end=`) so the oldest rows are included. |

Expected load: about 20,000 trading wallets a day plus about 6,000 resolution checks, about 30,000 requests a day. That is 2% of the budget, before the sweep.

Every pull updates a "data as of" time per wallet. The site shows it, so the drawer would read "last buy 3 min ago · data as of 14:02" instead of "2 d ago".

#### S3. Recalculate only what changed

Today every derived table is rebuilt in full:

| Table | Full rebuild time |
|---|---|
| timeline | 61 min |
| brackets | 27 min |
| verdicts | 7 min |
| strategy | 10 h |

**Plan:**
- The sync process writes changed wallets to a `dirty(wallet, since)` table.
- Every 15 minutes, `timeline`, `brackets` and `verdicts` recalculate only the dirty wallets. That is a few thousand wallets, taking seconds rather than an hour.
- `candidates` (the copy lists) is rebuilt every hour from the updated rows. It takes 8 minutes today, and could drop further if it also read only dirty wallets.
- `resolutions` updates incrementally: new redeems add or confirm market results, and only wallets holding a newly resolved market are marked dirty.
- `walkforward` and `strategy` stay weekly or manual. They are research runs, not live data.

#### S4. Checks that run on their own (nightly, results on the Status page)

1. **Row-by-row comparison**: download 200 random wallets in full and compare them with the stored snapshot plus updates (as in today's audit). A healthy store shows 0 rows missing.
2. **Counter comparison**: compare 2,000 wallets' trade counts and dollar volume with Polymarket's `user-pnl`. Anything more than 1% off is downloaded again.
3. **Staleness**: count how many active wallets have a "data as of" time older than 1 hour, and older than 1 day.
4. **Stream coverage**: compare the wallets seen in the trade stream with those synced, and flag any wallet seen but not synced within 30 minutes.
5. Later, once you provide an allnodes token or Etherscan key: compare a sample of transaction hashes with the blockchain.

#### S5. Database layout (needs your decision: the database freeze is still in place)

| Item | Today | Proposal | Saves |
|---|---|---|---|
| `timeline.db` | 31 GB, a full JSON report per wallet | Keep the columns the site uses, compress the report, and drop unused windows | estimated 20 GB or more (not measured yet) |
| `timeline_v1.db`, `strategy_v1.db` | 2.3 GB of old versions | Archive or delete | 2.3 GB |
| `history_full.db` | 24 GB in one file; each wallet keeps its own list of markets | Shared market ids (from `markets`), and a split into 8 files by wallet so that writers don't block each other. Transaction hashes only for rows added from now on: adding them to the 1.16 billion stored rows would mean downloading everything again and about 37 GB more (32 random bytes per row don't compress). | a few GB from the shared ids |
| `tracker.db` `trades` table | unused (11 rows) | Drop it | – |
| Request limits | one limiter per process | One shared budget file, so that `up`, `sync` and the bots never exceed 160 activity requests per 10 seconds together | – |

**Engine: stay on SQLite.**
- With append tables and per-wallet recalculation, the workload is many small writes plus reads by wallet, which SQLite in WAL mode handles well.
- A column store such as DuckDB or Parquet would only help the occasional whole-universe research query. It can be added later as a nightly export, without changing the live store.

#### S6. Order of work

| Step | What | Depends on | Effort |
|---|---|---|---|
| 1 | Tables from S1, plus a loader that reads snapshot and new rows together (tests: no duplicates, overlap handled, `synced_to` only moves forward) | – | 1 day |
| 2 | Sync process from S2: stream trigger, new-wallet trigger, retries for G3, G4 and G7 | 1 | 1–2 days |
| 3 | **Catch-up**: bring every wallet up to date from its download time. That is 3.3 million requests: about 2.4 days at the full budget, or about 1 day if limited to the roughly 600,000 wallets active in the last 90 days, with the rest left to the sweep. | 2 | runs in the background |
| 4 | Recalculating only changed wallets, plus "data as of" on the site | 1 | 1–2 days |
| 5 | Resolution trigger, with the `open_positions` index | 2 | 1 day |
| 6 | Nightly checks from S4, shown on the Status page | 2 | 0.5 day |
| 7 | Combo marking (G9) and referral rewards (G8) | 1 | 0.5 day |
| 8 | Layout changes from S5 | **your decision** | 1 day plus rebuild time |

Steps 1–7 add tables and processes but don't convert or delete any existing file, so they fit within the current database freeze. Only step 8 changes existing files.

**Step 3 done 2 Dec 2026** (`Syncer.feed_sweep` in `wallet_tracker/history/sync.py`, tests in `tests/test_sync.py`):
- The sync process orders every stored wallet by its last activity, most recent first, in a `sweep` table in `history_delta.db`. Rebate earners (rule R) are left out, and wallets first seen after the leaderboard walk are added at the end.
- It adds 500 of them at a time to the queue (reason `catchup`, priority 3), and only when fewer than 32 pulls are due. Trades, new wallets and retries always go first, so the catch-up only uses the budget they leave over.
- Wallets that a trade already brought up to date are left out.
- When the whole list has been queued, the same pass repeats as the **14-day sweep** (reason `sweep`), paced at 3 pulls a second, about 20% of the `/activity` budget.
- `sync --status` shows the pass, its position and an estimated time left; `sync --no-sweep` turns it off.
- The status counts no longer scan whole tables, so they stay cheap once all 3.3 million wallets have a sync row.
- **The trade delay is now 10 minutes instead of 2.** About 9,400 different wallets trade in an hour, and a 2-minute delay used about 90% of sync's request budget, which left almost nothing for the catch-up. Trades in those 10 minutes join one pull, so a wallet trading all the time is pulled 6 times an hour instead of 30. That is still well within the 15-minute recalculation planned in step 4.
- Sync now runs at 15 requests a second (it was 10). The catch-up handles about 11 wallets a second, which brings every wallet up to date in about 3⅓ days.

**Step 4 done 2 Dec 2026** (`wallet_tracker/history/refresh.py`, run by `start` as the `refresh` service; tests in `tests/test_refresh.py`):
- Sync stamps `sync.changed_at` whenever a pull stores new rows.
- Every 15 minutes, `refresh` takes the wallets changed since its last round. It reads each one's whole history once (snapshot plus new rows) and writes three tables from that one read:
  - its bet-size × price grid (`brackets.db`);
  - its timeline (`timeline.db`);
  - its copy decision (`candidates.db`). A wallet that leaves the lists has its row removed.
- Each row keeps the history version it was built from (`hist_at`). The full `brackets` and `timeline` runs compare the same stamp, so they skip wallets that refresh already built.
- **Every hour:** the band totals and rankings and `verdicts.db` are rebuilt, and the market results are reloaded.
- **Every night:** the copy lists are rebuilt in full. This moves the rolling windows (last 30 days, time since last buy) for wallets that didn't trade.
- A market that resolves for a wallet that holds it but doesn't trade was only picked up by the nightly rebuild. Step 5 adds a trigger for that (below).
- All readers (`brackets`, `timeline`, `candidates`) now read `HistoryReader`, the snapshot plus new rows, instead of `history_full.db` alone. `walkforward`, `stage4` and `strategy` are research runs and still read the snapshot.
- **Site:**
  - Each copy-list row carries `calc_at`, the time it was judged. "Last buy" counts from that time.
  - The API adds `as_of`, the time the wallet's history is complete to.
  - The wallet drawer's Analysis tab opens with "History to 14:02 (3 min ago) · copy decision 10 min ago · grid 10 min ago". It warns when a wallet's history is more than a day old, which means the catch-up hasn't reached it yet.

**Step 5 done 2 Dec 2026** (`wallet_tracker/history/positions.py`; tests in `tests/test_refresh.py` and `tests/test_sync.py`):
- **The index:** a new file, `positions.db`, lists for every wallet the markets where its history leaves a position open (no result, no redeem, not sold). It uses the same position code as the timeline.
  - It was filled once from every history: `python -m wallet_tracker positions --build`: 3.3 million wallets in 15 minutes (10 processes), 1.63 million open positions, 0 errors. A refresh round never moves the marks past a lower value the build set while it ran.
  - From then on `refresh` rewrites a wallet's rows whenever it recalculates that wallet.
  - `python -m wallet_tracker positions` shows its status.
- **Where results come from:**
  - The markets tables of `tracker.db` and `m0112.db`. These only get a market when a copy check or the model looks it up.
  - `resolutions.db`. `refresh` now adds the results it reads from the redeem rows that sync stores: a redeem paying $1 a share names the winner, the same rule as the original build.
  - On 2 Dec 2026 about 29,600 markets had redeems in one day, against about 8,000 new rows in the other two tables. So the redeems are what make the trigger complete.
- **Each 15-minute round:**
  - takes the results added since the previous round;
  - recalculates every wallet that holds one of those markets, using a new worker pool so the results count, whether or not the wallet traded;
  - removes the settled positions from the index.
  - A result read from redeems in one round acts in the next.
- **Follow-up pulls:** each holder is queued for sync pulls 1 hour, 1 day and 7 days after the result, with reason `resolved` and priority 2, for its redeem rows.
- **Expected load** (measured on a 30,000-wallet sample): about 21,600 wallets a day hold a market that resolves that day. That is about 15 recalculations a minute, and about 65,000 pulls a day (0.75 a second of the 15 a second budget).

**Step 6 done 2 Dec 2026** (`wallet_tracker/history/checks.py`, results in `data/checks.db`; tests in `tests/test_checks.py` and `web/src/pages/Status.test.tsx`):
- `refresh` runs the four checks of S4 once a day in a thread beside its rounds. `python -m wallet_tracker checks` runs them now, and `checks --show` prints the latest results.
- The two checks that call the data API have a budget of their own: 3 activity calls a second and 2 user-pnl calls a second. That's small next to sync's 15 a second, so they never hold sync up.
- **1. Rows:** 200 wallets are downloaded again in full and compared row by row with the stored history (snapshot plus sync rows), up to the time it is complete to. Half the sample is wallets sync stored rows for, so the updates are tested too. Wallets over 50,000 rows are left out because of download cost. Healthy means 0 missing and 0 extra.
- **2. Counters:** 2,000 wallets are compared with Polymarket's daily counter (trade count and dollar volume) at the last midnight inside the stored history.
  - A wallet where we hold more than 1% fewer trades is **listed** for a new download. The download is not automatic yet: a full download would have to replace the snapshot rows, and that waits for the layout decision (S5).
  - "A few more than Polymarket" is normal, because its counter runs behind.
- **3. Staleness:** how old each copy and observe wallet's history is (under 1 hour, under a day, older).
  - Old alone is fine for a wallet that hasn't traded since, because it gains nothing new.
  - A wallet needs a look when the tracker saw a trade its history lacks, or when the catch-up already passed it and it is still old.
  - First run: 2,127 list wallets. 461 were under an hour old, 1,302 under a day, and 364 older. All 364 last traded 33–70 days ago and are still ahead of the catch-up.
- **4. Stream:** every wallet the trade stream saw trading between 30 minutes and 24 hours ago must be synced past that trade (rule R wallets are left out). First run: all 34,088 were.
- **5. Blockchain** waits for an allnodes token or an Etherscan key. It is shown as "Waiting" on the page.
- **Status page** (`/status`, new in the top bar):
  - live tiles: sync pulls per hour, queue and errors; catch-up progress; the last recalculation round with its resolved markets; redeem follow-ups waiting;
  - one card per check: Healthy or Needs a look (as a label, not color alone), the result line, when it ran, how many of the recent runs were healthy, and the wallets behind a result.
  - Served by `GET /api/health`.

**Step 7 done 2 Dec 2026** (tests in `tests/test_combo_referral.py`, `tests/test_server.py` and `web/src/pages/CopyWallets.test.tsx`):
- **G9, combo markets:**
  - A combo (parlay) market is recognized by its condition id, which ends in a long run of zeros (`delta.is_combo`; seen on every combo market, 1 Dec 2026).
  - Every copy and observe wallet now carries `combo_share`: the share of its buy dollars that went into combo markets in the last 30 days, or over all its buys if it bought nothing in 30 days. It is a new column in `candidates.db`.
  - **Copy wallets page:** a new sortable "Combos" column. At 50% or more it shows "can't copy" in the warning color. The drawer's Analysis tab adds a note: "Mostly combo (parlay) markets … future.news can't copy combo markets".
  - Measured on 2 Dec 2026: 3 of 145 copy wallets and 188 of 1,973 observe wallets are mostly combos. 54 copy wallets have some combo buys. 0x1206…4528 is 100%.
  - **The lists themselves don't change.** Whether mostly-combo wallets should leave the copy list is your decision.
- **G8, referral rewards:**
  - `REFERRAL_REWARD` rows now count as other income in the timeline, next to rewards, yield and rebates.
  - The 8,674 wallets that have them were queued for recalculation with `python -m wallet_tracker refresh --requeue-type REFERRAL_REWARD`. That's the 8,661 from the audit plus 13 that got referral rewards since.
  - Other income is stored in the timeline report but isn't shown on the site yet.
- **Changed the same day, at your request:**
  - **Combo limit 15%:** a wallet with 15% or more of its buy money in combo markets is marked "can't copy", in the Combos column and in a drawer note ("Can't copy: X% of its buy money … went into combo (parlay) markets"). The constant is `COMBO_LIMIT` in `web/src/lib/lists.ts`. At 15%: 7 of 156 copy wallets and 216 of 1,975 observe wallets (at 50% it was 4 and 186).
  - **Referral rewards count in no figure:** `REFERRAL_REWARD` rows are left out of PnL, other income and every other number, because they are money for bringing in users, not trading, and a copier can't earn them. (PnL never included them; only the other-income line did, for a few hours.) All 8,677 wallets with them were recalculated again, 0 errors.
- **Recalculation queue:** a new table, `recalc_queue` in `positions.db`, lists wallets to recalculate although their history didn't change, for when a calculation changes. `refresh` takes up to 20,000 a round.
