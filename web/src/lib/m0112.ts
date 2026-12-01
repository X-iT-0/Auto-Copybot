// COPY-M0112 vocabulary shared by the Copy wallets page: indicator names, statuses, the three lists and number formats.
import type { M0112Row, M0112Status } from "../lib/types";

/** Plain-language names of the model's indicators (feature names in wallet_tracker/model/m0112.py). */
export const FEATURE_LABELS: Record<string, string> = {
  active_days: "Active days (buys), 30d", last_buy: "Hours since last buy", fills_per_day: "Fills per day", rebates: "Share of PnL from rebates",
  pairs: "Merges/splits, 90d", sample: "Finished positions, 30d", smallest: "Smallest copy ÷ minimum order", spread: "Bet size range (90th ÷ 10th)",
  skipped: "Buy dollars too small to copy", max_entry: "Highest average entry", above_70: "Buy dollars above 70¢", avg_entry: "Average entry price",
  edge: "Copy edge (win rate − entry − slippage)", win_rate: "Win rate 30d, lower bound", trend: "Win rate 10d − 30d", copy_pnl: "Copy PnL 30d ÷ bankroll",
  blocks: "10-day blocks in profit", streak30: "Longest losing streak, 30d", streak90: "Longest losing streak, 90d", streak_usd: "Worst streak loss ÷ bankroll",
  mdd: "Copy drawdown ÷ bankroll", capital: "Peak money tied up ÷ bankroll", recovery: "Copy PnL ÷ drawdown", hedging: "Hedged markets share",
  early_exit: "Sold before resolution share", partial_exit: "Partly sold share", size_cv: "Bet size variation", chasing: "Bet after loss ÷ after win",
  revenge: "Buys after a loss ÷ after a win", avg_down: "Averaged down share", all_in: "Largest ÷ median bet", lottery: "Buy dollars under 10¢",
  pace: "Day-to-day money variation", x1: "X1 hedged markets", x2: "X2 sold under 97¢ share", x3: "X3 buys at 95¢+ share", x4: "X4 longest streak on record",
  x5: "X5 copy drawdown", x6: "X6 days traded of 30", x4_n4: "Streaks of 4+, 90d", x4_per100: "Streaks of 3+ per 100", own_return30: "Wallet's own return, 30d",
  slope30: "Daily PnL slope, 30d", r2_30: "Steadiness of the climb (R²)", slope_change: "Slope 10d − 30d", trades_day: "Buys per day",
  log_n: "Copy ratio (log)", headroom: "Room above the minimum order", size_z: "Bet size now vs its normal", entry_z: "Entry price now vs its normal",
  wr_shift: "Win rate 10d − 90d", pace_ratio: "Pace now ÷ its normal",
  copy_return30: "Copy return per dollar, 30d", edge90: "Edge after slippage, 90d", loss_to_win: "Wins one loss wipes out",
  worst_vs_profit: "Worst single loss ÷ 90d profit", style_entry: "Average entry (style)",
  own_ret90: "Wallet's own return, 90d", own_pnl90: "Wallet's own PnL, 90d", total_pnl: "Wallet's all-time PnL", volume90: "Volume traded, 90d",
  pnl_per_volume: "PnL per $ traded, 90d", volume_per_pnl: "Volume traded per $ of PnL", open_cost: "Money in open positions",
  open_vs_daily_volume: "Open money ÷ daily volume", avg_bet: "Average bet", win_rate90: "Win rate, 90d", hedge_rate: "Hedged markets share",
  sold_under95: "Sold under 95¢ share", b95_count: "Buys at 95¢+ (by count)", d95_dollars: "Buy dollars at 95¢+", max_streak90: "Longest losing streak, 90d",
  streaks4_90: "Losing streaks of 4+, 90d", streaks3_per100: "Losing streaks of 3+ per 100 positions", active_days30: "Days traded of the last 30",
  trading_age: "Days since its first trade", age_censored: "History older than our records", account_age: "Account age, days",
  lag_to_first_trade: "Days from account creation to first trade",
  pnl_7: "Own realized PnL, 7d", pnl_14: "Own realized PnL, 14d", pnl_30: "Own realized PnL, 30d", pnl_40: "Own realized PnL, 40d", pnl_60: "Own realized PnL, 60d",
  ret_7: "Own return, 7d", ret_14: "Own return, 14d", ret_30: "Own return, 30d", ret_40: "Own return, 40d", ret_60: "Own return, 60d",
  npos_7: "Finished positions, 7d", npos_14: "Finished positions, 14d", npos_30: "Finished positions, 30d", npos_40: "Finished positions, 40d", npos_60: "Finished positions, 60d",
  win_7: "Win rate, 7d", win_14: "Win rate, 14d", win_30: "Win rate, 30d", win_40: "Win rate, 40d", win_60: "Win rate, 60d",
  trades_7: "Trades, 7d", trades_14: "Trades, 14d", trades_30: "Trades, 30d", trades_40: "Trades, 40d", trades_60: "Trades, 60d",
  vol_7: "Volume, 7d", vol_14: "Volume, 14d", vol_30: "Volume, 30d", vol_40: "Volume, 40d", vol_60: "Volume, 60d",
  active_7: "Days active of 7", active_14: "Days active of 14", active_30: "Days active of 30", active_40: "Days active of 40", active_60: "Days active of 60",
  pos_weeks_4: "Profitable weeks of the last 4", pos_weeks_8: "Profitable weeks of the last 8", pos_week_streak: "Profitable weeks in a row, now",
  pnl_before_streak: "PnL before the profitable run", pnl_in_streak: "PnL during the profitable run", learned: "Lost first, then 3+ profitable weeks",
  neg_weeks_8: "Losing weeks of the last 8", worst_week_8: "Worst week, last 8", best_week_8: "Best week, last 8",
  weekly_pnl_slope: "Weekly PnL trend (slope), 8 weeks", weekly_pnl_r2: "Weekly PnL steadiness (R²), 8 weeks",
  pos_day_share_30: "Share of days in profit, 30d", max_gap_30: "Longest pause (days), 30d", cum_slope_30: "Cumulative PnL slope ÷ money in, 30d",
  cum_r2_30: "Cumulative PnL steadiness (R²), 30d", pnl_trend_14: "PnL last 14d − the 14d before", ret_trend_14: "Return last 14d − the 14d before",
  win_trend_14: "Win rate last 14d − the 14d before", active_trend_14: "Active days last 14d − the 14d before", trades_trend_14: "Trades last 14d vs the 14d before (log)",
  pnl_30_vs_prev30: "PnL last 30d − the 30d before", pnl_all: "Own realized PnL, all history we hold", avg_bet_30: "Average bet, 30d",
};

