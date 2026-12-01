// Display formatting. Numbers are always shown with a sign where they are profit or loss,

// so colour is never the only cue (design system rule).

const MINUS = "−";

export function usd(n: number | null | undefined, opts: { signed?: boolean; cents?: boolean } = {}): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const abs = Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: opts.cents ? 2 : 0, minimumFractionDigits: opts.cents ? 2 : 0 });
  const rounded = opts.cents ? Math.round(n * 100) : Math.round(n);
  if (rounded === 0) return "$0";
  const sign = n < 0 ? MINUS : opts.signed ? "+" : "";
  return `${sign}$${abs}`;
}

/** $1.2M, $35k, −$1.5k, $820, $0.42: for a wide table where whole dollars would crowd the columns. */
export function compactUsd(n: number | null | undefined, opts: { signed?: boolean } = {}): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const a = Math.abs(n);
  if (a < 0.005) return "$0";
  const sign = n < 0 ? MINUS : opts.signed ? "+" : "";
  if (a >= 1e9) return `${sign}$${(a / 1e9).toFixed(a >= 1e10 ? 0 : 1)}B`;
  if (a >= 1e6) return `${sign}$${(a / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `${sign}$${Math.round(a / 1e3)}k`;
  if (a >= 1e3) return `${sign}$${(a / 1e3).toFixed(1)}k`;
  if (a < 10 && Math.round(a) !== a) return `${sign}$${a.toFixed(2)}`;
  return `${sign}$${Math.round(a)}`;
}

export function pct(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined) return "—";
  const v = n * 100;
  return v === 100 ? "100%" : `${v.toFixed(digits)}%`;
}

export function count(n: number | null | undefined): string {
  return n === null || n === undefined ? "—" : n.toLocaleString("en-US");
}

export function shortAddr(a: string): string {
  return a.length > 12 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;
}

export function ago(ts: number | null | undefined, now: number = Date.now() / 1000): string {
  if (!ts) return "—";
  const s = Math.max(0, Math.round(now - ts));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function days(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return n < 10 ? `${n.toFixed(1)} d` : `${Math.round(n).toLocaleString("en-US")} d`;
}

export function initials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

export const cents = (x: number | null | undefined, d = 1) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(d)}¢`);

export const signedCents = (x: number | null | undefined) => (x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(2)}¢`);

export const clock = (ts: number | null | undefined) => (ts ? new Date(ts * 1000).toLocaleString([], { hour12: false, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");

export const signedUsd = (x: number | null | undefined) => compactUsd(x, { signed: true });

export const signedPct = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(d)}%`);

export const tone = (x: number | null | undefined) => ((x ?? 0) > 0 ? "profit" : (x ?? 0) < 0 ? "loss" : "");

export const ratioText = (n: number | null | undefined) => (n ? `1:${n >= 10 ? Math.round(n) : n}` : "—");
