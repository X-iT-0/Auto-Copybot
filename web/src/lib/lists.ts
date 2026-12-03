// The copy lists in plain words: what each list means, the colour and icon it wears, the measures of the weighted copy
// score and their classes, and why a wallet sits where it is. The rule itself: wallet_tracker/copycheck/ (profile.py,
// weights.py, walkforward.py judge/checks).
import type { Candidate, GateId, MeasureId } from "./types";

export type ListKey = "copy" | "observe" | "none";

/** Each list has its own colour AND icon AND word, so it never depends on colour alone. */
export const LIST_META: Record<ListKey, { label: string; short: string; icon: string; tone: string; what: string; action: string }> = {
  copy: {
    label: "Copy", short: "Copy", icon: "✓", tone: "copy",
    what: "Copy score 50+ and passes both hard rules.",
    action: "Copy every buy.",
  },
  observe: {
    label: "Observe", short: "Observe", icon: "◔", tone: "observe",
    what: "Copy score 25+, or 50+ but fails a hard rule.",
    action: "Don't copy yet. It moves to Copy as soon as it scores 50+ and passes both rules.",
  },
  none: {
    label: "Not on a list", short: "None", icon: "✕", tone: "none",
    what: "Traded in the last 90 days, but no profit, too little evidence, or a copy score under 25.",
    action: "Never copied.",
  },
};

/** The two hard rules, and the score line, in short words for "what it still misses". */
export const MISS_SHORT: Record<GateId | "score", string> = {
  recent: "Lost money in the last 30 days",
  price95: "15%+ of buy money at 95¢+",
  score: "Copy score under 50",
};

export const GATE_HELP: Record<GateId, string> = {
  recent: "Realized PnL over the last 30 days must be $0 or more: a wallet that has started losing is not copied.",
  price95: "Under 15% of its buy money may go to prices of 95¢ or more: there a copy's 1¢ slippage eats most of the profit.",
};

/** What z means, in plain words (used for the Evidence measure). */
export const Z_HELP =
  "z counts how far a wallet's results sit above luck, in standard errors. Bets held to resolution: a bet bought at 40¢ wins 40% of the time " +
  "if the price is fair, so a wallet that wins 75% of 40¢ bets beats the price by 35¢ a bet; z = that edge ÷ the spread luck alone would give over " +
  "as many bets. Money z does the same with the return of every finished position (also those sold early). z 3 happens by luck about once in " +
  "740 wallets, z 5 about once in 3.5 million, so with hundreds of thousands of wallets only z 5+ is proof. It is measured on its own, not " +
  "derived from the timeframes.";

/** Each measure of the copy score: what it is, in plain words. */
export const MEASURE_HELP: Record<MeasureId, string> = {
  pattern: "Which of its five timeframes made money: 3, 7, 14, 30 days and all time (a wallet under 30 days old: the same five, scaled to its age).",
  vol: "PnL / Vol: realized PnL ÷ the money its finished positions cost, per timeframe. 10%+ or 5–10% over the first 3, 4 or all 5 timeframes.",
  ret_last: "PnL / Vol over its last 25 finished positions, whatever their dates: fair to wallets that trade on few days.",
  active: "Days with a buy ÷ days in the 30-day timeframe (or its scaled one, for younger wallets).",
  win_rate: "Finished positions with a profit ÷ all finished positions.",
  dd: "Max drawdown: the deepest fall of its cumulative realized PnL from a peak, counted in typical bets (its median position cost).",
  hedge: "Hedge share, 90 days: buy money in markets where it bought both outcomes ÷ all its buy money.",
  exits: "Early exits that don't pay a copy, 90 days: positions sold before resolution at under 3¢ above the buy price ÷ finished positions.",
  streak: "Losing streaks, 90 days: its longest run of losing positions in a row, and how often it lost 5+ in a row.",
  evidence: Z_HELP,
  sample: "How many positions it has finished: the evidence behind every other measure.",
  age: "Days since its first trade.",
  p95: "Share of its buy money at 95¢ or more (15%+ also fails a hard rule).",
  pause: "The pause of 3+ days without a buy that it came back from in the last 14 days.",
};

const PATTERN_WORD: Record<string, string> = {
  all: "Profitable in all 5", dip: "Only the 3 days lost", recovering: "Recent profit, low all time", fading: "3–14 d profit, 30 d low",
  mixed: "Mixed", none: "Lost in all 5",
};

/** A class in words: "10_4" -> "10%+ over 3–30 d". */
export function classWord(measure: MeasureId, cls: string): string {
  if (measure === "pattern") return PATTERN_WORD[cls] ?? cls;
  if (measure === "vol") {
    if (cls === "below") return "Below 5% somewhere in 3–14 d";
    const [lvl, span] = cls.split("_");
    return `${lvl}%+ over ${span === "5" ? "all 5" : span === "4" ? "3–30 d" : "3–14 d"}`;
  }
  if (measure === "pause") return cls === "none" ? "No pause" : `Back from ${cls} days`;
  if (measure === "streak") return cls === "2 or less" ? "Never 3+ in a row" : cls.startsWith("5+") ? `5+ in a row, ${cls.slice(3)}` : `${cls} in a row at most`;
  return cls;
}

/** Why the other scanned wallets are on no list. */
export const EXCLUDED_LABEL: Record<"loss" | "weak" | "few" | "low" | "empty", string> = {
  loss: "No profit, all time or 30 days",
  weak: "No real edge (z under 1.5)",
  few: "Fewer than 10 finished bets",
  low: "Copy score under 25",
  empty: "No trades we could read",
};

/** The score, in words. */
export const SCORE_HELP =
  "Copy score: the points of the wallet's class in each of 14 measures, added up. The points were fitted on what copying actually earned: " +
  "184,135 past picks on 11 dates, each copied with $1,000 for the next 14 days. 50+ is the Copy line.";

export function whyLine(c: Candidate): string {
  if (c.list === "copy") return `Score ${c.score.toFixed(0)} · passes both rules`;
  const miss = [...c.missing.map((m) => MISS_SHORT[m])];
  if (c.score < 50) miss.push(MISS_SHORT.score);
  return miss.join(" · ") || "—";
}

/** The evidence in a few words: the stronger of the two kinds. */
export function evidenceText(c: Candidate): string {
  const z = c.z ?? -99;
  const mz = c.money_z ?? -99;
  if (z >= mz && c.z !== null) return `${c.held.toLocaleString()} bets · z ${c.z.toFixed(1)}`;
  if (c.money_z !== null) return `${c.finished.toLocaleString()} positions · money z ${c.money_z.toFixed(1)}`;
  return "—";
}

/** "3 d", "12 d": a timeframe's length. */
export const daysWord = (d: number) => (d >= 10 ? `${Math.round(d)} d` : `${Number(d.toFixed(1))} d`);

/** M0112 model statuses, as a second opinion. */
export const M0112_WORD: Record<string, string> = {
  target: "Copy", watch: "Watch", excluded: "Excluded", too_big: "Too big", thin: "Thin", unscored: "No model",
};

/** A wallet putting at least this share of its buy money into combo (parlay) markets is marked "can't copy": future.news can't copy combo markets. 15%: user's rule, 2 Dec 2026. */
export const COMBO_LIMIT = 0.15;
