# Copy list: intermediate sell rate, 90¢+ buys and 7/14/30-day PnL

How three indicators were measured for every wallet on the copy list, the evidence behind each wallet's result, and where each indicator is (and is not) stored.

- Measured: **3 Dec 2026, 09:05 UTC**, on the 165 wallets with `status = 'copy'` in `data/candidates.db`.
- A first run on 2 Dec 2026 gave the same four wallets. One more passed on 3 Dec: 0x3c1d…da77, recalculated at 08:56 that morning.

> **Correction, 3 Dec 2026, afternoon.** The first version of this analysis did not apply your combo rule of 2 Dec: 15% or more of buy money in combo (parlay) markets means the wallet can't be copied on future.news. Two of the five wallets fail it:
> - 0x37c6…d002: 38.5% of its buy money in combo markets;
> - 0x4e36…b486: 65.8%.
>
> With the combo rule, **3 copy wallets pass every condition**. Step 5 below is new. The evidence for every wallet in section 5 is unchanged.

---

## 1. Result

| Step | Rule | Wallets left |
|---|---|---|
| 0 | On the copy list | 165 |
| 1 | Intermediate sell rate under 5% (the rest are removed) | 22 |
| 2 | Intermediate sell rate 3% or less | 18 |
| 3 | Of its buy money in the last 90 days, 5% or less spent at a price of 90¢ or more | 6 |
| 4 | Realized PnL over 7, 14 and 30 days all above $0 | 5 |
| 5 | Combo markets under 15% of buy money (rule of 2 Dec) | **3** |

Sorted by 30-day realized PnL, highest first:

| # | Wallet | Sell rate (positions) | Sell rate (money) | Buy money at 90¢+ | Combo share | PnL 7d | PnL 14d | PnL 30d |
|---|---|---|---|---|---|---|---|---|
| 1 | `0x0a0c42f6b1da5a633ec1a4d45ba76eb486c1a853` | 0.12% | 0.33% | 0.14% | 0% | +$2,962.69 | +$8,444.28 | +$28,271.61 |
| – | `0x37c6a00d572adb58c6483e5d4b7e0af87c74d002` | 2.13% | **15.37%** | 4.33% | **38.5%: can't copy** | +$9,289.15 | +$9,925.37 | +$22,074.17 |
| – | `0x4e363857c988a3b48a6381894af9c9e940dfb486` | 0.17% | 2.74% | 0.16% | **65.8%: can't copy** | +$16,279.82 | +$17,178.20 | +$15,919.42 |
| 2 | `0xc89f0e5c198652341ba50f81dc889e0c1fe5695b` | 0.00% | 0.00% | 0.00% | 0% | +$4,738.35 | +$4,738.35 | +$5,188.34 |
| 3 | `0x3c1de4456f7a18addc8b28adcb194b2eb061da77` | 0.00% | 0.00% | 0.00% | 0.6% | +$101.48 | +$295.82 | +$503.51 |

The observe list was measured the same way later that day; the result is in the progress report, section 6.2.

The 143 wallets removed at step 1 sell early a lot, not just a little. Their median sell rate is 58.9%.

| Sell rate | Wallets |
|---|---|
| 5% to 10% | 3 |
| 10% to 25% | 7 |
| 25% to 50% | 41 |
| 50% to 100% | 92 |

---

## 2. Where the data comes from

Every indicator is computed from the wallet's own activity rows, plus the known market results.

### 2.1 Activity rows

| Store | Table | What it holds |
|---|---|---|
| `data/history_full.db` | `hist` | One row per wallet. `data` is a zlib-compressed JSON blob: `{"cids": [...], "r": [[ts, type, side, price, size, usdc, cid#, outcome_index], ...]}`. `fetched_at` is the snapshot time. `counts` holds the rows per activity type. `capped` = 1 if the download stopped before the oldest rows. |
| `data/history_delta.db` | `delta` | Rows the sync process added after the snapshot: `(wallet, ts, type, side, price, size, usdc, market_id, outcome_index, tx_hash, token_id, seq)`. `market_id` points to `market_ids(id, condition_id, is_combo)`. `seq` keeps identical fills in one transaction apart. |
| `data/history_delta.db` | `sync` | Per wallet: `synced_to` (complete up to this time), `changed_at` (the last pull that stored rows). |

