// Shapes returned by wallet_tracker/server/app.py.

export interface WalletRow {
  wallet: string;
  age_days: number | null;
  created_ts: number | null;
  last_trade_ts: number | null;
  cash: number | null;
  open_value: number | null;
  volume_usdc: number | null;
  trade_count: number | null;
  market_count: number | null;
  closed_count: number | null;
  open_count: number | null;
  avg_bet: number | null;
  pnl: number | null;
  win_rate: number | null; // 0..1
  max_drawdown: number | null;
  categories: Record<string, number>; // category slug -> markets in it
  truncated: boolean; // more positions than the tracker loads; numbers cover the newest
  metrics_at: number;
}

export interface WalletPage {
  total: number;
  rows: WalletRow[];
}

export interface TrackerStatus {
  feed_trades?: number;
  feed_gaps?: number;
  scored?: number;
  scored_per_min?: number;
  backlog?: number;
  score_errors?: number;
  copy_checked?: number;
  copy_per_min?: number;
  copy_errors?: number;
}

export interface Status {
  now: number;
  tracker: TrackerStatus;
  tracker_running: boolean;
  feed_lag_s: number | null;
  wallets_known: number;
  wallets_with_metrics: number;
  categories: Record<string, string>; // slug -> label
}

// ---- copy-trading checks (wallet_tracker/copycheck/replay.py)

export interface CopySettings {
  ratio: number; // copy 1:ratio of each buy
  min_order: number; // smallest order you can place, $
  slippage: number; // price paid above the wallet's fill, 0.03 = 3c
  bankroll: number; // $
}

export interface CopyRow {
  wallet: string;
  checked_at: number;
  failed: number;
  na: number;
  checks_total: number | null;
  score: number | null; // copy PnL 30d / copy max drawdown
  copy_pnl: number | null;
  copy_mdd: number | null;
  win_rate: number | null; // 0..1, 30d
  win_rate_10: number | null;
  edge: number | null; // win rate - (entry + slippage)
  avg_entry: number | null; // 0..1
  max_entry: number | null;
  streak: number | null;
  active_days: number | null;
  positions: number | null;
  pnl: number | null; // all-time realized
  last_trade_ts: number | null;
  failed_checks: string[];
}

export interface CopyPage {
  total: number;
  checked: number;
  passing: number;
  candidates: number;
  settings: CopySettings;
  rows: CopyRow[];
}

export interface CopyCheck {
  id: string;
  group: string;
  label: string;
  value: number | null;
  shown: string;
  rule: string;
  passed: boolean | null; // null = not enough data
}

export interface CopyReport {
  wallet: string;
  checked_at: number;
  settings: CopySettings;
  summary: { failed: number; na: number; total: number; positions: number; open_positions: number; copy_cost: number };
  checks: CopyCheck[];
  truncated: boolean;
  stale_settings: boolean;
}

export interface CopySettingsResponse {
  settings: CopySettings;
  defaults: CopySettings;
  limits: Record<keyof CopySettings, [number, number]>;
}

// ---- COPY-M0112 (wallet_tracker/model/m0112.py)
export type M0112Status = "target" | "watch" | "excluded" | "too_big" | "thin" | "unscored";

export interface M0112Row {
  wallet: string;
  scored_at: number;
  model_version: number | null;
  status: M0112Status;
  safety: number | null; // since 28 Nov 2026: chance (%) that copying for the next 14 days ends in profit (older models: expected return, %)
  exp_ret?: number | null; // fraction: typical copy return per $ over the next 14 days
  usd14?: number | null; // typical copy $ result over the next 14 days at the bankroll
  rank?: number | null; // chance × typical return: what the Copy list and bots A and B sort by
  pnl_7?: number | null; // the wallet's own realized PnL, 7 / 30 days
  pnl_30?: number | null;
  win_30?: number | null;
  active_30?: number | null;
  pos_weeks_4?: number | null; // of the last 4 weeks, how many ended in profit
  p_safe?: number | null; // 0..100, chance of a safe fortnight (bot c, "Smooth")
  score_pct?: number | null; // 0..100: the score beats this % of training wallet-fortnights of its style
  style?: M0112Style | null;
  pnl_per_volume?: number | null; // own 90d PnL / volume traded
  own_ret90?: number | null; // fraction
  win_rate90?: number | null; // fraction
  n: number; // copy ratio 1:n
  n_min: number;
  n_max: number | null;
  excluded: string[]; // hard rules failed
  copy_pnl30: number | null;
  copy_mdd30: number | null;
  own_pnl30: number | null;
  slope30: number | null; // copy PnL $/day, linear fit over 30 days
  r2_30: number | null;
  trades_day: number | null;
  active_days: number | null;
  max_streak: number | null;
  positions30: number | null;
  last_buy: number | null;
  top_pct: number | null; // rank among every scored wallet: "top x%"
}

