// Bet size x price statistics: derived numbers per cell, totals, colours and the plain-language summary.
import type { BracketCell, BracketCells, CellVerdict, Verdict, VerdictOverall } from "./types";

export const EMPTY: BracketCell = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
export const [ORDERS, USD, PNL, WON, LOST, OPEN, USD_SETTLED, SHARES, H_WON, H_LOST, H_USD, H_SHARES] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];

export type Metric = "pnl" | "ret" | "edge" | "orders" | "usd" | "verdict" | "leaking";
export const METRICS: { key: Metric; label: string; help?: string; overallOnly?: boolean }[] = [
  { key: "pnl", label: "Realized PnL", help: "Profit or loss of the settled orders, in dollars" },
  { key: "ret", label: "Return", help: "Realized PnL ÷ money bet on the settled orders: profit per $1 bet. +0.20 = +20%" },
  { key: "edge", label: "Edge", help: "Bet win rate − the average price paid for those bets: how much better than the market's odds it bets" },
  { key: "orders", label: "Orders", help: "Number of buy orders" },
  { key: "usd", label: "Money bet", help: "Dollars spent on buy orders (price × shares, summed)" },
  { key: "verdict", label: "Copy verdict", help: "Copy, reduce or skip per band, from its evidence" },
  { key: "leaking", label: "Wallets losing", help: "Share of the wallets trading in a band that lose money there", overallOnly: true },
];

export function add(a: BracketCell, b: BracketCell): BracketCell {
  return a.map((x, i) => x + b[i]) as BracketCell;
}

/** Total of the cells matching a filter (a size row, a price column, or everything). */
export function total(cells: BracketCells, keep: (s: number, p: number) => boolean = () => true): BracketCell {
  let t = EMPTY;
  for (const [k, c] of Object.entries(cells)) {
    const [s, p] = k.split(",").map(Number);
    if (keep(s, p)) t = add(t, c);
  }
  return t;
}

export interface Derived {
  orders: number;
  usd: number;
  pnl: number;
  settled: number;
  won: number;
  lost: number;
  open: number;
  /** Trade win rate: settled orders that made any profit, resales included. */
  winRate: number | null;
  avgPrice: number | null;
  /** Orders held untouched to resolution, won and lost (a 50-50 resolution counts in neither). */
  held: number;
  heldWon: number;
  /** Resolution win rate: of the held orders, the share whose outcome won — the chance of the bet itself winning. */
  betWinRate: number | null;
  /** Average price of the held orders. */
  betAvgPrice: number | null;
  /** Edge = resolution win rate − the average price of those same orders. */
  edge: number | null;
  ret: number | null;
}

export function derive(c: BracketCell): Derived {
  const settled = c[WON] + c[LOST];
  const winRate = settled ? c[WON] / settled : null;
  const avgPrice = c[SHARES] > 0 ? c[USD] / c[SHARES] : null;
  const held = (c[H_WON] ?? 0) + (c[H_LOST] ?? 0);
  const betWinRate = held ? c[H_WON] / held : null;
  const betAvgPrice = c[H_SHARES] > 0 ? c[H_USD] / c[H_SHARES] : null;
  return {
    orders: c[ORDERS], usd: c[USD], pnl: c[PNL], settled, won: c[WON], lost: c[LOST], open: c[OPEN], winRate, avgPrice,
    held, heldWon: c[H_WON] ?? 0, betWinRate, betAvgPrice,
    edge: betWinRate !== null && betAvgPrice !== null ? betWinRate - betAvgPrice : null,
    ret: c[USD_SETTLED] > 0 ? c[PNL] / c[USD_SETTLED] : null,
  };
}

export function metricValue(m: Metric, c: BracketCell, leak?: { wallets: number; leaking: number }): number | null {
  const d = derive(c);
  if (m === "pnl") return d.settled ? d.pnl : null;
  if (m === "edge") return d.edge;
  if (m === "ret") return d.ret;
  if (m === "orders") return d.orders || null;
  if (m === "usd") return d.usd || null;
  if (m === "verdict") return null; // coloured by verdict, not by a number
  return leak && leak.wallets ? leak.leaking / leak.wallets : null;
}

// Colours: diverging blue (gain) <-> red (loss) through a neutral gray for PnL and edge; one-hue blue for counts and
// money; one-hue red for the share of wallets losing in a cell. Validated against the app's dark surface (#12161d).
const GAIN = "#338ced";
const LOSS = "#eb6263";
const MID = "#383838";
const LOW = "#1a1f28";

