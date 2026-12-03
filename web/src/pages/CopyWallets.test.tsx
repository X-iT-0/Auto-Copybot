// The Copy wallets page: the copy rule's four lists, what an observed wallet misses, the wallet drawer and the M0112 model tab.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import CopyWallets from "./CopyWallets";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const W = "0x" + "c".repeat(40);
const metrics = { n: 400, base_rate: 0.4, auc: 0.71, log_loss: 0.6, brier: 0.2, at_threshold: { n: 50, safe_rate: 0.76 },
  calibration: [{ from: 0.7, to: 0.8, n: 50, predicted: 0.74, actual: 0.76 }] };
const ret = {
  target: "copy return per $ over the next 14 days", slippage: 0.01, rows: 2000, mean_ret: 0.004,
  features: [{ name: "pnl_per_volume", rho: 0.08, rho_early: 0.07, rho_late: 0.09, kept: true, w: 0.08, q: [0, 0.01, 0.02] }],
  groups: { mid: { n: 900, w: [0.065], rho: [0.07], mean_ret: 0.006, calib: { x: [-5, 5], y: [-0.01, 0.05] } } },
  calib: { x: [-5, 5], y: [-0.01, 0.05], raw: [-0.01, 0.05], n: [1000, 1000], q: [-5, 0, 5] },
};
const model = {
  version: 3, trained_at: 0, method: "corr", rows: 2000, dates: 10, base_rate: 0.4, slippage: 0.01, settings: { min_order: 1, slippage: 0.01, bankroll: 1000 },
  features: [{ name: "r2_30", rho: 0.2, rho_early: 0.18, rho_late: 0.22, kept: true, w_corr: 0.2, w_ridge: 0.5 }],
  groups: { mid: { n: 900, base_rate: 0.3, rho: [0.25], w: [0.22] } },
  walk_forward: { folds: [], corr: metrics, ridge: metrics, global: metrics },
  ret,
  walk_forward_ret: { folds: [], summary: { all: { n: 5000, ret: 0.006, weeks: 8, beat_all: 0 }, top25: { n: 200, ret: 0.052, weeks: 8, beat_all: 7 } } },
};
const detail = {
  wallet: W, scored_at: 0, model_version: 3, status: "target", safety: 4.3, sample: 39,
  exclusions: [
    { id: "X", label: "Hedged markets", value: 0, shown: "0.0%", rule: "≤ 2%", passed: true, hard: true },
    { id: "B", label: "Buys at 95¢+ by count", value: 0.3, shown: "30%", rule: "no limit for the mid style", passed: null, hard: true },
    { id: "S", label: "Losing streaks", value: 4, shown: "4; 1; 2.0/100", rule: "information (was: longest ≤ 5)", passed: null, hard: false },
  ],
  ratio: { n: 12, n_min: 12, n_max: 95, exposure: 11500, p10: 95, copyable: true },
  summary: { win_rate30: 0.87, avg_entry: 0.43 }, features: { own_ret90: 0.12, pnl_per_volume: 0.021 }, style: "mid",
  exp_ret: 0.043, score: 1.4, score_pct: 91, p_safe: 62.4, baseline: 0.006,
  contributions: [
    { name: "pnl_per_volume", value: 0.021, pct: 91, weight: 0.06, points: 2.46 },
    { name: "hedge_rate", value: 0.4, pct: 70, weight: -0.053, points: -1.06 },
  ],
};

const SETTINGS = { ratio: 30, min_order: 1, slippage: 0.03, bankroll: 1000 };
const LIMITS = { ratio: [1, 10000], min_order: [0.01, 1000], slippage: [0, 0.2], bankroll: [1, 1e9] };
const checks = {
  wallet: W, checked_at: 0, settings: SETTINGS, truncated: false, stale_settings: false,
  summary: { failed: 1, na: 1, total: 32, positions: 41, open_positions: 3, copy_cost: 900 },
  checks: [
    { id: "edge", group: "Results", label: "Copy edge", value: 0.15, shown: "+15.0 pts", rule: "≥ +5 pts", passed: true },
    { id: "spread", group: "Sizing", label: "Size range", value: 14, shown: "14.0×", rule: "≤ 10×", passed: false },
  ],
};
const json = (x: unknown) => new Response(JSON.stringify(x), { status: 200, headers: { "Content-Type": "application/json" } });