export interface M0112Page {
  total: number;
  counts: Partial<Record<M0112Status, number>>;
  threshold: number; // legacy
  top: number | null; // rank mode: copy the top `top`%
  cutoff: number | null; // lowest expected return (%) inside that top
  scored: number;
  rows: M0112Row[];
}

export interface M0112Rule {
  id: string;
  label: string;
  value: number | null;
  shown: string;
  rule: string;
  passed: boolean | null; // null = no data, or the rule doesn't apply (information rows always null)
  hard?: boolean; // false = information only
}

/** One line of the percentile model (models before 28 Nov 2026). */
export interface M0112Contribution {
  name: string;
  value: number | null;
  pct: number; // 0..100: share of training snapshots with a lower value
  weight: number;
  points: number; // weight × (pct − 50); the lines add up to `score`
}

/** One reason of the copy model: how much this indicator moved the wallet's chance of profit. */
export interface M0112Reason {
  name: string;
  value: number;
  pct: number | null; // 0..100: share of training snapshots with a lower value
  typical: number | null; // the typical (median) training wallet's value
  effect: number; // percentage points of chance of profit, vs. the same wallet with the typical value
}

export interface M0112Wallet {
  wallet: string;
  scored_at: number;
  model_version: number | null;
  status: M0112Status;
  safety: number | null; // expected copy return, %
  exclusions: M0112Rule[];
  ratio: { n: number; n_min: number; n_max: number | null; exposure: number; p10: number | null; copyable: boolean };
  summary: Record<string, number | null>;
  features: Record<string, number | null>;
  contributions: (M0112Contribution | M0112Reason)[];
  p_profit?: number | null; // 0..1, chance that copying for the next 14 days ends in profit
  usd14?: number | null;
  rank?: number | null;
  exp_ret?: number | null; // fraction: typical (older models: expected) copy return per $ over the next 14 days
  score?: number | null; // points, the sum of the contributions
  score_pct?: number | null; // 0..100
  p_safe?: number | null; // 0..100
  baseline?: number | null; // fraction: expected return of an average wallet of this style (score 0)
  style?: M0112Style | null;
  sample: number;
}

export interface M0112Metrics {
  n: number;
  base_rate: number | null;
  auc: number | null;
  log_loss: number | null;
  brier: number | null;
  at_threshold: { n: number; safe_rate: number | null };
  calibration: { from: number; to: number; n: number; predicted: number; actual: number }[];
}

export interface M0112Feature {
  name: string;
  rho: number;
  rho_early: number;
  rho_late: number;
  kept: boolean;
  w_corr: number;
  w_ridge: number;
  sign_dropped?: boolean;
}

export type M0112Style = "low" | "mid" | "high";

export interface M0112Group {
  n: number; // training snapshots of this style
  base_rate: number;
  rho: number[]; // the style's own correlations, by feature index
  w: number[]; // weights in use: the style's correlations shrunk toward the all-wallet ones
}

export interface M0112RetFeature {
  name: string;
  rho: number;
  rho_early: number;
  rho_late: number;
  kept: boolean;
  w: number;
  q: number[];
}

export interface M0112RetCalib {
  x: number[];
  y: number[];
  raw?: number[];
  n?: number[];
  q?: number[];
}

