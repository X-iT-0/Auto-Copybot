// The Copy wallets page: the three lists, reasons, copy settings, the wallet panel (with the 33 checks) and the Model tab.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import CopyWallets from "./CopyWallets";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const W = "0x" + "c".repeat(40);
const row = {
  wallet: W, scored_at: 0, model_version: 3, status: "target", safety: 4.3, n: 12, n_min: 12, n_max: 95, excluded: [],
  copy_pnl30: 240, copy_mdd30: 12, own_pnl30: 9000, slope30: 8.4, r2_30: 0.97, trades_day: 4.2, active_days: 27, max_streak: 3, positions30: 39, last_buy: null, top_pct: 0.4,
  p_safe: 62.4, score_pct: 91, style: "mid", pnl_per_volume: 0.021, own_ret90: 0.12, win_rate90: 0.71,
};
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

/** The page's API: copy settings and the 33-check report are shared by every test; `page`, `wallet` and `mdl` vary. */
function mockApi(page: (url: string) => unknown = (url) => ({ total: 1, counts: { target: 1, watch: 2, thin: 3, excluded: 7, too_big: 1 }, threshold: 30,
  top: url.includes("top=") ? 5 : null, cutoff: url.includes("top=") ? 1.2 : null, scored: 250, rows: [row] }), wallet: unknown = detail, mdl: unknown = model) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/copy-settings")) return json(init?.method === "PUT" ? { settings: JSON.parse(String(init.body)) } : { settings: SETTINGS, defaults: SETTINGS, limits: LIMITS });
    if (url.startsWith(`/api/copy/${W}`)) return json(checks);
    if (url.startsWith("/api/m0112-model")) return json({ model: mdl, job: { at: 0, active: 100, active_loaded: 40, idle: 5, idle_loaded: 1, per_min: 20, errors: 0, snapshots: 300, labelled: 200, model_version: 3 }, job_running: true, threshold: 70 });
    if (url.startsWith(`/api/m0112/${W}`)) return json(wallet);
    return json(page(url));
  });
}

const renderAt = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}><CopyWallets /></MemoryRouter>
    </QueryClientProvider>,
  );

const pageCall = (f: ReturnType<typeof mockApi>) => f.mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith("/api/m0112?")).pop()!;

