// The Paper bot page: bot cards, kill switch and reset, recommendations with Show more, the copy list, the sidebar.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import Bot from "./Bot";

const W = "0x" + "e".repeat(40);
const W2 = "0x" + "f".repeat(40);
const W3 = "0x" + "d".repeat(40);
const decision = { id: "f1", ts: 1795684335, wallet: W, action: "buy", ratio: 2, want: 100, trimmed_from: 200, trimmed_by: "max 5% of equity per buy", cap: 0.53, shares: 198, usd: 100, fee: 2,
  avg_price: 0.505, vs_theirs: 0.005, unfilled: 0, their: { side: "BUY", price: 0.5, usdc: 200, shares: 400, block_ts: 1795684335 }, title: "Will it rain?", outcome: "Yes", decided_at: 1795684337.5 };
const skip = { id: "f2", ts: 1795684300, wallet: W, action: "skip", reason: "bought at 95¢ or more: never copied",
  their: { side: "BUY", price: 0.96, usdc: 50, shares: 52, block_ts: 1795684300 }, title: "Sure thing", outcome: "Yes", decided_at: 1795684302 };
const pos = { wallet: W, token: "t1", title: "Will it rain?", outcome: "Yes", shares: 198, cost: 100, fees: 2, proceeds: 0, opened_at: 0, closed_at: null, status: "open", pnl: null, payout: null, mark_now: 0.53, value: 105, unrealized: 3 };
const sugg = (wallet: string, listed: boolean) => ({ wallet, status: "target", exp_ret: 0.062, p_safe: 33, style: "mid", win_rate90: 0.58, mdd: 0.04, trades_day: 3.2, pnl_per_volume: 0.071, copy_pnl30: 12, n: 2, listed, cash: 10935.78 });
const snap = (name: string) => ({
  name, label: name === "a" ? "Max return" : "Return, guarded", description: "desc", mode: "paper",
  settings: { daily_stop: 0.05, streak_pause: 0, suggest: 10, max_trade: 0.05, max_market: 0.1, reserve: 0.2, per_wallet: 1000, max_ratio: 100 }, killed: false,
  account: { bankroll: 1000, cash: 898, started_at: 0, day: "2026-11-27", day_start_equity: 1000, day_stopped: false },
  equity: 1004, exposure: 100, realized: 0, unrealized: 3, pnl: 4, list: [W],
  suggestions: [sugg(W, true), sugg(W2, false), sugg(W3, false)],
  wallets: [{ wallet: W, listed: true, paused: null, ratio: 2, budget: 1000, exp_ret: 0.062, p_safe: 33, style: "mid", excluded: [], cash: 10935.78,
    exposure: 100, realized: 0, unrealized: 3, pnl: 3, open_n: 1, closed_n: 0, won: 0, streak: 0, buys: 1, sells: 0, skips: 1, spent: 100, avg_slip: 0.005,
    open: [pos], closed: [], decisions: [decision, skip] }],
  decisions: [decision, skip], counts: { buy: 1, "skip: bought at 95¢ or more": 1 }, slippage: { n: 1, avg_vs_theirs: 0.005, fill_rate: 1 },
  events: [{ ts: 0, kind: "reset", wallet: null, text: "paper account started with $1,000" }],
  equity_curve: [{ ts: 0, equity: 1000, cash: 1000, exposure: 0 }, { ts: 300, equity: 1004, cash: 898, exposure: 100 }],
});
const rec = (i: number) => ({ ...sugg("0x" + i.toString(16).padStart(40, "0"), false), priority: i + 1, p_profit: 0.7 - i * 0.01 });
const recommended = { total: 13, rows: [{ ...sugg(W, true), priority: 1, p_profit: 0.82 }, { ...sugg(W2, false), priority: 2, p_profit: 0.8 }, ...Array.from({ length: 11 }, (_, i) => rec(i + 2))] };
const user = { id: 1, email: "me@example.com", name: "Ada Lovelace", created_at: 0, settings: { lock_minutes: 30, polymarket_address: null } };
const bots = { killed: false, my_account: { address: W3, cash: 12.5, open_value: 40, open_n: 2, pnl: -230, at: 0 }, bots: [
  { name: "a", label: "Max return", description: "", equity: 1004, pnl: 4, listed: 1 },
  { name: "b", label: "Return, guarded", description: "", equity: 990, pnl: -10, listed: 3 },
  { name: "c", label: "Smooth", description: "", equity: 1000, pnl: 0, listed: 2 },
] };

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const json = (x: unknown) => new Response(JSON.stringify(x), { status: 200, headers: { "Content-Type": "application/json" } });

