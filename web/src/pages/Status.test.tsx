// The Status page: live service tiles, the four daily checks with their wallets, and the waiting blockchain check.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import StatusPage from "./Status";

const W = "0x" + "a".repeat(40);
const now = Math.floor(Date.now() / 1000);
const run = (ok: boolean, summary: string, result: Record<string, unknown> = {}) => ({ at: now - 3600, seconds: 600, ok, summary, result, history: [{ at: now - 3600, ok, summary }, { at: now - 90000, ok: true, summary: "x" }] });
const health = {
  now,
  checks: {
    rows: run(true, "200 wallets downloaded again, 41,200 rows: 0 missing, 0 extra"),
    counters: run(false, "1,990 wallets: 1,950 within 1%", { fewer: [{ wallet: W, our_trades: 90, pm_trades: 100 }] }),
    staleness: run(true, "2,127 list wallets"),
  },
  sync: { at: now - 30, queued: 2500, pulled_1h: 45000, with_errors: 0, sweep: { pass: 1, total: 3295370, pos: 314000, done_at: null, eta_h: 70 } },
  refresh: { last_round: now - 120, last: { built: 5260, holders: 4015, resolved: 20447 } },
  positions: { followups_waiting: 28302, built: { at: now - 7200, open_positions: 1626846 } },
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows the services now and each check's result, with the wallets behind a check that needs a look", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(health), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><StatusPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText("45,000 pulls/h")).toBeTruthy();
  expect(screen.getByText("9%")).toBeTruthy(); // catch-up 314,000 of 3,295,370
  expect(screen.getByText("28,302")).toBeTruthy();
  expect(screen.getByText(/0 missing, 0 extra/)).toBeTruthy();
  expect(screen.getAllByText("✓ Healthy")).toHaveLength(2);
  expect(screen.getByText("! Needs a look")).toBeTruthy();
  expect(screen.getByText("Not run yet")).toBeTruthy(); // stream has no run
  expect(screen.getByText(/last 2 runs: 1 healthy, 1 needed a look/)).toBeTruthy();
  fireEvent.click(screen.getByText(/Fewer trades than Polymarket counts/));
  expect(screen.getByText("90 of 100 trades")).toBeTruthy();
  expect(screen.getByText("Waiting")).toBeTruthy(); // blockchain check: no key yet
});
