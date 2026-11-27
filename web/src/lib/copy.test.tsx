import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import CopyTargets from "../pages/CopyTargets";
import type { CopyRow } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const W = "0x" + "b".repeat(40);
const SETTINGS = { ratio: 30, min_order: 1, slippage: 0.03, bankroll: 1000 };
const row: CopyRow = {
  wallet: W, checked_at: 0, failed: 2, na: 1, checks_total: 32, score: 3.2, copy_pnl: 84.5, copy_mdd: 26.4, win_rate: 0.68, win_rate_10: 0.7,
  edge: 0.15, avg_entry: 0.5, max_entry: 0.78, streak: 3, active_days: 24, positions: 41, pnl: 12000, last_trade_ts: null,
  failed_checks: ["Size range (90th ÷ 10th percentile)", "Win rate 30d, sample-adjusted"],
};
const report = {
  wallet: W, checked_at: 0, settings: SETTINGS, truncated: false, stale_settings: false,
  summary: { failed: 2, na: 1, total: 32, positions: 41, open_positions: 3, copy_cost: 900 },
  checks: [
    { id: "edge", group: "Results", label: "Copy edge", value: 0.15, shown: "+15.0 pts", rule: "≥ +5 pts", passed: true },
    { id: "spread", group: "Sizing", label: "Size range", value: 14, shown: "14.0×", rule: "≤ 10×", passed: false },
    { id: "chasing", group: "Composure", label: "Next bet after a loss", value: null, shown: "—", rule: "needs 5 of each", passed: null },
  ],
};

function mockApi() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    let body: unknown;
    if (url.startsWith("/api/copy-settings")) body = init?.method === "PUT" ? { settings: JSON.parse(String(init.body)) } : { settings: SETTINGS, defaults: SETTINGS, limits: { ratio: [1, 10000], min_order: [0.01, 1000], slippage: [0, 0.2], bankroll: [1, 1e9] } };
    else if (url.startsWith(`/api/copy/${W}`)) body = report;
    else body = { total: 1, checked: 10, passing: 0, candidates: 50, settings: SETTINGS, rows: [row] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

function renderPage(url = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <CopyTargets />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("copy targets page", () => {
  it("lists wallets with checks failed, links to future.news, and sends the view from the URL", async () => {
    const f = mockApi();
    renderPage("/?show=2&sort=copy_pnl");
    const link = await screen.findByRole("link", { name: /0xbbbb…bbbb/ });
    expect(link.getAttribute("href")).toBe(`https://future.news/address/${W}`);
    expect(screen.getByText("2 failed").getAttribute("title")).toContain("Size range");
    expect(screen.getByText(/^\+\$8[45]$/)).toBeTruthy();
    const call = f.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith("/api/copy?"))!;
    expect(call).toContain("max_failed=2");
    expect(call).toContain("sort=copy_pnl");
    expect((screen.getByRole("radio", { name: "Fail at most 2 checks" }) as HTMLInputElement).checked).toBe(true);
  });

  it("opens a wallet's checklist in the side panel, and Esc closes it", async () => {
    mockApi();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: `Show checks for ${W}` }));
    const panel = await screen.findByRole("complementary", { name: `Checks for ${W}` });
    expect(await screen.findByText("Size range")).toBeTruthy();
    expect(panel.contains(screen.getByText("Size range"))).toBe(true);
    expect(screen.getByLabelText("fail")).toBeTruthy();
    expect(screen.getByLabelText("not enough data")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Next wallet" }) as HTMLButtonElement).disabled).toBe(true); // only one row
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("complementary", { name: `Checks for ${W}` })).toBeNull());
  });

  it("opens the panel for a wallet given in the URL", async () => {
    mockApi();
    renderPage(`/?w=${W}`);
    expect(await screen.findByRole("complementary", { name: `Checks for ${W}` })).toBeTruthy();
  });

  it("saves settings with slippage typed in cents", async () => {
    const f = mockApi();
    renderPage();
    const ratio = await screen.findByLabelText(/Copy ratio/);
    fireEvent.change(ratio, { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText(/Slippage/), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and re-check" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "PUT")).toBe(true));
    const put = f.mock.calls.find((c) => c[1]?.method === "PUT")!;
    expect(JSON.parse(String(put[1]!.body))).toEqual({ ratio: 20, min_order: 1, slippage: 0.02, bankroll: 1000 });
  });
});