`HistoryReader.rows(wallet)` (`wallet_tracker/history/delta.py`) merges the snapshot and the delta into one list, oldest first. Each row is a dict with `ts, type, side, price, size, usdc, condition_id, outcome_index`.

The activity types used here:
- `TRADE` with `side` BUY or SELL;
- `SPLIT`: $1 buys one share of each outcome;
- `MERGE`: one share of each outcome is returned for $1;
- `REDEEM`: the payout after a market resolves.

Rewards, yield and rebates don't affect any of the three indicators. Referral rewards count in no figure at all (your rule of 2 Dec 2026).

### 2.2 Market results

`timeline.load_markets()` reads `condition_id → (closed_ts, payout per outcome)` from three tables, in this order:

| Store | Table | Source |
|---|---|---|
| `data/m0112.db` | `markets` | Gamma results stored by the model job |
| `data/tracker.db` | `markets` | Gamma results stored by the tracker |
| `data/resolutions.db` | `markets` | Results learned from wallets' REDEEM rows (with `redeems`, the number of rows the answer rests on) |

---

## 3. From rows to positions

`positions(rows, markets)` in `wallet_tracker/history/timeline.py` builds one **position per (market, outcome)** and adds all of a wallet's buys into it:

- **BUY:** `cost += usdc`, `shares += size`.
- **SELL:** `proceeds += usdc`, `out_shares += size`, and `last_exit` is set.
- **SPLIT:** half of the dollars become the cost of each outcome, and each outcome gains `size` shares.
- **MERGE:** half of the dollars become proceeds of each outcome, and `out_shares += size` on both. **A merge counts as selling out before the end**, just as a sale does.

A position is **finished** (settled) in the first of these ways that applies:

| `settled` | When | Value |
|---|---|---|
| `market` | The market's result is known | proceeds + shares left × payout of its outcome |
| `redeem` | No known result, but the wallet has REDEEM rows in that market | proceeds + the redeems for its outcome (no redeem for its outcome = it paid nothing) |
| `exit` | No result, but the wallet sold out (0.1% or less of its shares left) | proceeds |

- `pnl = value − cost`.
- Anything else is still open and counts in none of the indicators.

`Profile` in `wallet_tracker/copycheck/profile.py` then takes the finished positions. Two rules apply:
- A position's finish time is `max(close_ts, open_ts)`.
- A position whose market resolved at an unknown time is left out, so nothing from after the date being judged can leak in. In this run, no position in the 22 wallets under 5% was left out this way.

---

## 4. The indicators

All times are relative to `T = now + 1 s`. A window "of d days" is `[T − d days, T)`.

### 4.1 Intermediate sell rate

```
held      = settled in (market, redeem)  and  out_shares <= 0.1% of shares
sell rate = 1 − (held positions finished in the last 90 days / all positions finished in the last 90 days)
```

- A position counts as "sold" if it sold or merged more than 0.1% of its shares before the end. That covers:
  - a partial sale whose rest was held to the result;
  - a full sale before the result (`exit`).
- **By money:** the same, weighted by each position's cost: `1 − hold_money_90`.
- **Code:**
  - `Profile.at()`, keys `hold_90` and `hold_money_90`;
  - the `held` flag in `Profile.__init__`, `profile.py`, lines 107–112.
- **The filter used the count by positions,** as I proposed in chat. Section 6 notes where the money version gives a different answer.

### 4.2 Share of buy money at 90¢ or more

```
buys      = every TRADE BUY with size > 0 in the last 90 days      (walkforward.buys_of)
90c share = sum(usdc of buys with price >= 0.90) / sum(usdc of all those buys)
```

- This is by money, over 90 days: the same window as the sell rate.
- The count of buys is given in the evidence too.

### 4.3 Realized PnL over 7, 14 and 30 days

```
PnL d days = sum(pnl of positions whose finish time is in [T − d days, T))
```

- This uses the same prefix sums as the profile (`Profile.cum_pnl`, `Profile._sum`), so each window is exactly 7, 14 or 30 days, whatever the wallet's age.
- Only finished positions count. Open positions add nothing, and neither do rewards or rebates.
- "All positive" means each of the three is above $0. A wallet with no finished position in a window has $0 there and fails.

---

## 5. Evidence per wallet

**Columns of the evidence tables:**
- "Finished 90d" breaks down how the positions ended: held to a known result, held to a redeem, sold out, or partly sold and then resolved.
- "Best position" is the largest single position PnL in the window. It shows whether one position made the window's result.

