import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CopyButton } from "../components/ui";
import Wallets, { topCategories } from "../pages/Wallets";
import { activeFilterCount, apiQuery, parseAmount } from "./filters";
import { ago, compactUsd, days, pct, shortAddr, usd } from "./format";
import type { WalletRow } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("format", () => {
  it("signs profit and loss so colour is never the only cue", () => {
    expect(usd(121627.36, { signed: true })).toBe("+$121,627");
    expect(usd(-147.63)).toBe("−$148");
    expect(compactUsd(1_234_567, { signed: true })).toBe("+$1.2M");
    expect(compactUsd(-1500)).toBe("−$1.5k");
    expect(compactUsd(35_400)).toBe("$35k");
    expect(compactUsd(0.42)).toBe("$0.42");
    expect(compactUsd(820)).toBe("$820");
    expect(compactUsd(0.001, { signed: true })).toBe("$0");
    expect(compactUsd(null)).toBe("—");
  });
  it("percent, address, age", () => {
    expect(pct(0.6667)).toBe("66.7%");
    expect(shortAddr("0xdf8616e18da2ad636713f4bf4367794e810606bb")).toBe("0xdf86…06bb");
    expect(ago(1000, 1000 + 3 * 86400)).toBe("3 d ago");
    expect(days(3.25)).toBe("3.3 d");
    expect(days(185.85)).toBe("186 d");
  });
});

describe("filters", () => {
  it("parses amounts with k / m and commas, rejects junk", () => {
    expect(parseAmount("2.5k")).toBe(2500);
    expect(parseAmount("1M")).toBe(1_000_000);
    expect(parseAmount("1,500")).toBe(1500);
    expect(parseAmount("-300")).toBe(-300);
    expect(parseAmount("−300")).toBe(-300);
    expect(parseAmount(" ")).toBeNull();
    expect(parseAmount("abc")).toBeNaN();
  });
  it("turns the page URL into the API query", () => {
    const p = new URLSearchParams("category=sports,bogus,crypto&age_min=3&win_rate_min=60&pnl_max=x&sort=cash&desc=0&page=3");
    const q = new URLSearchParams(apiQuery(p));
    expect(q.get("category")).toBe("sports,crypto");
    expect(q.get("age_min")).toBe("3");
    expect(q.get("win_rate_min")).toBe("60");
    expect(q.has("pnl_max")).toBe(false);
    expect(q.get("sort")).toBe("cash");
    expect(q.get("desc")).toBe("false");
    expect(q.get("offset")).toBe("100");
    expect(activeFilterCount(p)).toBe(4); // category, age, win rate, pnl (typed even if invalid)
  });
  it("orders a wallet's categories by market count", () => {
    expect(topCategories({ politics: 3, sports: 8, crypto: 3, tech: 1 })).toEqual({ shown: ["sports", "crypto"], rest: ["politics", "tech"] });
  });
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

describe("copy button", () => {
  it("copies the full address and says so", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    render(<CopyButton text="0xabc" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy wallet address" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith("0xabc"));
    expect(await screen.findByText("Copied")).toBeTruthy();
  });
});
