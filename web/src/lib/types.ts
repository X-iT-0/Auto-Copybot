// Shapes returned by wallet_tracker/server.py.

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

// ---- copy-trading checks (wallet_tracker/copytrade.py)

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

// ---- COPY-M0112 (wallet_tracker/m0112.py)
export type M0112Status = "target" | "watch" | "excluded" | "too_big" | "thin" | "unscored";

export interface M0112Row {
  wallet: string;
  scored_at: number;
  model_version: number | null;
  status: M0112Status;
  safety: number | null; // 0..100
  n: number; // copy ratio 1:n
  n_min: number;
  n_max: number | null;
  excluded: string[]; // X rules failed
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
  threshold: number;
  top: number | null; // rank mode: copy the top `top`%
  cutoff: number | null; // lowest safety factor inside that top
  scored: number;
  rows: M0112Row[];
}

export interface M0112Rule {
  id: string;
  label: string;
  value: number | null;
  shown: string;
  rule: string;
  passed: boolean | null;
}

export interface M0112Wallet {
  wallet: string;
  scored_at: number;
  model_version: number | null;
  status: M0112Status;
  safety: number | null;
  exclusions: M0112Rule[];
  ratio: { n: number; n_min: number; n_max: number | null; exposure: number; p10: number | null; copyable: boolean };
  summary: Record<string, number | null>;
  features: Record<string, number | null>;
  /** every weighted indicator: effect = weight × z, in log-odds from the average wallet; they add up */
  contributions: { name: string; value: number | null; average?: number; z?: number; weight?: number; effect: number }[];
  baseline?: number | null; // safety of an average wallet of the same style, 0..100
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

export interface M0112Model {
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

// ---- live view (wallet_tracker/live.py)
export interface LivePosition {
  token: string;
  title: string | null;
  outcome: string | null;
  size: number | null;
  avg_price: number | null;
  cur_price: number | null;
  value: number | null;
  pnl: number | null;
  cost: number | null;
  end_date: string | null;
  slug: string | null;
}

export interface LiveTarget {
  wallet: string;
  status: M0112Status | null;
  safety: number | null;
  n: number;
  why: string[]; // "threshold", "top 10%", "pinned"
  style: string | null;
  copy_pnl30: number | null;
  positions: LivePosition[];
  last_fill: number | null;
}

export interface CopyEstimate {
  want_usd?: number;
  n?: number;
  skip?: string;
  cap?: number;
  filled_usd?: number;
  unfilled_usd?: number;
  shares?: number;
  avg_price?: number | null;
  vs_theirs?: number | null;
  best_ask?: number | null;
  follow?: string;
}

export interface LiveFill {
  id: string;
  seq?: number;
  tx: string;
  wallet: string;
  token: string;
  side: "BUY" | "SELL";
  usdc: number;
  shares: number;
  fee: number | null;
  price: number | null;
  block_ts: number | null;
  chain_at?: number | null;
  api_at?: number | null;
  role: "maker" | "taker" | null;
  title?: string | null;
  outcome?: string | null;
  n?: number;
  copy?: CopyEstimate;
}

export interface LiveDelays {
  chain_median_s: number | null;
  chain_n: number;
  api_median_s: number | null;
  api_n: number;
}

export interface LiveSnapshot {
  now: number;
  settings: CopySettings;
  top: number;
  cutoff: number | null;
  targets: LiveTarget[];
  fills: LiveFill[];
  seq: number;
  delays: LiveDelays;
  ws: { connected: boolean; tokens: number; messages: number; since: number | null; error: string | null };
  chain: { block: number | null; polled_at: number | null; error: string | null };
  api: { polled_at: number | null; error: string | null; round_s: number | null };
  pins: string[];
}

export interface LiveTokenView {
  token: string;
  title: string | null;
  outcome: string | null;
  book: { bids: [number, number][]; asks: [number, number][]; ts: number; best_bid: number | null; best_ask: number | null } | null;
  tape: { ts: number; price: number; size: number; side: string | null; tx: string | null; target: boolean }[];
  ver: number;
}

// ---- paper bot (wallet_tracker/bot.py)
export interface BotSettings {
  select: "threshold" | "rank";
  daily_stop: number; // share of bankroll
  streak_pause: number;
  early_sell_price: number;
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

export interface BotWallet {
  wallet: string;
  selected: boolean;
  paused: { reason: string; at: number } | null;
  ratio: number | null;
  budget: number | null;
  safety: number | null;
  exposure: number;
  realized: number;
  unrealized: number;
  open: number;
  streak: number;
}

export interface BotSnapshot {
  mode: "paper";
  settings: BotSettings;
  killed: boolean;
  account: { bankroll: number; cash: number; started_at: number; day: string; day_start_equity: number; day_stopped: boolean };
  equity: number;
  exposure: number;
  realized: number;
  unrealized: number;
  pnl: number;
  wallets: BotWallet[];
  open: BotPosition[];
  closed: BotPosition[];
  decisions: BotDecision[];
  counts: Record<string, number>;
  slippage: { n: number; avg_vs_theirs: number | null; fill_rate: number | null };
  events: { ts: number; kind: string; wallet: string | null; text: string }[];
  equity_curve: { ts: number; equity: number; cash: number; exposure: number }[];
}
