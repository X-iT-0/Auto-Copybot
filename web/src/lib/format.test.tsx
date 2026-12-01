// Number formats and the All wallets filter parsing.
import { cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { topCategories } from "../pages/Wallets";
import { activeFilterCount, apiQuery, parseAmount } from "./filters";
import { ago, compactUsd, days, pct, shortAddr, usd } from "./format";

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
