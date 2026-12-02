// The copy lists in plain words: what each list means, the colour and icon it wears, and why a wallet sits where it is.
// The rule itself lives in wallet_tracker/copycheck/walkforward.py (status, checks, apply_pause_rule).
import type { Candidate, CandidateList, CheckId } from "./types";

export type ListKey = CandidateList | "none";

/** Each list has its own colour AND icon AND word, so it never depends on colour alone. */
export const LIST_META: Record<ListKey, { label: string; short: string; icon: string; tone: string; what: string; action: string }> = {
  copy: {
    label: "Copy", short: "Copy", icon: "✓", tone: "copy",
    what: "Passes every check of the copy rule below.",
    action: "Copy every buy at full size.",
  },
  half: {
    label: "Copy at half size", short: "Half size", icon: "½", tone: "half",
    what: "Passes every check, but just came back from a 7–30 day pause.",
    action: "Copy at half size for 14 days, then full size.",
  },
  observe: {
    label: "Observe", short: "Observe", icon: "◔", tone: "observe",
    what: "Promising (evidence z ≥ 3 over 10+ bets) but fails at least one check.",
    action: "Don't copy yet. It moves to Copy as soon as it passes every check.",
  },
  none: {
    label: "Not on a list", short: "None", icon: "✕", tone: "none",
    what: "Traded in the last 90 days, but lost money overall or shows no real edge.",
    action: "Never copied.",
  },
};

/** The checks, in short words, for "what it still misses". */
export const CHECK_SHORT: Record<CheckId, string> = {
  profit: "Lost money overall",
  evidence: "Edge not proven yet",
  recent: "Lost money in the last 30 days",
  price95: "Mostly 95¢+ buys",
  pause: "Back from a 30+ day pause",
};

export const CHECK_HELP: Record<CheckId, string> = {
  profit: "Realized PnL over its whole history must be above $0.",
  evidence:
    "Its wins must be too many to be luck: 30+ bets held to resolution winning clearly more often than the price paid (z ≥ 5, edge ≥ 3¢), " +
    "or 30+ finished positions whose returns are steadily positive (money z ≥ 5). z is how many standard errors the result sits above chance.",
  recent: "Realized PnL over the last 30 days must be $0 or more: a wallet that has started losing is not copied.",
  price95: "Under half of its buy money may go to 95¢+ prices: there the copy's 1¢ slippage eats most of the profit.",
  pause: "A wallet back after 30+ days without buying is observed until the trades since its return pass the rule on their own.",
};

/** Why the other scanned wallets are on no list. */
export const EXCLUDED_LABEL: Record<"loss" | "weak" | "few" | "empty", string> = {
  loss: "Lost money overall",
  weak: "No real edge (z under 3)",
  few: "Fewer than 10 finished bets",
  empty: "No trades we could read",
};

/** The rank score, in words (tested in the walk-forward of 1 Dec 2026). */
export const SCORE_HELP =
  "Rank score, 0–100: the average of two ranks inside the list, its 30-day PnL and its days active of the last 30. " +
  "Tested on 11 past dates: the top fifth by this score made a trimmed +$207 per wallet copied over the next 14 days and 73% were profitable; the bottom fifth +$9 and 62%.";

export function whyLine(c: Candidate): string {
  if (c.list === "half") return c.note ?? "Back from a 7–30 day pause: half size for 14 days";
  if (c.list === "copy") return c.note ?? "Passes every check";
  return c.missing.map((m) => CHECK_SHORT[m]).join(" · ") || "—";
}

/** The evidence in a few words: the stronger of the two kinds. */
export function evidenceText(c: Candidate): string {
  const z = c.z ?? -99;
  const mz = c.money_z ?? -99;
  if (z >= mz && c.z !== null) return `${c.held.toLocaleString()} bets · z ${c.z.toFixed(1)}`;
  if (c.money_z !== null) return `${c.finished.toLocaleString()} positions · money z ${c.money_z.toFixed(1)}`;
  return "—";
}

/** M0112 model statuses, as a second opinion. */
export const M0112_WORD: Record<string, string> = {
  target: "Copy", watch: "Watch", excluded: "Excluded", too_big: "Too big", thin: "Thin", unscored: "No model",
};