/** The return model: expected copy return per $ over the next 14 days. */
export interface M0112RetModel {
  target: string;
  slippage: number;
  features: M0112RetFeature[];
  groups?: Partial<Record<M0112Style, { n: number; w: number[]; rho: number[]; mean_ret: number; calib: M0112RetCalib }>>;
  calib: M0112RetCalib;
  rows: number;
  mean_ret: number;
}

export interface M0112RetPick {
  n: number;
  ret: number | null; // fraction
  weeks: number;
  beat_all: number;
}

export type M0112RetPickKey = "all" | "top20" | "top5" | "top25" | "eligible" | "eligible_top25" | "eligible_top10";

export interface M0112WalkForwardRet {
  folds: ({ t: number; train: number; test: number; rho: number } & Partial<Record<M0112RetPickKey, { n: number; ret: number | null }>>)[];
  summary: Partial<Record<M0112RetPickKey, M0112RetPick>>;
}

export type M0112GbmPickKey = "all" | "top10" | "top25" | "top50" | "eligible_top25";

export interface M0112GbmPick {
  n: number;
  ret: number | null; // fraction
  win: number | null; // share of picks copied at a profit
  median_usd: number | null;
  weeks: number;
  weeks_up: number;
}

/** The copy model (28 Nov 2026): chance of profit and typical return, gradient-boosted trees on every indicator. */
export interface M0112Gbm {
  names: string[];
  rows: number;
  base_win: number;
  base_ret: number;
}

export interface M0112Model {
  gbm?: M0112Gbm | null;
  walk_forward_gbm?: { folds: ({ t: number; test: number; auc: number | null } & Partial<Record<M0112GbmPickKey, Omit<M0112GbmPick, "weeks" | "weeks_up">>>)[]; summary: Partial<Record<M0112GbmPickKey, M0112GbmPick>>; auc: number | null } | null;
  ret?: M0112RetModel | null;
  walk_forward_ret?: M0112WalkForwardRet | null;
  slippage?: number;
  groups?: Partial<Record<M0112Style, M0112Group>>;
  version: number;
  trained_at: number;
  method: "corr" | "ridge";
  rows: number;
  dates: number;
  base_rate: number;
  features: M0112Feature[];
  walk_forward: {
    folds: { t: number; train: number; test: number; corr: number | null; ridge: number | null; global?: number | null }[];
    corr: M0112Metrics | null;
    ridge: M0112Metrics | null;
    global?: M0112Metrics | null;
  };
  settings: { min_order: number; slippage: number; bankroll: number };
}

export interface M0112Job {
  at: number;
  active: number;
  active_loaded: number;
  idle: number;
  idle_loaded: number;
  per_min: number;
  errors: number;
  snapshots: number;
  labelled: number;
  model_version: number | null;
}

export interface M0112ModelResponse {
  model: M0112Model | null;
  job: M0112Job | null;
  job_running: boolean;
  threshold: number;
}

// ---- paper bots (wallet_tracker/bots/paper.py): a = max return, b = return guarded, c = smooth
export type BotName = "a" | "b" | "c";

export interface BotSettings {
  daily_stop: number; // share of bankroll
  streak_pause: number; // 0 = off
  suggest: number; // how many wallets the model suggests
  max_trade: number; // share of equity per buy
  max_market: number; // share of equity in one market
  reserve: number; // share of equity always kept in cash
  per_wallet: number;
  max_ratio: number;
}

export interface BotPosition {
  wallet: string;
  token: string;
  title: string | null;
  outcome: string | null;
  shares: number;
  cost: number;
  fees: number;
  proceeds: number;
  opened_at: number;
  closed_at: number | null;
  status: "open" | "closed";
  pnl: number | null;
  payout: number | null;
  mark_now?: number;
  value?: number;
  unrealized?: number;
}

