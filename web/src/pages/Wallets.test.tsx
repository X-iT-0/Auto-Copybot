// The All wallets page: links, filters from the URL, categories.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { WalletRow } from "../lib/types";
import Wallets from "./Wallets";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const row = (wallet: string, extra: Partial<WalletRow> = {}): WalletRow => ({
  wallet, age_days: 20, created_ts: 0, last_trade_ts: null, cash: 50, open_value: 0, volume_usdc: 1000, trade_count: 4, market_count: 12,
  closed_count: 10, open_count: 2, avg_bet: 25, pnl: 300, win_rate: 0.7, max_drawdown: 40, categories: { sports: 8 }, truncated: false, metrics_at: 0, ...extra,
});

function renderPage(url = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Wallets />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("wallets page", () => {
  const W = "0x" + "a".repeat(40);
  const fetchMock = () =>
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      const body = url.startsWith("/api/status")
        ? { now: 0, tracker: {}, tracker_running: true, feed_lag_s: 3, wallets_known: 9, wallets_with_metrics: 5, categories: {} }
        : { total: 1, rows: [row(W, { pnl: -1500 })] };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    });

  it("links each address to future.news in a new tab and sends filters from the URL", async () => {
    const f = fetchMock();
    renderPage("/?category=sports&cash_min=100");
    const link = await screen.findByRole("link", { name: /0xaaaa…aaaa/ });
    expect(link.getAttribute("href")).toBe(`https://future.news/address/${W}`);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(screen.getByText("−$1.5k")).toBeTruthy();
    const walletCall = f.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith("/api/wallets"))!;
    expect(walletCall).toContain("category=sports");
    expect(walletCall).toContain("cash_min=100");
    expect((screen.getByRole("checkbox", { name: "Sports" }) as HTMLInputElement).checked).toBe(true);
  });

  it("ticking a category refetches with it", async () => {
    const f = fetchMock();
    renderPage();
    await screen.findByRole("link", { name: /0xaaaa/ });
    fireEvent.click(screen.getByRole("checkbox", { name: "Mentions" }));
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]).includes("category=mention-markets"))).toBe(true));
  });
});