const gate = (id: string, passed: boolean, value: number) => ({ id, label: `label ${id}`, rule: `rule ${id}`, value, passed });
const measure = (id: string, cls: string, points: number, max: number) => ({ id, label: `measure ${id}`, class: cls, points, max, classes: [{ class: cls, points }] });
const profile = {
  win_days: [3, 7, 14, 30, 200], pnl_w: [120, 400, -30, 2400, 52000], ret_w: [0.05, 0.08, -0.01, 0.12, 0.18], active_w: [1, 0.86, 0.79, 0.8, 0.6],
  win_rate: 0.71, dd_bets: 4.2, dd_usd: 900, hedge_90: 0.02, bad_exit_90: 0.04, streak2: 3, streak3: 1, streak4: 0, streak5: 0, streak_max: 3, fin_90: 80,
  pause_days: null, pause_class: "none", ret_last10: 0.1, ret_last25: 0.09, ret_last50: 0.1, ret_last100: 0.1,
};
const cand = {
  wallet: W, status: "copy", list: "copy", held: 120, edge: 0.12, z: 7.1, money_z: 3.2, mean_ret: 0.1,
  pnl: 52000, pnl_30: 2400, roi: 0.18, finished: 140, age_days: 200, active_30: 24, last_buy_gap_days: 0.5, last_buy: 0, share_95: 0.1, buy_money: 300000,
  score: 88.4, strength: 7.1, missing: [], profile,
  gates: [gate("recent", true, 2400), gate("price95", true, 0.1)],
  measures: [measure("pattern", "mixed", 5.3, 18.8), measure("evidence", "z 5-10", 13.1, 16.4)],
  m0112: { status: "excluded", chance: 71.2, exp_ret: 0.03 },
};
const observed = {
  ...cand, wallet: "0x" + "1".repeat(40), status: "observe", list: "observe", missing: ["recent", "price95"], share_95: 0.7, pnl_30: -50, score: 31,
  gates: [gate("recent", false, -50), gate("price95", false, 0.7)], m0112: null,
};
const page = (rows: unknown[], list = "copy") => ({
  list, sort: "score", total: rows.length, counts: { copy: 895, observe: 13328 }, built_at: 0, rows,
  missing: list === "observe" ? { price95: 10554, recent: 834, score: 9000 } : {},
  excluded: { scanned: 400000, loss: 200000, weak: 100000, few: 70000, low: 5000, empty: 10 },
});
const weights = {
  fitted_at: 0, picks: 184135, base: -86, copy_min: 50, observe_min: 25, max_share_95: 0.15,
  measures: [{ id: "pattern", label: "Profit by timeframe", classes: [{ class: "recovering", points: 0, picks: 5004 }, { class: "all", points: 18.8, picks: 20399 }] }],
  check: { "score 50+": { picks: 1404, mean: 241.3, median: 56.3, profitable: 0.699, dates_positive: "11 of 11" }, old_rule: { picks: 7769, mean: 130.5, median: 13.5, profitable: 0.639, dates_positive: "11 of 11" } },
};
const E = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
const brackets = {
  wallet: W, built_at: 0, size_bands: ["<$1", "$1–10", "$10–100"], price_bands: ["1–10¢", "10–30¢", "30–60¢"], periods: ["7d", "30d", "90d", "all"], cell: [],
  // $10–100 at 30–60¢: 6,000 orders, $120k bet, +$24k, 5,400 won of 6,000 settled; $1–10 at 1–10¢: 4,000 orders
  windows: { "30d": { "2,2": [6000, 120000, 24000, 5400, 600, 0, 120000, 200000, 5000, 500, 100000, 180000], "1,0": [4000, 8000, -500, 100, 3900, 0, 8000, 100000, ...E.slice(8)] } },
  verdicts: {},
  ranks: { "30d": { "2,2": { ret: [3, 12345, true] }, "2,*": { ret: [40000, 90000, false] } } },
};

