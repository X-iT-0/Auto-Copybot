import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import M0112 from "../pages/M0112";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const W = "0x" + "c".repeat(40);
const row = {
  wallet: W, scored_at: 0, model_version: 3, status: "target", safety: 82.4, n: 12, n_min: 12, n_max: 95, excluded: [],
  copy_pnl30: 240, copy_mdd30: 12, own_pnl30: 9000, slope30: 8.4, r2_30: 0.97, trades_day: 4.2, active_days: 27, max_streak: 3, positions30: 39, last_buy: null, top_pct: 0.4,
};
const metrics = { n: 400, base_rate: 0.4, auc: 0.71, log_loss: 0.6, brier: 0.2, at_threshold: { n: 50, safe_rate: 0.76 },
  calibration: [{ from: 0.7, to: 0.8, n: 50, predicted: 0.74, actual: 0.76 }] };
const model = {
  version: 3, trained_at: 0, method: "ridge", rows: 2000, dates: 10, base_rate: 0.4, settings: { min_order: 1, slippage: 0.03, bankroll: 1000 },
  features: [{ name: "r2_30", rho: 0.2, rho_early: 0.18, rho_late: 0.22, kept: true, w_corr: 0.2, w_ridge: 0.5 }],
  groups: { mid: { n: 900, base_rate: 0.3, rho: [0.25], w: [0.22] } },
  walk_forward: { folds: [], corr: metrics, ridge: metrics, global: metrics },
};
const detail = {
  wallet: W, scored_at: 0, model_version: 3, status: "target", safety: 82.4, sample: 39,
  exclusions: [{ id: "X2", label: "Closes before resolution", value: 0, shown: "0.0%", rule: "≤ 2%", passed: true }],
  ratio: { n: 12, n_min: 12, n_max: 95, exposure: 11500, p10: 95, copyable: true },
  summary: { win_rate30: 0.87, avg_entry: 0.43 }, features: {}, baseline: 48, style: "mid", contributions: [{ name: "r2_30", value: 0.97, average: 0.6, z: 1.2, weight: 0.5, effect: 0.6 }, { name: "mdd", value: 0.02, average: 0.08, z: -0.5, weight: -1.2, effect: 0.6 }],
};

function mockApi() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const body = url.startsWith("/api/m0112-model") ? { model, job: { at: 0, active: 100, active_loaded: 40, idle: 5, idle_loaded: 1, per_min: 20, errors: 0, snapshots: 300, labelled: 200, model_version: 3 }, job_running: true, threshold: 70 }
      : url.startsWith(`/api/m0112/${W}`) ? detail
      : { total: 1, counts: { target: 1, excluded: 7 }, threshold: 30, top: url.includes("top=") ? 5 : null, cutoff: url.includes("top=") ? 61.2 : null, scored: 250, rows: [row] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

const renderAt = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}><M0112 /></MemoryRouter>
    </QueryClientProvider>,
  );

describe("COPY-M0112 page", () => {
  it("lists wallets to copy and opens one's exclusions, ratio and safety drivers", async () => {
    const f = mockApi();
    renderAt("/m0112");
    expect(await screen.findByText("82")).toBeTruthy();
    expect(screen.getByText("1:12")).toBeTruthy();
    expect(f.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith("/api/m0112?"))).toContain("show=targets");
    fireEvent.click(screen.getByRole("button", { name: `Show details for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Details for ${W}` });
    await waitFor(() => expect(panel.textContent).toContain("Closes before resolution"));
    expect(panel.textContent).toContain("Steadiness of the climb");
    expect(panel.textContent).toContain("How the safety factor is built");
    expect(panel.textContent).toContain("Average wallet of this style48");
    expect(panel.textContent).toContain("mid-price trader");
    expect(panel.textContent).toContain("Copy drawdown ÷ bankroll");
    expect(panel.textContent).toContain("+1.20 safer");
  });

  it("has a threshold tab and a rank tab, the rank tab asking for the top share", async () => {
    const f = mockApi();
    renderAt("/m0112?view=rank&top=5");
    expect(await screen.findByText(/copy the top 5% \(safety ≥ 61\.2\)/)).toBeTruthy();
    expect(screen.getByText("top 0.4%")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "5% of scored wallets" }) as HTMLInputElement).checked).toBe(true);
    expect(f.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith("/api/m0112?"))).toContain("top=5");
    expect(screen.getByRole("tab", { name: "Threshold 30" }).getAttribute("aria-selected")).toBe("false");
    expect(screen.getByRole("tab", { name: "Rank (top 5%)" }).getAttribute("aria-selected")).toBe("true");
  });

  it("shows the model's weights and its test on unseen weeks", async () => {
    mockApi();
    renderAt("/m0112?view=model");
    expect(await screen.findByText("Model v3")).toBeTruthy();
    expect(screen.getByText("in use")).toBeTruthy();
    expect(screen.getAllByText("Steadiness of the climb (R²)").length).toBeGreaterThan(0);
    expect(screen.getByText("Calibration on unseen weeks")).toBeTruthy();
    expect(screen.getByText("45–70¢")).toBeTruthy();
    expect(screen.getAllByText("+0.220").length).toBeGreaterThan(0);
  });
});