export function fill(m: Metric, v: number | null, scale: number): string {
  if (v === null || !scale) return "transparent";
  const t = Math.min(1, Math.sqrt(Math.abs(v) / scale));
  const pc = Math.round(t * 100);
  if (m === "pnl" || m === "edge" || m === "ret") return `color-mix(in oklab, ${v >= 0 ? GAIN : LOSS} ${pc}%, ${MID})`;
  if (m === "leaking") return `color-mix(in oklab, ${LOSS} ${pc}%, ${LOW})`;
  return `color-mix(in oklab, ${GAIN} ${pc}%, ${LOW})`;
}

/** The colour scale: the largest absolute value among the cells (edge is fixed at 25c, the share at 100%). */
export function scaleOf(m: Metric, values: (number | null)[]): number {
  if (m === "edge") return 0.25;
  if (m === "ret") return 0.5;
  if (m === "leaking" || m === "verdict") return 1;
  return Math.max(0, ...values.map((v) => Math.abs(v ?? 0)));
}

// Copy verdicts: blue = copy at the full ratio, gray = reduced ratio, red = skip (a leak); always shown with their word.
export const VERDICT_LABEL: Record<Verdict, string> = { copy: "Copy", reduce: "Reduce", skip: "Skip", few: "Too few" };
export const VERDICT_HELP: Record<Verdict, string> = {
  copy: "proven edge and profitable: copy at the full ratio",
  reduce: "mixed evidence: copy at a reduced ratio",
  skip: "loses money: do not copy",
  few: "under 10 settled orders: not judged, copy at a reduced ratio",
};

export function verdictFill(v: Verdict | undefined): string {
  if (v === "copy") return `color-mix(in oklab, ${GAIN} 70%, ${MID})`;
  if (v === "skip") return `color-mix(in oklab, ${LOSS} 70%, ${MID})`;
  if (v === "reduce") return MID;
  return "transparent";
}

/** All wallets: the share of judged wallets (few excluded) that skip a band, and the share that copy it. */
export function verdictShares(o: VerdictOverall | undefined) {
  const judged = o ? o.copy + o.reduce + o.skip : 0;
  return judged ? { skip: o!.skip / judged, copy: o!.copy / judged, judged } : null;
}

/** The colour of a band in the all-wallets verdict view: redder the more wallets skip it, by the skip share. */
export function verdictShareFill(o: VerdictOverall | undefined): string {
  const s = verdictShares(o);
  return s ? fill("leaking", s.skip, 1) : "transparent";
}

export type { CellVerdict };

export const pctTxt = (x: number) => (x > 0 && x < 0.001 ? "<0.1%" : `${(x * 100).toFixed(x < 0.1 ? 1 : 0)}%`);

/** "Of 12,345 orders: 82% at $1–10, ..." and "By price: ...", the shares of orders per band (bands with any orders). */
export function shares(cells: BracketCells, sizeBands: string[], priceBands: string[]) {
  const all = total(cells)[ORDERS] || 1;
  const bySize = sizeBands.map((label, s) => ({ label, share: total(cells, (x) => x === s)[ORDERS] / all })).filter((x) => x.share > 0);
  const byPrice = priceBands.map((label, p) => ({ label, share: total(cells, (_, y) => y === p)[ORDERS] / all })).filter((x) => x.share > 0);
  return { bySize, byPrice, text: (xs: { label: string; share: number }[]) => xs.map((x) => `${pctTxt(x.share)} at ${x.label}`).join(", ") };
}

export interface Ranked {
  key: string;
  size: string;
  price: string;
  d: Derived;
}

/** Where the money is made and where it leaks: cells by realized PnL, with at least `minSettled` settled orders. */
export function bestAndWorst(cells: BracketCells, sizeBands: string[], priceBands: string[], minSettled = 5, n = 3) {
  const rows: Ranked[] = Object.entries(cells).map(([key, c]) => {
    const [s, p] = key.split(",").map(Number);
    return { key, size: sizeBands[s], price: priceBands[p], d: derive(c) };
  }).filter((r) => r.d.settled >= minSettled);
  const best = rows.filter((r) => r.d.pnl > 0).sort((a, b) => b.d.pnl - a.d.pnl).slice(0, n);
  const leaks = rows.filter((r) => r.d.pnl < 0).sort((a, b) => a.d.pnl - b.d.pnl).slice(0, n);
  return { best, leaks };
}