### 5.1 The five that passed

**1. 0x0a0c…a853**: high volume, almost never sells.

| | |
|---|---|
| Finished 90d | 5,088: 5,082 held to a known result, 6 partly sold then resolved |
| Sell rate | 6 / 5,088 = 0.12%; by money 0.33% |
| PnL of the sold vs held (90d) | sold +$1,963.14; held +$27,571.07 |
| Buys 90d | 13,002 buys, $320,356.87; at 90¢+: 5 buys, $436.32 = 0.14% |
| 7d | +$2,962.69 on $44,761.45 cost, 452 positions, 211 won, best +$781.65 |
| 14d | +$8,444.28 on $89,212.11, 847 positions, 406 won |
| 30d | +$28,271.61 on $176,665.77, 1,663 positions, 826 won, best +$1,019.39 |

**2. 0x37c6…d002**: passes by count; **fails by money.**

| | |
|---|---|
| Finished 90d | 282: 276 held, 6 partly sold then resolved |
| Sell rate | 6 / 282 = 2.13%; **by money 15.37%**, because its sales were in its big positions |
| PnL of the sold vs held (90d) | sold −$1,911.22; held +$43,598.27 |
| Buys 90d | 1,664 buys, $59,484.34; at 90¢+: 78 buys, $2,577.96 = 4.33% (close to the 5% limit) |
| 7d | +$9,289.15 on $11,245.20, 26 positions, 22 won, **best +$8,951.60** |
| 14d | +$9,925.37 on $12,817.09, 46 positions, 39 won |
| 30d | +$22,074.17 on $49,397.13, 95 positions, 54 won, **best +$17,142.39** |

One position makes most of each window.

**3. 0x4e36…b486**: one long shot.

| | |
|---|---|
| Finished 90d | 577: 576 held, 1 sold out |
| Sell rate | 1 / 577 = 0.17%; by money 2.74% |
| PnL of the sold vs held (90d) | sold −$144.09; held +$16,063.50 |
| Buys 90d | 860 buys, $5,528.58; at 90¢+: 6 buys, $9.12 = 0.16% |
| 7d | +$16,279.82 on **$837.40** cost, 297 positions, 92 won, **best +$14,915.89** |
| 14d | +$17,178.20 on $1,271.06, 487 positions, 138 won |
| 30d | +$15,919.42 on $5,373.49, 577 positions, 179 won |

- One position paid $14,915.89, 92% of the 7-day PnL.
- Without it, the wallet lost money over 30 days. 30-day PnL minus that position = +$1,003.53, and 14-to-30-day PnL is −$1,258.78.
- The wallet is 23 days old, so the stored profile periods are scaled (section 7.2).

**4. 0xc89f…695b**: very little evidence.

| | |
|---|---|
| Finished 90d | 6, all held |
| Sell rate | 0%; by money 0% |
| Buys 90d | 66 buys, $16,389.17; at 90¢+: none |
| 7d | +$4,738.35 on $15,417.08, 4 positions, 2 won, best +$9,549.81 (the other three lost $4,811.46) |
| 14d | the same 4 positions |
| 30d | +$5,188.34 on $15,967.07, 5 positions, 3 won |

All its numbers rest on 5–6 positions.

**5. 0x3c1d…da77**: thousands of tiny long-shot bets.

| | |
|---|---|
| Finished 90d | 8,530, all held to a known result |
| Sell rate | 0%; by money 0% |
| Buys 90d | 9,191 buys, $2,014.46 (about $0.22 a buy); at 90¢+: none |
| 7d | +$101.48 on $264.47, 1,320 positions, 90 won (7%), best +$4.90 |
| 14d | +$295.82 on $531.72, 2,664 positions, 197 won |
| 30d | +$503.51 on $1,373.39, 6,374 positions, 450 won (7%) |

- It wins about 7% of its bets and is profitable. The bets are far below the $1 minimum order, so a copy would have to scale them up.
- It joined the copy list on 3 Dec at 08:56 UTC; that's why it wasn't in the 2 Dec run.

### 5.2 Dropped at step 3 (more than 5% of buy money at 90¢+)

