import { describe, expect, it } from "vitest";
import { bestAndWorst, derive, fill, metricValue, shares, total } from "./brackets";
import type { BracketCells } from "./types";

// [orders, $ in, PnL, won, lost, open, $ in settled, shares, held won, held lost, held $ in, held shares]
const cells: BracketCells = {
  "1,0": [80, 400, 300, 30, 50, 0, 400, 8000, 10, 60, 300, 6000],     // $1-10 at 5c: wins rarely, but profitable
  "2,3": [15, 1000, -150, 10, 5, 0, 1000, 1400, 6, 4, 700, 1000],   // $10-100 at ~71c: leaks
  "4,5": [5, 5000, 100, 5, 0, 0, 5000, 5100, 5, 0, 5000, 5100],      // $2k-5k at ~98c
};

describe("bet size x price helpers", () => {
  it("derives trade and bet win rates, average price, edge and return", () => {
    const d = derive(cells["2,3"]);
    expect(d.winRate).toBeCloseTo(10 / 15);
    expect(d.avgPrice).toBeCloseTo(1000 / 1400);
    expect(d.held).toBe(10);
    expect(d.betWinRate).toBeCloseTo(0.6);
    expect(d.edge).toBeCloseTo(0.6 - 0.7); // from the held orders only
    expect(d.ret).toBeCloseTo(-0.15);
  });

  it("sums rows, columns and everything", () => {
    expect(total(cells)[0]).toBe(100);
    expect(total(cells, (s) => s === 1)[1]).toBe(400);
    expect(total(cells, (_, p) => p === 5)[2]).toBe(100);
  });

  it("writes the order shares the way the summary reads them", () => {
    const sh = shares(cells, ["<$1", "$1–10", "$10–100", "$100–500", "$500–1k"], ["1–10¢", "10–30¢", "30–60¢", "60–85¢", "85–95¢", "95–100¢"]);
    expect(sh.text(sh.bySize)).toBe("80% at $1–10, 15% at $10–100, 5.0% at $500–1k");
    expect(sh.byPrice.map((x) => x.label)).toEqual(["1–10¢", "60–85¢", "95–100¢"]);
  });

  it("finds where money is made and where it leaks", () => {
    const { best, leaks } = bestAndWorst(cells, ["a", "b", "c", "d", "e"], ["p0", "p1", "p2", "p3", "p4", "p5"]);
    expect(best.map((r) => r.key)).toEqual(["1,0", "4,5"]);
    expect(leaks.map((r) => r.key)).toEqual(["2,3"]);
  });

  it("colours gains and losses with different hues and leaves empty cells clear", () => {
    expect(fill("pnl", 300, 300)).toContain("#338ced");
    expect(fill("pnl", -150, 300)).toContain("#eb6263");
    expect(fill("pnl", null, 300)).toBe("transparent");
    expect(metricValue("leaking", cells["2,3"], { wallets: 4, leaking: 1 })).toBe(0.25);
  });
});

describe("copy verdict helpers", () => {
  it("colours each verdict and shares skip and copy among judged wallets", async () => {
    const { verdictFill, verdictShares, VERDICT_LABEL } = await import("./brackets");
    expect(verdictFill("few")).toBe("transparent");
    expect(verdictFill("copy")).not.toBe(verdictFill("skip"));
    expect(VERDICT_LABEL.reduce).toBe("Reduce");
    const s = verdictShares({ copy: 10, reduce: 30, skip: 60, few: 500, copy_pnl: 0, skip_pnl: 0 })!;
    expect(s.skip).toBeCloseTo(0.6);
    expect(s.copy).toBeCloseTo(0.1);
    expect(verdictShares({ copy: 0, reduce: 0, skip: 0, few: 9, copy_pnl: 0, skip_pnl: 0 })).toBeNull();
  });
});