function mockApi(list: (url: string) => unknown = () => page([cand]), mdl: unknown = model) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/copy-settings")) return json(init?.method === "PUT" ? { settings: JSON.parse(String(init.body)) } : { settings: SETTINGS, defaults: SETTINGS, limits: LIMITS });
    if (url.startsWith(`/api/copy/${W}`)) return json(checks);
    if (url.startsWith("/api/m0112-model")) return json({ model: mdl, job: { at: 0, active: 100, active_loaded: 40, idle: 5, idle_loaded: 1, per_min: 20, errors: 0, snapshots: 300, labelled: 200, model_version: 3 }, job_running: true, threshold: 70 });
    if (url.startsWith(`/api/m0112/${W}`)) return json(detail);
    if (url.startsWith(`/api/candidates/${W}`)) return json(cand);
    if (url.startsWith(`/api/brackets/${W}`)) return json(brackets);
    if (url.startsWith("/api/candidates?")) return json(list(url));
    if (url.startsWith("/api/copy-weights")) return json(weights);
    return new Response("{}", { status: 404 });
  });
}

const renderAt = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}><CopyWallets /></MemoryRouter>
    </QueryClientProvider>,
  );

const listCall = (f: ReturnType<typeof mockApi>) => f.mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith("/api/candidates?")).pop()!;

