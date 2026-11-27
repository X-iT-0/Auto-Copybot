import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Live from "../pages/Live";

const W = "0x" + "d".repeat(40);
const TOK = "123456";

class FakeSocket {
  static last: FakeSocket | null = null;
  readyState = 1;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() {
    FakeSocket.last = this;
    setTimeout(() => this.onopen?.(), 0);
  }
  send(m: string) {
    this.sent.push(m);
  }
  close() {
    this.readyState = 3;
  }
  push(m: unknown) {
    this.onmessage?.({ data: JSON.stringify(m) });
  }
}

const snapshot = {
  now: 0, settings: { ratio: 30, min_order: 1, slippage: 0.03, bankroll: 1000 }, top: 10, cutoff: 28.3, seq: 0,
  targets: [{
    wallet: W, status: "target", safety: 40.3, n: 11, why: ["threshold", "top 10%"], style: "mid", copy_pnl30: 44, last_fill: null,
    positions: [{ token: TOK, title: "Will it rain?", outcome: "Yes", size: 120, avg_price: 0.48, cur_price: 0.55, value: 66, pnl: 8.4, cost: 57.6, end_date: null, slug: null }],
  }],
  fills: [], delays: { chain_median_s: null, chain_n: 0, api_median_s: null, api_n: 0 },
  ws: { connected: true, tokens: 1, messages: 5, since: 0, error: null }, chain: { block: 97986206, polled_at: 0, error: null }, api: { polled_at: 0, error: null, round_s: 0.3 }, pins: [],
};

beforeEach(() => {
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify(snapshot), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("live page", () => {
  it("shows targets and positions, streams a fill with its copy estimate, and the focused order book", async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={["/live"]}><Live /></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Will it rain?")).toBeTruthy();
    expect(screen.getByText("threshold")).toBeTruthy();
    await waitFor(() => expect(FakeSocket.last?.sent.some((m) => m.includes(TOK))).toBe(true)); // asks for the first position's book
    act(() => {
      FakeSocket.last!.push({
        type: "fills", delays: { chain_median_s: 2.4, chain_n: 1, api_median_s: 11.2, api_n: 1 },
        fills: [{ id: "f1", tx: "0xab", wallet: W, token: TOK, side: "BUY", usdc: 330, shares: 600, fee: 0, price: 0.55, block_ts: 1795684335, chain_at: 1795684337.4,
          api_at: 1795684346.2, role: "taker", title: "Will it rain?", outcome: "Yes", n: 11,
          copy: { want_usd: 30, n: 11, cap: 0.58, filled_usd: 30, unfilled_usd: 0, shares: 53.6, avg_price: 0.56, vs_theirs: 0.01, best_ask: 0.56 } }],
      });
      FakeSocket.last!.push({ type: "token", token: TOK, title: "Will it rain?", outcome: "Yes", ver: 1,
        book: { bids: [[0.55, 100]], asks: [[0.56, 80], [0.58, 500]], ts: 1795684340, best_bid: 0.55, best_ask: 0.56 },
        tape: [{ ts: 1795684335, price: 0.55, size: 600, side: "BUY", tx: "0xab", target: true }] });
    });
    expect(await screen.findByText(/median 2\.4 s after the block/)).toBeTruthy();
    expect(screen.getByText(/\$30 @ 56\.0¢/)).toBeTruthy();
    expect(screen.getByText("+1.0¢ vs theirs")).toBeTruthy();
    expect(screen.getByText("2.4 s / 11.2 s")).toBeTruthy();
    expect(screen.getByText(/spread 1\.0¢/)).toBeTruthy();
    expect(screen.getByText(/copy cap 58\.0¢/)).toBeTruthy();
    expect(screen.getByText("target")).toBeTruthy(); // the tape marks the target's own trade
    fireEvent.change(screen.getByLabelText("Watch another wallet"), { target: { value: "0x123" } });
    expect((screen.getByRole("button", { name: "Pin" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