export interface BotDecision {
  id: string;
  ts: number;
  wallet: string;
  action: "buy" | "sell" | "skip" | "error";
  reason?: string;
  ratio?: number;
  want?: number;
  trimmed_from?: number | null;
  trimmed_by?: string | null;
  cap?: number;
  shares?: number;
  usd?: number;
  fee?: number;
  avg_price?: number | null;
  vs_theirs?: number | null;
  unfilled?: number;
  fraction?: number;
  unsold_shares?: number;
  their: { side: string; price: number | null; usdc: number; shares: number; block_ts: number | null; chain_at?: number | null };
  title: string | null;
  outcome: string | null;
  decided_at: number;
}

/** One wallet's block: everything the bot did with it and what it made or lost. */
export interface BotWallet {
  wallet: string;
  listed: boolean;
  paused: { reason: string; at: number } | null;
  ratio: number | null;
  budget: number | null;
  exp_ret: number | null; // typical copy return per $, next 14 days (fraction)
  p_profit?: number | null; // 0..1, chance the copy ends in profit
  usd14?: number | null;
  p_safe: number | null; // 0-100, the old safe-fortnight model
  style: string | null;
  excluded: string[]; // hard rules failed in today's model run
  cash: number | null; // the wallet's own cash on the chain
  exposure: number;
  realized: number;
  unrealized: number;
  pnl: number;
  open_n: number;
  closed_n: number;
  won: number;
  streak: number;
  buys: number;
  sells: number;
  skips: number;
  spent: number;
  avg_slip: number | null;
  their_buys: number;
  under_min: number;
  copied_share: number | null;
  under_min_share: number | null;
  open: BotPosition[];
  closed: BotPosition[];
  decisions: BotDecision[];
}

export interface BotSuggestion {
  wallet: string;
  status: string | null;
  exp_ret: number | null;
  p_profit?: number | null;
  usd14?: number | null;
  p_safe: number | null;
  style: string | null;
  win_rate90: number | null;
  mdd: number | null; // copy drawdown 30d, share of bankroll
  trades_day: number | null;
  pnl_per_volume: number | null;
  copy_pnl30: number | null;
  n: number | null;
  listed: boolean;
  cash: number | null;
}

export interface BotSnapshot {
  name: BotName;
  label: string;
  description: string;
  mode: "paper";
  settings: BotSettings;
  killed: boolean;
  account: { bankroll: number; cash: number; started_at: number; day: string; day_start_equity: number; day_stopped: boolean };
  equity: number;
  exposure: number;
  realized: number;
  unrealized: number;
  pnl: number;
  list: string[];
  suggestions: BotSuggestion[];
  wallets: BotWallet[];
  decisions: BotDecision[];
  counts: Record<string, number>;
  slippage: { n: number; avg_vs_theirs: number | null; fill_rate: number | null };
  events: { ts: number; kind: string; wallet: string | null; text: string }[];
  equity_curve: { ts: number; equity: number; cash: number; exposure: number }[];
}

export interface BotsSummary {
  bots: { name: BotName; label: string; description: string; equity: number; pnl: number; listed: number }[];
  killed: boolean;
  my_account?: MyAccount;
}

/** The user's own Polymarket account (address from .env; public data only, read-only) */
export interface MyAccount {
  address: string | null;
  at?: number;
  cash?: number | null;
  open_n?: number | null;
  open_value?: number | null;
  pnl?: number | null;
  fees?: number | null;
  volume?: number | null;
  trades?: number | null;
}

// ---- local sign-in (wallet_tracker/server/auth.py)
export interface AccountSettings {
  lock_minutes: number;
  polymarket_address: string | null;
}

export interface User {
  id: number;
  email: string;
  name: string;
  created_at: number;
  settings: AccountSettings;
}

export type AuthStateName = "none" | "signed_out" | "locked" | "active";

export interface AuthState {
  has_account: boolean;
  state: AuthStateName;
  user: User | null;
  lock_s: number | null;
  idle_s: number | null;
}

export interface AccountResponse {
  user: User;
  polymarket: MyAccount | null; // null when this server has no live process (port 8780)
}

export interface Recommended extends BotSuggestion {
  priority: number;
  rank?: number | null;
}

export interface RecommendedPage {
  total: number;
  rows: Recommended[];
}