describe("copy wallets page (the weighted copy score's lists)", () => {
  it("shows the lists with counts and what each means, the copy list first, sorted by copy score", async () => {
    const f = mockApi();
    renderAt("/");
    expect(await screen.findByRole("button", { name: /^Copy\s*895/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Observe\s*13,328/ })).toBeTruthy();
    expect(screen.getByText("375,010")).toBeTruthy(); // not on a list: loss + weak + few + low + empty
    expect(listCall(f)).toContain("show=copy");
    expect(listCall(f)).toContain("sort=score");
    expect(await screen.findByText("88")).toBeTruthy(); // copy score
    expect(screen.getByLabelText("Mixed").textContent).toBe("✓✓✕✓✓"); // profit by timeframe: 14 days lost
    expect(screen.getByText("120 bets · z 7.1")).toBeTruthy();
    expect(screen.getByText("71%")).toBeTruthy(); // M0112 second opinion
    expect(screen.getByText(/200,000 no profit, all time or 30 days/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Observe/ }));
    await waitFor(() => expect(listCall(f)).toContain("show=observe"));
  });

  it("says what an observed wallet still misses, and how many observed wallets miss each step", async () => {
    mockApi(() => page([observed], "observe"));
    renderAt("/?list=observe");
    expect(await screen.findByText("What it still misses")).toBeTruthy();
    expect(await screen.findByText("✕ 15%+ of buy money at 95¢+")).toBeTruthy();
    expect(screen.getByText("✕ Lost money in the last 30 days")).toBeTruthy();
    expect(screen.getByText("✕ Copy score under 50")).toBeTruthy();
    expect(screen.getByText("10,554 observed miss this")).toBeTruthy();
  });

  it("opens a wallet: its list, score, hard rules, timeframes, measures and its orders by bet size × price", async () => {
    mockApi();
    renderAt("/");
    fireEvent.click(await screen.findByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    await waitFor(() => expect(panel.textContent).toContain("Copy every buy."));
    expect(panel.textContent).toContain("Copy score");
    expect(panel.textContent).toContain("label recent");
    expect(within(panel).getByRole("table", { name: "By timeframe" }).textContent).toContain("All time");
    expect(panel.textContent).toContain("measure evidence");
    expect(panel.textContent).toContain("+13.1 of 16");
    // the main band in one sentence: 6,000 of 10,000 orders (60%), 5,400 of 6,000 won (90%), +$24k on $120k: return +20%
    await waitFor(() => expect(panel.textContent).toContain("6,000 of its 10,000 orders (60%) were $10–100 bets at 30–60¢"));
    expect(panel.textContent).toContain("Of the 6,000 settled, 5,400 won (90%)");
    expect(panel.textContent).toContain("return +20.0% (+$0.20 per $1)");
    expect(panel.textContent).toContain("By bet size");
    expect(panel.textContent).toContain("By price");
    expect(panel.textContent).toContain("Second opinion: M0112 model");
    // ranked: the best band by return, and each bet size and price ranked in the bar charts
    expect(panel.textContent).toContain("Ranked 1st in return3rd of 12,345 wallets Copy its $10–100 bets at 30–60¢: return +20.0%");
    expect(panel.textContent).toContain("top 45%"); // the $10–100 row among all wallets, below the exact top 1,000
    fireEvent.click(within(within(panel).getByRole("group", { name: "Rank by" })).getByRole("button", { name: "Realized PnL" }));
    expect(panel.textContent).toContain("Ranked 1st in realized pnl");
    expect(within(panel).getByRole("group", { name: "Period" }).textContent).toBe("3 days7 days14 days30 days60 days90 daysAll time");
    fireEvent.click(within(within(panel).getByRole("group", { name: "Colour by" })).getByRole("button", { name: "Return" }));
    expect(panel.textContent).toContain("Return by bet size and price");
  });

  it("says how current the Analysis figures are: history time, copy decision and grid", async () => {
    const now = Math.floor(Date.now() / 1000);
    const fresh = { ...cand, as_of: now - 120, calc_at: now - 600 };
    const spy = mockApi(() => page([fresh]));
    const base = spy.getMockImplementation()!;
    spy.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith(`/api/candidates/${W}`)) return json(fresh);
      if (url.startsWith(`/api/brackets/${W}`)) return json({ ...brackets, built_at: now - 600, as_of: now - 120 });
      return base(input, init);
    });
    renderAt("/");
    fireEvent.click(await screen.findByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    const line = await within(panel).findByLabelText("How current these figures are");
    await waitFor(() => expect(line.textContent).toContain("· grid 10 min ago"));
    expect(line.textContent).toContain("(2 min ago)");
    expect(line.textContent).toContain("· copy decision 10 min ago");
    expect(line.textContent).not.toContain("not brought up to date yet");
  });

  it("warns when a wallet's history is older than a day", async () => {
    const now = Math.floor(Date.now() / 1000);
    const old = { ...cand, as_of: now - 3 * 86400, calc_at: now - 3 * 86400 };
    const spy = mockApi(() => page([old]));
    const base = spy.getMockImplementation()!;
    spy.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith(`/api/candidates/${W}`)) return json(old);
      if (url.startsWith(`/api/brackets/${W}`)) return json(brackets);
      return base(input, init);
    });
    renderAt("/");
    fireEvent.click(await screen.findByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    const line = await within(panel).findByLabelText("How current these figures are");
    expect(line.textContent).toContain("3 d ago");
    expect(line.textContent).toContain("not brought up to date yet");
  });

  it("marks a wallet with 15% or more in combo markets, in the list and in its details", async () => {
    const combo = { ...cand, combo_share: 0.15 };
    const spy = mockApi(() => page([combo]));
    const base = spy.getMockImplementation()!;
    spy.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith(`/api/candidates/${W}`)) return json(combo);
      return base(input, init);
    });
    renderAt("/");
    expect(await screen.findByText("can't copy")).toBeTruthy();
    expect(screen.getByText("15%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    expect((await within(panel).findByRole("note")).textContent).toContain("Can't copy: 15% of its buy money");
  });

  it("the Wallet tab shows its stats, the positions it holds now and what it closed in the chosen period", async () => {
    const pos = (title: string, extra: object) => ({
      condition_id: title, title, slug: null, event_slug: "ev", icon: null, outcome: "Yes", avg_price: 0.4, current_price: 0.5, total_size: 100,
      current_size: 100, current_value: 50, realized_pnl: 0, unrealized_pnl: 10, total_pnl: 10, redeemable: false, end_date: null, first_entry_at: 0, last_event_at: 0, ...extra,
    });
    const f = mockApi();
    f.mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(`/api/wallet/${W}/summary`)) return json({ wallet: W, joined: 1700000000, trades: 6256, biggest_win: 12637, value: 76613, volume: 1924450, pnl: 190204, realized_pnl: 173543, unrealized_pnl: 16660, curve: [[1700000000, 0], [1700086400, 500]] });
      if (url.startsWith(`/api/wallet/${W}/positions`)) return json({ wallet: W, rows: [pos("Open market", {})], truncated: false, fetched_at: 0 });
      if (url.startsWith(`/api/wallet/${W}/closed`)) return json({ wallet: W, rows: [pos(url.includes("period=30d") ? "Closed a month ago" : "Closed this week", { realized_pnl: 60, current_value: 0 })], truncated: false, fetched_at: 0 });
      if (url.startsWith(`/api/candidates/${W}`)) return json(cand);
      if (url.startsWith(`/api/brackets/${W}`)) return json(brackets);
      if (url.startsWith("/api/candidates?")) return json(page([cand]));
      return new Response("{}", { status: 404 });
    });
    renderAt("/");
    fireEvent.click(await screen.findByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    fireEvent.click(within(panel).getByRole("tab", { name: "Wallet" }));
    await waitFor(() => expect(panel.textContent).toContain("Positions value"));
    expect(panel.textContent).toContain("+$190k");
    await waitFor(() => expect(panel.textContent).toContain("Open market"));
    expect(panel.textContent).toContain("40¢ → 50¢");
    fireEvent.click(within(panel).getByRole("tab", { name: "Closed" }));
    await waitFor(() => expect(panel.textContent).toContain("Closed this week"));
    expect(panel.textContent).toContain("1 positions closed in the last 7 days");
    fireEvent.click(within(panel).getByRole("button", { name: "30 days" }));
    await waitFor(() => expect(panel.textContent).toContain("Closed a month ago"));
  });

  it("folds out the weights per measure and how the score did against the old rule", async () => {
    mockApi();
    renderAt("/");
    fireEvent.click(await screen.findByText("How the score is weighted"));
    expect(await screen.findByText("Copy list: score 50+, both rules")).toBeTruthy();
    expect(screen.getByText("+$241")).toBeTruthy();
    expect(screen.getByText("The rule of 1 Dec (5 pass/fail checks)")).toBeTruthy();
    expect(screen.getByText("Profitable in all 5")).toBeTruthy();
    expect(screen.getByText("+18.8")).toBeTruthy();
  });

  it("finds a wallet by address", async () => {
    const f = mockApi();
    renderAt("/");
    fireEvent.change(await screen.findByLabelText("Find a wallet by address"), { target: { value: "0xABC" } });
    fireEvent.submit(screen.getByLabelText("Find a wallet by address").closest("form")!);
    await waitFor(() => expect(listCall(f)).toContain("q=0xabc"));
  });
});

