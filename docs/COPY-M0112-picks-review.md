# Why the bots' wallets look weak — review of the 28 Nov 2026 picks

All numbers below are from the model database as of 28 Nov 2026. "Copy" means a replay of copying the wallet at its ratio with
**$1,000 per wallet, $1 minimum order, 1¢ slippage**, ratio at most 1:100 (your current test conditions). "Own" is the
wallet's own result.

## 1. Short answer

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

## 2. Wallet by wallet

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

## 3. Your wallets, for comparison

You named two wallets in this project; the eight in your old simulation are not stored here (send them and I'll add them).

| Wallet | What it is | Why the bots don't hold it |
|---|---|---|
| 0x2c335066 | A whale: $8.3M all-time PnL on $853M volume, $47,410 average bet, $9.2M cash, 709,610 trades, 416 days old | The tracker's first screen dropped it: it buys at 99.8¢ (rule C7a), so the model never saw it. Even so, its open money is far beyond $1,000 × 100: **it can't be copied in your setup.** |
| 0xdb976ec8 | Active: $51,596 own PnL in 30 days, 1,368 trades/30d, $179 average bet, 152 days old | Needs 1:105 to fit $1,000 (over your 1:100). Its copy at 1:105 made only +$63 on $574 in 30 days, 54% win rate; chance of profit 64%, safe-fortnight 10%. Its own profit is large, **but most of it does not come through to a small copy**. Its all-time PnL ($41,042) is lower than the last 30 days: it lost money before. |

This is the core tension: **wallets with large PnL are usually too large to copy with $1,000 at 1:100, or their profit doesn't
come through to a copy** (it comes from size, speed, 95¢+ buys or market making). Wallets small enough to copy at 1:1 are often
the micro wallets above. The good picks sit between the two: peak open money $5k–$100k, average bet $75–$1,000.

## 4. What a different selection would have done (test on past weeks)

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

## 5. What I propose (nothing changed yet)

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