describe("copy wallets page (copy targets + COPY-M0112)", () => {
  it("sorts every wallet into three lists, with counts, and asks for the copy list first", async () => {
    const f = mockApi();
    renderAt("/");
    const cards = await screen.findAllByRole("button", { pressed: true });
    expect(cards[0].textContent).toContain("Copy list");
    await waitFor(() => expect(screen.getByRole("button", { name: /^Copy list 1/ })).toBeTruthy());
    expect(screen.getByRole("button", { name: /^Observation 5/ })).toBeTruthy(); // watch 2 + thin 3
    expect(screen.getByRole("button", { name: /^Excluded 8/ })).toBeTruthy(); // excluded 7 + too big 1
    expect(pageCall(f)).toContain("show=copy");
    fireEvent.click(screen.getByRole("button", { name: /^Observation/ }));
    await waitFor(() => expect(pageCall(f)).toContain("show=observation"));
  });

  it("says what an observed wallet is missing and why an excluded one can't be copied", async () => {
    const watch = { ...row, status: "watch", safety: 48, rank: 0.1 };
    const thin = { ...row, wallet: "0x" + "1".repeat(40), status: "thin", positions30: 4 };
    mockApi(() => ({ total: 2, counts: { watch: 1, thin: 1 }, threshold: 30, top: null, cutoff: null, scored: 2, rows: [watch, thin] }));
    renderAt("/?list=observation");
    expect(await screen.findByText("What it's missing")).toBeTruthy();
    expect(await screen.findByText("Chance of profit 48%: needs 60%")).toBeTruthy();
    expect(screen.getByText("Only 4 finished positions in 30 days: needs 10")).toBeTruthy();
    cleanup();
    const ex = { ...row, status: "excluded", excluded: ["D", "R"] };
    mockApi(() => ({ total: 1, counts: { excluded: 1 }, threshold: 30, top: null, cutoff: null, scored: 1, rows: [ex] }));
    renderAt("/?list=excluded");
    expect(await screen.findByText("Why excluded")).toBeTruthy();
    expect(await screen.findByText("Fails D buys at 95¢+ ($), R rebate earner")).toBeTruthy();
  });

  it("saves the copy settings from the sidebar, slippage typed in cents", async () => {
    const f = mockApi();
    renderAt("/");
    fireEvent.change(await screen.findByLabelText(/Copy ratio/), { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText(/Slippage/), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and re-check" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "PUT")).toBe(true));
    const put = f.mock.calls.find((c) => c[1]?.method === "PUT")!;
    expect(JSON.parse(String(put[1]!.body))).toEqual({ ratio: 20, min_order: 1, slippage: 0.02, bankroll: 1000 });
  });

  it("lists wallets by expected return and opens one's hard rules, ratio, percentile × weight lines and the 33 copy checks", async () => {
    mockApi();
    renderAt("/");
    expect(await screen.findByText("+4.3%")).toBeTruthy();
    expect(screen.getByText("1:12")).toBeTruthy();
    expect(screen.getByText("Chance of profit")).toBeTruthy();
    expect(screen.getByText("62")).toBeTruthy(); // smooth score
    expect(screen.queryByText(/Safety/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    await waitFor(() => expect(panel.textContent).toContain("Hedged markets"));
    expect(panel.textContent).toContain("no limit for the mid style");
    expect(panel.textContent).toContain("Information");
    expect(panel.textContent).toContain("Losing streaks");
    expect(panel.textContent).toContain("How the expected return is built");
    expect(panel.textContent).toContain("PnL per $ traded, 90d");
    expect(panel.textContent).toContain("better than 91% of wallets × weight 0.06 = +2.5 points");
    expect(panel.textContent).toContain("higher than 70% of wallets (higher is worse) × weight −0.053 = −1.1 points");
    expect(panel.textContent).toContain("Average wallet of this style (0 points)+0.6%");
    expect(panel.textContent).toContain("This wallet's expected return+4.3%");
    expect(panel.textContent).toContain("mid-price trader");
    expect(panel.textContent).not.toMatch(/ sd |z-score/);
    expect(panel.textContent).toContain("Copy replay · 33 checks");
    await waitFor(() => expect(panel.textContent).toContain("Size range"));
    expect(panel.textContent).toContain("1 failed");
  });

  it("copy rule: chance of profit 60%+ by default, or the top share of scored wallets", async () => {
    const f = mockApi();
    renderAt("/?top=5");
    expect(await screen.findByText(/= chance of profit 1% or more today/)).toBeTruthy();
    expect(screen.getByText("top 0.4%")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "Top 5% of scored wallets" }) as HTMLInputElement).checked).toBe(true);
    expect(pageCall(f)).toContain("top=5");
    fireEvent.click(screen.getByRole("radio", { name: "Chance of profit 60%+" }));
    await waitFor(() => expect(pageCall(f)).not.toContain("top="));
  });

  it("shows the return model's weights, its copy return on unseen weeks, and the bot C model", async () => {
    mockApi();
    renderAt("/?view=model");
    expect(await screen.findByText("Model v3")).toBeTruthy();
    expect(screen.getByText("Copy return on unseen weeks")).toBeTruthy();
    expect(screen.getByText("Top 25 by expected return")).toBeTruthy();
    expect(screen.getAllByText("+5.2%").length).toBeGreaterThan(0);
    expect(screen.getByText("7 of 8 weeks")).toBeTruthy();
    expect(screen.getAllByText("PnL per $ traded, 90d").length).toBeGreaterThan(0);
    expect(screen.getAllByText("+0.065").length).toBeGreaterThan(0);
    expect(screen.getByText("Bot C (Smooth) model")).toBeTruthy();
    expect(screen.getByText("in use")).toBeTruthy();
    expect(screen.getAllByText("Steadiness of the climb (R²)").length).toBeGreaterThan(0);
    expect(screen.getAllByText("+0.220").length).toBeGreaterThan(0);
  });

  it("shows the copy model: chance of profit, typical result, track record and the reasons", async () => {
    const gRow = { ...row, safety: 87.2, exp_ret: 0.31, usd14: 105.4, rank: 0.27, pnl_7: 820, pnl_30: 2664, win_30: 0.76, active_30: 28, pos_weeks_4: 4 };
    const gDetail = {
      ...detail, safety: 87.2, p_profit: 0.872, exp_ret: 0.31, usd14: 105.4, rank: 0.27,
      features: { ...detail.features, pnl_7: 820, pnl_14: 1500, pnl_30: 2664, pnl_60: 4100, ret_7: 0.2, ret_14: 0.3, ret_30: 0.5, ret_60: 0.4, win_7: 0.8, win_14: 0.78, win_30: 0.76, win_60: 0.7,
        active_7: 7, active_14: 14, active_30: 28, active_60: 50, trades_7: 90, trades_14: 180, trades_30: 369, trades_60: 700, pos_weeks_4: 4, pos_weeks_8: 6, pos_week_streak: 5,
        learned: 1, pnl_before_streak: -900, max_gap_30: 1, account_age: 200, lag_to_first_trade: 80 },
      contributions: [
        { name: "pos_day_share_30", value: 0.82, pct: 93, typical: 0.55, effect: 6.4 },
        { name: "rebates", value: 0.03, pct: 88, typical: 0, effect: -2.1 },
      ],
    };
    const gModel = { ...model, gbm: { names: ["pos_day_share_30"], rows: 70000, base_win: 0.64, base_ret: 0.024 },
      walk_forward_gbm: { folds: [{ t: 0, test: 9000, auc: 0.73 }], auc: 0.732, summary: {
        top25: { n: 125, ret: 0.46, win: 0.87, median_usd: 105.5, weeks: 5, weeks_up: 5 }, all: { n: 39000, ret: 0.025, win: 0.65, median_usd: 1.8, weeks: 5, weeks_up: 5 } } } };
    mockApi(() => ({ total: 1, counts: { target: 1 }, threshold: 30, top: null, cutoff: null, scored: 250, rows: [gRow] }), gDetail, gModel);
    renderAt("/");
    expect(await screen.findByText("87%")).toBeTruthy();
    expect(screen.getByText("+31.0%")).toBeTruthy(); // typical return
    expect(screen.getByText("4/4")).toBeTruthy(); // profitable weeks
    fireEvent.click(screen.getByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    await waitFor(() => expect(panel.textContent).toContain("chance that copying it for the next 14 days ends in profit"));
    expect(panel.textContent).toContain("Its track record");
    expect(panel.textContent).toContain("4 of the last 4");
    expect(panel.textContent).toContain("it lost first, then turned profitable");
    expect(panel.textContent).toContain("first trade 80 days after it was created");
    expect(panel.textContent).toContain("Why this chance");
    expect(panel.textContent).toContain("Share of days in profit, 30d");
    expect(panel.textContent).toContain("higher than 93% of wallets");
    expect(panel.textContent).toContain("+6.4 pts");
    expect(panel.textContent).toContain("−2.1 pts");
    expect(panel.textContent).not.toContain("How the expected return is built");
    cleanup();
    renderAt("/?view=model");
    expect(await screen.findByText("The copy model on unseen weeks")).toBeTruthy();
    expect(screen.getByText("Top 25 each week")).toBeTruthy();
    expect(screen.getAllByText("5 of 5").length).toBe(2);
    expect(screen.getByText(/AUC of 0\.732/)).toBeTruthy();
  });

  it("copes with an older model that has no return model", async () => {
    const { ret: _r, walk_forward_ret: _w, ...old } = model;
    mockApi(undefined, detail, old);
    renderAt("/?view=model");
    expect(await screen.findByText(/has no copy model yet/)).toBeTruthy();
    expect(screen.getByText("Bot C (Smooth) model")).toBeTruthy();
  });
});