describe("M0112 model tab", () => {
  it("explains the model in plain words, keeps the settings, and folds the technical detail", async () => {
    const f = mockApi();
    renderAt("/?view=model");
    expect(await screen.findByText("What the M0112 model is, in short")).toBeTruthy();
    expect(screen.getByText(/Technical detail/)).toBeTruthy();
    fireEvent.change(await screen.findByLabelText(/Copy ratio/), { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText(/Slippage/), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and re-check" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "PUT")).toBe(true));
    const put = f.mock.calls.find((c) => c[1]?.method === "PUT")!;
    expect(JSON.parse(String(put[1]!.body))).toEqual({ ratio: 20, min_order: 1, slippage: 0.02, bankroll: 1000 });
  });

  it("shows the return model's weights, its copy return on unseen weeks, and the bot C model", async () => {
    mockApi();
    renderAt("/?view=model");
    expect(await screen.findByText("Model v3")).toBeTruthy();
    expect(screen.getByText("Copy return on unseen weeks")).toBeTruthy();
    expect(screen.getByText("Top 25 by expected return")).toBeTruthy();
    expect(screen.getAllByText("+5.2%").length).toBeGreaterThan(0);
    expect(screen.getByText("7 of 8 weeks")).toBeTruthy();
    expect(screen.getByText("Bot C (Smooth) model")).toBeTruthy();
  });

  it("copes with an older model that has no return model", async () => {
    const { ret: _r, walk_forward_ret: _w, ...old } = model;
    mockApi(undefined, old);
    renderAt("/?view=model");
    expect(await screen.findByText(/has no copy model yet/)).toBeTruthy();
  });
});