function mount() {
  const f = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const u = String(url);
    if (u === "/api/bots") return json(bots);
    if (u === "/api/auth/state") return json({ has_account: true, state: "active", user, lock_s: 1800, idle_s: 0 });
    if (u.endsWith("/recommended")) return json(recommended);
    if (u.startsWith("/api/bot/b")) return json(snap("b"));
    if (u === "/api/bot/a") return json(snap("a"));
    return json({ ok: true });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><Bot /></MemoryRouter>
    </QueryClientProvider>,
  );
  return f;
}
const listed = (f: ReturnType<typeof mount>, test: (b: { wallets: string[]; on: boolean }) => boolean) =>
  f.mock.calls.some((c) => String(c[0]) === "/api/bot/a/list" && test(JSON.parse(String(c[1]?.body))));

describe("paper bots page", () => {
  it("switches between three bot cards, with the kill switch and a two-click reset", async () => {
    const f = mount();
    expect(await screen.findByText(/Paper trading · no real orders/)).toBeTruthy();
    const tabs = await screen.findAllByRole("tab", { name: /Max return|Return, guarded|Smooth/ });
    expect(tabs.map((t) => t.textContent)).toEqual([
      "AMax return1 wallets on the list$1,004+$4", "BReturn, guarded3 wallets on the list$990−$10", "CSmooth2 wallets on the list$1,000$0"]);
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Kill switch (all bots)" }));
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]) === "/api/bot/kill" && JSON.parse(String(c[1]?.body)).on === true)).toBe(true));
    fireEvent.click(await screen.findByRole("button", { name: "Reset account" }));
    expect(screen.getByRole("button", { name: "Click again to wipe this paper account" })).toBeTruthy();
    fireEvent.click(tabs[1]);
    expect(await screen.findByText(/Return, guarded\./)).toBeTruthy();
    expect(f.mock.calls.some((c) => String(c[0]) === "/api/bot/b")).toBe(true);
  });

  it("shows 10 recommended wallets by priority, the rest behind Show more, each addable", async () => {
    const f = mount();
    const card = (await screen.findByText("Recommended wallets")).closest("section")!;
    await waitFor(() => expect(within(card).getAllByRole("row").length).toBe(1 + 10)); // header + the top 10
    expect(within(card).getByText("On list")).toBeTruthy();
    expect(within(card).getByText("13 wallets fit this bot, in priority order. The bot watches the first 10; add any to copy it.")).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: /Show more · 3 more by priority/ }));
    expect(within(card).getAllByRole("row").length).toBe(1 + 13);
    expect(within(card).getByText("13")).toBeTruthy(); // the last priority
    fireEvent.click(within(card).getByRole("button", { name: `Add ${W2} to the copy list` }));
    await waitFor(() => expect(listed(f, (b) => b.wallets[0] === W2 && b.on)).toBe(true));
    fireEvent.click(within(card).getByRole("button", { name: "Add top 10 (9)" }));
    await waitFor(() => expect(listed(f, (b) => b.wallets.length === 9)).toBe(true));
  });

  it("lists each copied wallet as a row that opens its positions and decisions", async () => {
    const f = mount();
    const table = (await screen.findByRole("heading", { name: "Copy list" })).closest("section")!;
    await waitFor(() => expect(within(table).getByText("Copying")).toBeTruthy());
    fireEvent.click(within(table).getByRole("button", { name: `Show positions of ${W}` }));
    expect(within(table).getByText("Bought $100 @ 50.5¢ (+0.5¢ vs theirs) at 1:2")).toBeTruthy();
    expect(within(table).getByText(/cut from \$200 by max 5% of equity per buy/)).toBeTruthy();
    expect(within(table).getByText("Skipped: bought at 95¢ or more: never copied")).toBeTruthy();
    expect(within(table).getByText("2.5 s")).toBeTruthy();
    fireEvent.click(within(table).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(listed(f, (b) => b.on === false)).toBe(true));
  });

  it("has the account card and every open position in the sidebar", async () => {
    mount();
    const side = await screen.findByRole("complementary", { name: "Account and open positions" });
    await waitFor(() => expect(within(side).getByText("Ada Lovelace")).toBeTruthy());
    expect(within(side).getByText("AL")).toBeTruthy();
    expect(within(side).getByText("−$230")).toBeTruthy(); // the linked account's realized P&L
    const open = within(side).getByText("Open positions", { selector: "h2 *, h2" }).closest("section")!;
    expect(within(open).getByText("Will it rain?")).toBeTruthy();
    expect(within(open).getByText("Yes")).toBeTruthy();
    expect(within(open).getByLabelText("Entry 51.5¢, now 53.0¢")).toBeTruthy();
    expect(within(open).getAllByText("+$3").length).toBeGreaterThan(0);
  });
});
