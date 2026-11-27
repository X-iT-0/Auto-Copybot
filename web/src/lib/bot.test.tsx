import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import Bot from "../pages/Bot";

const W = "0x" + "e".repeat(40);
const snap = {
  mode: "paper", settings: { select: "threshold", daily_stop: 0.05, streak_pause: 4, early_sell_price: 0.97 }, killed: false,
  account: { bankroll: 1000, cash: 898, started_at: 0, day: "2026-11-26", day_start_equity: 1000, day_stopped: false },
  equity: 1004, exposure: 100, realized: 0, unrealized: 4, pnl: 4,
  wallets: [{ wallet: W, selected: true, paused: null, ratio: 2, budget: 1000, safety: 40, exposure: 100, realized: 0, unrealized: 4, open: 1, streak: 0 }],
  open: [{ wallet: W, token: "t1", title: "Will it rain?", outcome: "Yes", shares: 198, cost: 100, fees: 2, proceeds: 0, opened_at: 0, closed_at: null, status: "open", pnl: null, payout: null, mark_now: 0.53, value: 105, unrealized: 3 }],
  closed: [],
  decisions: [
    { id: "f1", ts: 1795684335, wallet: W, action: "buy", ratio: 2, want: 100, trimmed_from: null, cap: 0.53, shares: 198, usd: 100, fee: 2, avg_price: 0.505, vs_theirs: 0.005, unfilled: 0,
      their: { side: "BUY", price: 0.5, usdc: 200, shares: 400, block_ts: 1795684335 }, title: "Will it rain?", outcome: "Yes", decided_at: 1795684337.5 },
    { id: "f2", ts: 1795684300, wallet: W, action: "skip", reason: "bought at 95¢ or more: never copied",
      their: { side: "BUY", price: 0.96, usdc: 50, shares: 52, block_ts: 1795684300 }, title: "Sure thing", outcome: "Yes", decided_at: 1795684302 },
  ],
  counts: { buy: 1, "skip: bought at 95¢ or more": 1 }, slippage: { n: 1, avg_vs_theirs: 0.005, fill_rate: 1 },
  events: [{ ts: 0, kind: "reset", wallet: null, text: "paper account started with $1,000" }],
  equity_curve: [{ ts: 0, equity: 1000, cash: 1000, exposure: 0 }, { ts: 300, equity: 1004, cash: 898, exposure: 100 }],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("paper bot page", () => {
  it("shows the account, every decision with its reason, and the kill switch posts", async () => {
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify(snap), { status: 200, headers: { "Content-Type": "application/json" } }));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><Bot /></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/paper · no real orders/)).toBeTruthy();
    expect(screen.getByText("Bought $100 @ 50.5¢ (+0.5¢ vs theirs) at 1:2")).toBeTruthy();
    expect(screen.getByText("Skipped: bought at 95¢ or more: never copied")).toBeTruthy();
    expect(screen.getByText("2.5 s")).toBeTruthy();
    expect(screen.getByText("Copying")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Kill switch" }));
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]) === "/api/bot/kill" && JSON.parse(String(c[1]?.body)).on === true)).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Reset account" }));
    expect(screen.getByRole("button", { name: "Click again to wipe the paper account" })).toBeTruthy(); // two clicks to wipe
  });
});
