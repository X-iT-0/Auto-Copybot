# COPY-M0112 research: which indicators actually predict copy-trading PnL

*Prepared 27 Nov 2026 for your review before the criteria are re-established. Nothing in the live tracker, model or paper bot has been changed.*

---

## 0. Summary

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

## 1. What was measured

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

## 2. Finding 1: execution cost decides whether copying pays

### Own result vs copy result, same trades

| | Wallet's own | Copy, 3¢ worse | Copy, 1¢ worse | Copy, same price |
|---|---|---|---|---|
| Return per $ | **+2.9%** | **−1.1%** | **+2.4%** | **+4.7%** |
| Fortnights in profit | 69% | 51% | 64% | 72% |
| Wallet won, copier lost | — | 18% of cases | 6% | 1% |

### By the wallet's average entry price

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

## 3. Finding 2: what the old model was optimizing, and why it went wrong

- **Its target** was "will the next 14 days be *safe*": return ≥ 2%, drawdown ≤ 10% of bankroll, and no losing streak of 5+, all at 3¢ slippage.
- **What it learned from that target** was mostly "avoid anything that loses often". Under 3¢ slippage, the wallets that lose least are near-certain buyers and very-low-activity wallets. Those are rarely the ones that make the most money.
- **The hard rules were so strict** (sold before resolution ≤ 2%, longest losing streak ≤ 5, and others) that only **51 wallets** ever passed in 10 weeks: 89 wallet-fortnights out of 65,259.
- **Those few did well:** +8.4% at 1¢. But too few pass to copy at any useful scale.
- **The change I propose:** aim the model directly at **expected copy return at the measured slippage**, and keep only the hard rules that improve that return.

---

## 4. Indicator by indicator

The full table of all 64 indicators is in the appendix. The ones that matter are below, grouped by meaning.

### 4a. Profit quality (the indicators you asked about)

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

### 4b. The copy replay of the last 30 days

| Indicator | Copy return, better 20% | Copy return, worse 20% | Weeks won |
|---|---|---|---|
| Copy return per $, last 30 days | +5.0% | +2.9% | 8 of 10 |
| Daily PnL slope of the copy, 30 days | +2.8% | +1.5% | **10 of 10** |
| Copy PnL ÷ copy drawdown | +1.9% | +0.7% | 8 of 10 |

These are the strongest single indicators by correlation (≈ +0.10) and very consistent from week to week. Even so, the size of the edge is modest.

### 4c. Activity (your priorities: trades/day, active days)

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

### 4d. Risk and behaviour (your exclusions)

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

## 5. Your revised rules, tested

### 5a. Each rule across all wallets (1¢, with 3¢ in brackets)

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

### 5b. The thresholds differ by price style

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

## 6. Combining indicators: an honest out-of-sample test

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

## 7. About the z-score

You are right that it is an unnecessary number to show.
- **What it was:** the number of "typical gaps" a wallet sits above or below the average wallet. It was only an internal step to put dollars, percentages and counts on one scale before applying weights. It never compared the wallet against anything else.
- **What I propose instead:** each indicator is shown as a **percentile**: "this wallet is better than 82% of tracked wallets this week".
- **How the score would read:** Score = Σ weight × percentile points. Every line then reads as plain English, e.g. "PnL ÷ volume: better than 91% of wallets × weight 0.06 = +2.5 points".

---

## 8. Limits of this research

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

## 9. Decisions for you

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

## 10. Your decisions, as applied (27 Nov 2026)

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

### 10a. Slippage: what it is made of, and the recommendation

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

### 10b. Buys per day, checked again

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

### 10c. An outage found while doing this

- Since about 06:20 UTC today, Polymarket's market API (gamma-api) has refused every request from this server's IP with HTTP 403.
- **Effect:** the model job failed on about 10,000 wallets, and the tracker's copy checks have stopped (its error count is rising).
- **Fallback:** the model job, the paper bots' settlement and the live view's market titles now use Polymarket's CLOB API when gamma refuses.
  - CLOB has no resolution time, so a resolved market is dated when we first saw it resolved. That date is never earlier than the truth, so there is no look-ahead.
- **The tracker** still runs its old code and gets the fallback only at its next restart. It was not restarted, as you asked.

### 10d. Why not every selected wallet is profitable (checked 27 Nov, evening)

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

## 11. Each wallet's history over time: the copy model (28 Nov 2026)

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

## Appendix: every indicator against copy return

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