/** [orders, $ in, PnL, won, lost, open, $ in settled, shares, held won, held lost, held $ in, held shares] — "held" = kept to resolution. */
export type BracketCell = [number, number, number, number, number, number, number, number, number, number, number, number];
/** Cells of one period, keyed "sizeBand,priceBand" (indexes into size_bands / price_bands). */
export type BracketCells = Record<string, BracketCell>;

export interface BracketBands {
  size_bands: string[];
  price_bands: string[];
  periods: string[];
  cell: string[];
}

export type Verdict = "copy" | "reduce" | "skip" | "few";

/** The copy verdict of one band, with what it rests on (z = edge / its standard error). */
export interface CellVerdict {
  v: Verdict;
  z: number | null;
  edge: number | null;
  ret: number | null;
  settled: number;
  held: number;
  suspect: boolean;
}

export interface WindowVerdict {
  cells: Record<string, CellVerdict>;
  pnl: number;
  kept_pnl: number;
  skip_pnl: number;
  usd: number;
  skip_usd: number;
  copy: number;
  reduce: number;
  skip: number;
  few: number;
  suspect: number;
}

export interface BracketsWallet extends BracketBands {
  wallet: string;
  built_at: number;
  windows: Record<string, BracketCells>;
  verdicts: Record<string, WindowVerdict>;
}

/** All wallets: how many wallets get each verdict in a band, and the PnL of the copy and skip ones. */
export interface VerdictOverall {
  copy: number;
  reduce: number;
  skip: number;
  few: number;
  copy_pnl: number;
  skip_pnl: number;
}

export interface BracketsOverall extends BracketBands {
  wallets: number;
  windows: Record<string, Record<string, { sum: BracketCell; wallets: number; leaking: number }>>;
  verdicts: Record<string, Record<string, VerdictOverall>>;
}

export interface BandVerdictRow {
  wallet: string;
  shortlist: number;
  type: string | null;
  orders: number;
  usd: number;
  pnl: number;
  kept_pnl: number;
  gain: number;
  skip_usd: number;
  n_copy: number;
  n_reduce: number;
  n_skip: number;
  n_few: number;
  n_suspect: number;
  best: string | null;
  worst: string | null;
  /** From the candidate lists: copy | observe | null; copy size now (0.5 = half, back from a short pause). */
  list?: string | null;
  size?: number | null;
  gap_days?: number | null;
  pause_days?: number | null;
  note?: string | null;
}

export interface BandVerdictsPage extends BracketBands {
  win: string;
  scope: string;
  sort: string;
  built_at: number | null;
  total: { wallets: number; pnl: number; kept_pnl: number; with_skip: number; with_copy: number; with_suspect: number };
  rows: BandVerdictRow[];
}

// Copy lists (candidates.db): the evidence rule tested walk-forward on 1 Dec 2026.
export type CandidateList = "copy" | "half" | "observe";
export type CheckId = "profit" | "evidence" | "recent" | "price95" | "pause";
export interface CandidateCheck { id: CheckId; label: string; rule: string; value: number | string | null; passed: boolean }
export interface Candidate {
  wallet: string;
  status: "copy" | "observe";
  list: CandidateList;
  size: number;
  pause_days: number | null;
  returned_at: number | null;
  note: string | null;
  held: number;
  edge: number | null;
  z: number | null;
  money_z: number | null;
  mean_ret: number | null;
  pnl: number;
  pnl_30: number;
  roi: number | null;
  finished: number;
  age_days: number | null;
  active_30: number | null;
  last_buy_gap_days: number | null;
  last_buy: number | null;
  share_95: number | null;
  buy_money: number | null;
  score: number;
  strength: number;
  checks: CandidateCheck[];
  missing: CheckId[];
  m0112?: { status: M0112Status; chance: number | null; exp_ret: number | null } | null;
}
export interface CandidatesPage {
  list: CandidateList;
  sort: string;
  total: number;
  counts: Record<CandidateList, number>;
  built_at: number;
  rows: Candidate[];
  missing: Partial<Record<CheckId, number>>;
  excluded: { scanned: number; loss: number; few: number; weak: number; empty: number } | null;
}
