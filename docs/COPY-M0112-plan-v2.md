# COPY-M0112 v2: plan for finding wallets worth copying

Draft, 29 Nov 2026 (updated with the copy-curve test the same day). Nothing in this plan is built yet. Each stage ends with a review by you before the next one starts.

## 1. Goal

**Copy the trades of wallets with large daily, weekly, monthly and total PnL, to get similar returns at your size.**

That turns into one measurable question for every wallet, asked again every day:

> If I had copied this wallet (or the trader behind it) over the next 14 days, at a ratio between 1:1 and 1:100 with $1,000,
> how many dollars would I have made, and how sure can we be of that?

Everything below is either input to that question, or a guard against the cases where the answer can't be trusted.

**What "stable profit" can and cannot mean.** No method can *guarantee* profit: a good trader can still have a bad fortnight,
and a strategy can stop working. What the plan can do is (a) measure each wallet's expected copy result in dollars, (b) state
how much evidence stands behind it, (c) check it on weeks the model never saw, and (d) keep your account safe with the
never-all-in limits whatever a wallet does.

## 2. Principles

1. **Cover every wallet and every trade.** Old or new, big or small, no wallet is dropped before it is looked at.
   Today the tracker sees only wallets that trade while it runs, and only 25,161 of 74,282 have their fills stored.
2. **Judge the trader's *current* way of trading, not the account's lifetime total.** A wallet that lost heavily while
   learning and has been steadily profitable for 30 days is a good wallet, even if its all-time PnL is small.
3. **Judge the trader, not the address.** Wallets that belong to the same trader are linked and judged together.
4. **Exclude only what can't be copied.** Behaviour that looks risky (hedging, all-in bets) is studied and measured, not
   banned. A wallet is excluded only when copying it can't work at your size or speed.
5. **Rank in dollars at your size**, not in % or win rate alone. This fixes the micro-wallet problem found in the
   picks review (docs/COPY-M0112-picks-review.md).
6. **Every indicator earns its place** by its effect on copy PnL in weeks the model didn't see.
7. **Your own account never goes all-in, and risk is limited per wallet, not per bet.** Each copied wallet has its own
   allocation ($1,000) and can never lose more than that. Account-wide guards: 20% kept in cash, and a limit on total money
   in one market across all wallets. A single copy is cut only when the target's bet is far outside its own history (e.g.
   more than 3× its previous largest). The old 5%-per-buy cap is to be dropped: it cut copy profit by 60% in the 29 Nov test
   (stage 4). Copies under $1 are rounded up to $1, so every position is copied.

## 3. Stages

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

### Stage 0 — Complete the data

| Gap today | What to do | How |
|---|---|---|
| Wallets are found only from the live trade feed and leaderboard | Find **every address that ever traded** on Polymarket | Read the exchange contracts' "order filled" records on Polygon from launch, in block ranges (the live view already decodes these) |
| Fills stored only for 25,161 candidates | Store fills for **all** wallets, not only those passing the first filter | Data API per wallet, newest first, at a gentle rate. Estimate: several hours to a few days for the first pass (to be measured on a sample first) |
| History limited to 150–200 days | Keep the **whole history** of each wallet | Raise the 200-day limit; store in compact per-wallet files like the `data/history` export |
| No deposits or withdrawals | Store each wallet's **money in and out**: amount, time, the address it came from or went to | pUSD / USDC.e transfer records on Polygon for each wallet |
| Creation time only | Store creation time **and** first deposit and first trade | Proxy-wallet creation record + the above |
| No market categories per fill | Tag each market with its categories (weather, sports, crypto, politics…) | Gamma tags through the proxy, slowly (it throttled at high rates on 27 Nov) |

Data rule: every trade is kept, including tiny ones, merges, splits and converts.

### Stage 1 — Each wallet's timeline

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

### Stage 2 — How the wallet trades (strategy profile)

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

### Stage 3 — Link wallets to the same trader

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

### Stage 4 — Copy replay at your conditions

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

