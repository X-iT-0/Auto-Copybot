// Filter model. The page URL holds the filters with the same names the API takes

// (category, <range>_min, <range>_max, sort, desc), plus `page`, so a filtered view can be bookmarked.

export const CATEGORIES: { slug: string; label: string }[] = [
  { slug: "sports", label: "Sports" },
  { slug: "politics", label: "Politics" },
  { slug: "crypto", label: "Crypto" },
  { slug: "esports", label: "Esports" },
  { slug: "iran", label: "Iran" },
  { slug: "weather", label: "Weather" },
  { slug: "finance", label: "Finance" },
  { slug: "pop-culture", label: "Culture" },
  { slug: "tech", label: "Tech" },
  { slug: "geopolitics", label: "Geopolitics" },
  { slug: "economy", label: "Economy" },
  { slug: "mention-markets", label: "Mentions" },
];
export const CATEGORY_LABEL: Record<string, string> = Object.fromEntries(CATEGORIES.map((c) => [c.slug, c.label]));

export type Unit = "d" | "$" | "%" | "";
export interface RangeDef {
  key: string;
  label: string;
  unit: Unit;
  hint: string;
}
export const RANGES: RangeDef[] = [
  { key: "age", label: "Wallet Age", unit: "d", hint: "Days since the wallet was created." },
  { key: "cash", label: "Cash", unit: "$", hint: "Uninvested pUSD and USDC.e held by the wallet." },
  { key: "volume", label: "Volume", unit: "$", hint: "All-time traded volume in USD." },
  { key: "markets", label: "Market Count", unit: "", hint: "Distinct markets traded, open or closed." },
  { key: "avg_bet", label: "Avg Bet", unit: "$", hint: "Average amount paid into a position." },
  { key: "pnl", label: "PnL", unit: "$", hint: "Realized PnL over closed positions. Can be negative." },
  { key: "win_rate", label: "Win Rate", unit: "%", hint: "Share of closed positions that made money." },
  { key: "drawdown", label: "Max Drawdown", unit: "$", hint: "Largest fall in cumulative realized PnL." },
];

export const PAGE_SIZE = 50;

/** "1,500", "2.5k", "1m", "-300" -> number; "" -> null; anything else -> NaN. */
export function parseAmount(text: string): number | null {
  const t = text.trim().replace(/,/g, "").replace(/^[−–]/, "-").toLowerCase();
  if (t === "") return null;
  const m = /^(-?\d*\.?\d+)\s*([kmb])?$/.exec(t);
  if (!m) return NaN;
  const mult = m[2] === "k" ? 1e3 : m[2] === "m" ? 1e6 : m[2] === "b" ? 1e9 : 1;
  return Number(m[1]) * mult;
}

export function selectedCategories(p: URLSearchParams): string[] {
  return (p.get("category") ?? "").split(",").filter((c) => c in CATEGORY_LABEL);
}

export function activeFilterCount(p: URLSearchParams): number {
  return (selectedCategories(p).length ? 1 : 0) + RANGES.filter((r) => p.has(`${r.key}_min`) || p.has(`${r.key}_max`)).length;
}

/** Query string for GET /api/wallets from the page URL. */
export function apiQuery(p: URLSearchParams): string {
  const q = new URLSearchParams();
  const cats = selectedCategories(p);
  if (cats.length) q.set("category", cats.join(","));
  for (const r of RANGES) {
    for (const end of ["min", "max"]) {
      const v = p.get(`${r.key}_${end}`);
      if (v !== null && v !== "" && Number.isFinite(Number(v))) q.set(`${r.key}_${end}`, v);
    }
  }
  q.set("sort", p.get("sort") ?? "pnl");
  q.set("desc", p.get("desc") === "0" ? "false" : "true");
  const page = Math.max(1, Number(p.get("page")) || 1);
  q.set("limit", String(PAGE_SIZE));
  q.set("offset", String((page - 1) * PAGE_SIZE));
  return q.toString();
}