| Wallet | Sell rate | 90¢+ buys | 90¢+ share of money |
|---|---|---|---|
| 0x3ea0a26c…1f9d | 0% | 6 of 101, $138.97 of $2,056.27 | 6.76% |
| 0x6aaf61a9…78cd | 0% | 5 of 116, $126.65 of $1,982.17 | 6.39% |
| 0xd4ec3dca…2170 | 0% | 5 of 116, $126.65 of $2,077.70 | 6.10% |
| 0xc076b817…9dac | 0% | 84 of 1,219, $942.86 of $7,697.04 | 12.25% |
| 0xfe6765b2…db98 | 0.09% | 778 of 2,655, $30,538.75 of $203,345.93 | 15.02% |
| 0x8a12ad45…b398 | 0% | 438 of 2,757, $3,794.09 of $23,801.38 | 15.94% |
| 0x815c5881…8ddd | 0.02% | 978 of 10,019, $23,045.07 of $125,322.64 | 18.39% |
| 0xb0f6b37e…f6ac | 0% | 123 of 562, $12,894.12 of $53,332.37 | 24.18% |
| 0x00a2106a…fbb | 0.28% | 163 of 1,137, $11,204.34 of $41,309.64 | 27.12% |
| 0xc82602e9…93bf | 0% | 23 of 71, $230.62 of $691.25 | 33.36% |
| 0x80636259…2f3e | 0.43% (by money 34.7%) | 1 of 213, $244.37 of $724.02 | 33.75% |
| 0xb19c3660…7ff2 | 0.30% | 1,882 of 15,187, $17,101.57 of $50,515.20 | 33.85% |

### 5.3 Dropped at step 4 (a window without profit)

| Wallet | PnL 7d / 14d / 30d | Why |
|---|---|---|
| 0x359075d6…2457 | $0 / $0 / $0 | 57 positions finished in 90 days, none in the last 30 |

### 5.4 Between 3% and 5% (not in this group, the likely next one)

| Wallet | Sell rate (positions / money) | 90¢+ money | PnL 7d / 14d / 30d |
|---|---|---|---|
| 0xad89a6ea…e006 | 3.99% / 3.11% | 0% | +$1,446.69 / +$1,187.53 / +$1,013.60 |
| 0x62b33015…9083 | 4.26% / 4.50% | 15.00% | +$310.35 / +$623.44 / +$1,763.51 |
| 0x86c878cd…c867 | 4.27% / 5.00% | 28.01% | +$603.95 / +$10,631.30 / +$30,658.95 |
| 0x0faec81d…d119 | 4.88% / 3.62% | 18.28% | +$284.86 / +$257.00 / +$269.43 |

---

## 6. What to watch in this result

- **Count vs money:**
  - 0x37c6…d002 sells in few positions but those are its biggest: 15.37% of its money was sold early. A cut by money would remove it.
  - 0x8063…2f3e is the same case, at 0.43% by count and 34.7% by money; it was already dropped at step 3.
- **One position carries the result:**
  - 0x4e36…b486 (92% of its 7-day PnL);
  - 0x37c6…d002 (96% of 7 days, 78% of 30 days);
  - 0xc89f…695b (its best position is larger than its whole 7-day PnL).
- **Thin evidence:** 0xc89f…695b has 6 finished positions in 90 days.
- **Look-alike wallets:**
  - 0x3ea0…1f9d, 0x6aaf…78cd, 0xd4ec…2170 and 0x3590…2457 have nearly the same counts: 51–57 positions, all held, none finished in 30 days, 101–119 buys.
  - 0x6aaf…78cd and 0xd4ec…2170 even have the same 90¢+ buys: 5 buys, $126.65.
  - They are likely one trader running several wallets.
- **Not copyable at size:** 0x3c1d…da77 bets about $0.22 at a time.

---

## 7. How the indicators are stored

### 7.1 What is stored, and where