### Stage 5 — The model

- **Target:** copy dollars over the next 14 days at your conditions (with the chance of profit next to it).
- **Inputs:** stages 1–4, with each indicator shown as "better than N% of wallets × weight = points" (no z-scores).
- **Learned per strategy type and per phase**, so hedgers aren't judged like directional traders.
- **Reasons shown for every wallet:** the 5 indicators that raised its score and the 5 that lowered it, in dollars.
- **Evidence level:** how many positions and weeks the score rests on. Little evidence keeps a wallet in observation, however
  good the score.

### Stage 6 — Classification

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

### Stage 7 — Verification

1. **Unseen weeks:** train on earlier weeks, test on later ones. Report copy $ per list (median and mean), % of wallets
   profitable, weeks profitable, and compare with simple rules (e.g. "biggest 30-day PnL").
2. **Paper bots, forward:** the three bots run the Copy list in parallel ways (for example A = model, B = the current-phase
   leaders, C = trader groups only) for ≥ 2 weeks.
3. **Go / no-go:** the Copy list must make money in total in each test period and beat the simple rules in dollars. Only then
   do we discuss real orders (stage 4 of the original plan).

## 4. Order of work and rough time

| Step | Work | Rough time | Your review |
|---|---|---|---|
| A | Stage 0: discover every wallet, full histories, deposits/withdrawals, categories | 2–4 days building + data load running in the background | Data coverage report |
| B | Stages 1–2: timelines, current phase, strategy types (hedge, martingale, all-in, specialist) | 2–3 days | Strategy study with examples of each type |
| C | Stage 3: wallet linking | 2–3 days | Linking study: found groups, and whether they predict copy results |
| D | Stages 4–5: replay at your conditions, model on dollars | 2 days | Model report on unseen weeks |
| E | Stage 6: the three lists on the dashboard | 1–2 days | The lists, wallet by wallet |
| F | Stage 7: paper test | ≥ 2 weeks | Go / no-go |

The tracker keeps running throughout. Heavy loading runs at gentle rates so the tracker and the bots are not slowed.

## 5. Decisions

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

## Copy wallets page: one rule, one ranking (1 Dec 2026)

- The Copy wallets page now shows the copy rule's lists (candidates.db): **Copy**, **Copy at half size** (back from a 7–30 day pause), **Observe**, **Not on a list**. Each wallet shows the five checks (profit, proven edge, not losing over 30 days, under 50% of money at 95¢+, no long pause) with pass/fail and values.
- Why not M0112 statuses: of 970 evidence-rule copy wallets only 31 were M0112 "Copy"; 305 were M0112 "Excluded" or "Too big" and 586 not scored. In the walk-forward, copy picks that M0112 excludes were still profitable 65–68% of the time (trimmed +$90 to +$181 a pick), so its exclusions don't single out losers. Picks it also rates "Copy" did best (80–86% profitable), but its score reads recent PnL, so part of that is hindsight. It is shown as a second opinion.
- Rank score inside each list = mean percentile of 30-day PnL and days active of the last 30. Walk-forward, 6,226 copy picks on 11 dates, by fifth (trimmed $ per pick / share profitable): +9/61%, +40/56%, +68/61%, +105/68%, +204/75%; top 25 per date +$447, 79%. Single keys were weaker or not monotonic (held z, edge, ROI).
- Bet size × price: "Money in" renamed **Money bet** (dollars spent on buy orders); new **Return** metric = realized PnL ÷ money bet on settled orders.
- After the full rebuild (1 Dec 2026, 19:13): copy 882, half size 73, observe 13,398; not on a list 549,371 (382,534 lost money, 122,057 no real edge, 44,780 under 10 finished bets) of 563,724 scanned. Walk-forward re-run, 6,168 copy picks: rank-score fifths +9/62%, +41/55%, +67/61%, +98/68%, +207/73%; top 25 per date +$458, 78%. M0112 target picks still the best subgroup (+$388 trimmed, 81%).