export const STYLE_LABELS: Record<string, string> = {
  low: "Low-price trader (buys mostly under 45¢)",
  mid: "Mid-price trader (buys mostly at 45–70¢)",
  high: "High-price trader (buys mostly at 70¢+)",
};

export const STYLE_SHORT: Record<string, string> = { low: "Under 45¢", mid: "45–70¢", high: "70¢+" };

export const label = (k: string) => FEATURE_LABELS[k] ?? k;

/** Expected return given in percent: +4.3%, −1.2%. */
export function fmtRet(x: number | null | undefined, digits = 1) {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  const v = Math.abs(x) < 0.5 / 10 ** digits ? 0 : x;
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)}%`;
}

/** Same, from a fraction (0.043 = +4.3%). */
export const fmtRetFrac = (x: number | null | undefined, digits = 1) => fmtRet(x === null || x === undefined ? x : x * 100, digits);

export const STATUS: Record<M0112Status, { text: string; cls: string; title: string }> = {
  target: { text: "Copy", cls: "ok", title: "Passes every hard rule, copyable at your bankroll, enough data, a chance of profit of 60%+ and a typical copy return above 0" },
  watch: { text: "Watch", cls: "mid", title: "Passes every hard rule, but its chance of profit is under 60% or its typical copy return is 0 or below" },
  excluded: { text: "Excluded", cls: "bad", title: "Fails a hard rule" },
  too_big: { text: "Too big", cls: "bad", title: "Its open positions don't fit your bankroll at a ratio that still clears the minimum order" },
  thin: { text: "Thin", cls: "mid", title: "Fewer than 10 finished positions in 30 days: too little to judge" },
  unscored: { text: "No model", cls: "mid", title: "No model trained yet" },
};

export const signed = (x: number | null | undefined) => (x === null || x === undefined ? "" : x > 0 ? "profit" : x < 0 ? "loss" : "");

/** "Copy" in the rank tab: the top share of every scored wallet's expected return */
export const TOPS = [1, 5, 10, 20];

export function fmtTop(p: number) {
  return p < 10 ? `${p.toFixed(1)}%` : `${Math.round(p)}%`;
}

export function fmtN(n: number) {
  return n >= 100 ? Math.round(n).toLocaleString() : n >= 10 ? n.toFixed(0) : String(Math.round(n * 10) / 10);
}

export type ListKey = "copy" | "observation" | "excluded";

/** The three lists of plan v2 (stage 6), built from today's model statuses. */
export const LISTS: { key: ListKey; label: string; tone: string; statuses: M0112Status[]; blurb: string }[] = [
  { key: "copy", label: "Copy list", tone: "ok", statuses: ["target"], blurb: "Passes every hard rule, fits your bankroll, enough data, and meets the copy rule." },
  { key: "observation", label: "Observation", tone: "watch", statuses: ["watch", "thin", "unscored"], blurb: "Not excluded, not yet proven: each wallet shows what it is missing." },
  { key: "excluded", label: "Excluded", tone: "bad", statuses: ["excluded", "too_big"], blurb: "Can't be copied at your size: fails a hard rule or doesn't fit your bankroll." },
];

const RULE_SHORT: Record<string, string> = {
  X: "X hedging", Y: "Y sells under 95¢", B: "B buys at 95¢+ (count)", D: "D buys at 95¢+ ($)", R: "R rebate earner",
};

/** Why a wallet sits in its list: what an observed wallet still misses, or why an excluded one can't be copied. */
export function whyText(r: M0112Row, top: number | null): string {
  switch (r.status) {
    case "target":
      return top != null ? `In the top ${top}% by chance of profit` : `Chance of profit ${r.safety?.toFixed(0) ?? "—"}%, typical return ${fmtRetFrac(r.exp_ret)}`;
    case "watch":
      if (top != null) return `Below the top ${top}% by chance of profit`;
      if (r.rank != null && r.safety != null && r.safety < 60) return `Chance of profit ${r.safety.toFixed(0)}%: needs 60%`;
      return `Typical return ${fmtRetFrac(r.exp_ret)}: needs above 0`;
    case "thin":
      return `Only ${r.positions30 ?? 0} finished positions in 30 days: needs 10`;
    case "unscored":
      return "Waiting for the model to score it";
    case "too_big":
      return "Doesn't fit your bankroll at a ratio that clears the minimum order";
    case "excluded":
      return r.excluded.length ? `Fails ${r.excluded.map((x) => RULE_SHORT[x] ?? x).join(", ")}` : "Fails a hard rule";
  }
}

export const listCount = (counts: Partial<Record<M0112Status, number>>, l: (typeof LISTS)[number]) => l.statuses.reduce((a, s) => a + (counts[s] ?? 0), 0);

export function statusTitle(s: M0112Status, page?: { top: number | null } | null) {
  if (page?.top != null && s === "target") return `Passes every hard rule, copyable at your bankroll, and ranks in the top ${page.top}% by chance of profit`;
  if (page?.top != null && s === "watch") return `Passes every hard rule, but ranks below the top ${page.top}% by chance of profit`;
  return STATUS[s].title;
}

/** A weight in plain digits: 0.06, −0.135. */
function fmtW(w: number) {
  const s = Math.abs(w).toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
  return `${w < 0 ? "−" : ""}${s}`;
}

export const fmtPts = (x: number) => `${x >= 0.05 ? "+" : x <= -0.05 ? "−" : ""}${Math.abs(x).toFixed(1)}`;

/** One line of the breakdown in words: where the wallet sits among training wallets, times the weight. */
export function lineText(c: { pct: number; weight: number; points: number }) {
  const p = Math.round(c.pct);
  const where = c.weight >= 0 ? `better than ${p}% of wallets` : `higher than ${p}% of wallets (higher is worse)`;
  return `${where} × weight ${fmtW(c.weight)} = ${fmtPts(c.points)} points`;
}

export function fmtVal(v: number | null) {
  if (v === null || v === undefined) return "no data";
  const a = Math.abs(v);
  return a >= 100 ? Math.round(v).toLocaleString() : a >= 1 ? v.toFixed(2) : v.toFixed(3);
}

export const sgn = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(3)}`;