| Indicator | Stored? | Where | Notes |
|---|---|---|---|
| Intermediate sell rate, positions | **Yes, as its complement** | `candidates.db` → `candidates.prof` (JSON) → `hold_90` | sell rate = `1 − hold_90` |
| Intermediate sell rate, money | **Yes, as its complement** | `candidates.prof` → `hold_money_90` | = `1 − hold_money_90` |
| Finished positions, 90 days | Yes | `candidates.prof` → `fin_90` | the sell rate's denominator |
| PnL of held / sold positions, 90 days | Yes | `candidates.prof` → `held_pnl_90`, `sold_pnl_90` | |
| Hours from first buy to last sale (median, sold positions) | Yes | `candidates.prof` → `sold_hold_h_90` | |
| Early exits that don't pay a copy | Yes | `candidates.prof` → `bad_exit_90` | a separate warning, not the sell rate |
| Share of buy money at **90¢+** | **No** | computed for this analysis only | The nearest stored measure is `candidates.share_95`: buy money at **95¢+**, over the wallet's **whole** history, not 90 days. |
| Realized PnL 7 / 14 / 30 days | **Partly** | `candidates.prof` → `pnl_w`, with its periods in `win_days` | Exact 7/14/30 days only for wallets 30+ days old (`win_days` = `[3, 7, 14, 30, age]`, so `pnl_w[1..3]`). For a younger wallet the periods are scaled to its age (23 days old: 3.79, 7.58, 13.26, 18.95, 22.74 days), so no exact 7/14/30. |
| Realized PnL 30 days | Yes | `candidates.pnl_30` column | the same positions; finish time as in section 3 |
| Daily realized PnL windows | Yes, another way | `timeline.db` → `timeline.report` (JSON) → `windows["7d"\|"14d"\|"30d"]["pnl"]` | Booked by calendar day of `close_ts`, so the last day is a partial one. It can differ a little from the exact windows used here. |
| The results of this analysis | **No** | Scratchpad file `sell_evidence.json` (path in section 8) | Not in any database. |

### 7.2 When the stored values change

- `candidates.db` is rewritten by the `refresh` service:
  - for every wallet whose history changed (the sync pulled new rows; `hist_at` = `HistoryReader.version`);
  - for every holder of a market that just resolved;
  - for every wallet put on the recalculation queue (`positions.db` → `recalc_queue`).
- Each row carries `calc_at`, the time its measures are "as of". On the 165 copy wallets in this run, `calc_at` ranged from 2 Dec 20:35 UTC to 3 Dec 08:56 UTC.
- The numbers in this document were recalculated from the rows at 09:05 UTC, so they are newer than some stored values. For every wallet under 5%, the stored `hold_90` matched the recomputed one, or differed by at most a few newly finished positions.

### 7.3 What the filter would need to run permanently

To make this split a rule of the copy list rather than a one-off, the profile would need two more values: the 90¢+ share over 90 days, and exact 7/14/30-day PnL. Both are a few lines in `Profile.at()`, and they would be stored in `candidates.prof` like the rest. Nothing has been changed yet.

---

## 8. How to reproduce

The analysis script is `C:\Users\root_2\AppData\Local\Temp\2\claude\0f6c476f8e9beca4\64fdb630-edee-49ce-b434-3dfed0e57a32\scratchpad\sell_evidence.py`, and it writes `sell_evidence.json` next to it. The scratchpad can be cleared, so the core is repeated here:

```python
from wallet_tracker.history.delta import HistoryReader
from wallet_tracker.history.timeline import load_markets, positions
from wallet_tracker.copycheck.profile import Profile
from wallet_tracker.copycheck.walkforward import buys_of

mk = load_markets([D/"m0112.db", D/"tracker.db", D/"resolutions.db"])
R = HistoryReader(D/"history_full.db")              # snapshot + delta, merged
for w in copy_wallets:                               # candidates.db, status = 'copy'
    rows = R.rows(w)
    pos, _ = positions(rows, mk)
    buys = buys_of(rows)                             # (ts, usd, price, cid, outcome)
    pr = Profile(pos, mk, buys, rows[0]["ts"])
    p = pr.at(now + 1)
    sell_rate       = 1 - p["hold_90"]
    sell_rate_money = 1 - p["hold_money_90"]
    pnl = {d: pr._sum(now + 1 - d * DAY, now + 1)[0] for d in (7, 14, 30)}
    b90 = [b for b in buys if b[0] >= now - 90 * DAY]
    p90 = sum(b[1] for b in b90 if b[2] >= 0.90) / sum(b[1] for b in b90)

keep = [w for w in ... if sell_rate < 0.05]          # step 1
grp  = [w for w in keep if sell_rate <= 0.03          # step 2
        and p90 <= 0.05                               # step 3
        and pnl[7] > 0 and pnl[14] > 0 and pnl[30] > 0]  # step 4
grp.sort(key=lambda w: -pnl[30])                      # descending by 30-day PnL
```

It only reads data: no database is written or changed.
