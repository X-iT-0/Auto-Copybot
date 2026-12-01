// The paper bot's equity over time: one line over a soft fill, the starting bankroll dashed, dollar and date axes, hover tooltip.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { clock, compactUsd, signedUsd, tone, usd } from "../../lib/format";
import type { BotSnapshot } from "../../lib/types";

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(640);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

const RANGES = [{ key: "1d", label: "24h", s: 86400 }, { key: "7d", label: "7d", s: 7 * 86400 }, { key: "all", label: "All", s: Infinity }];

function niceTicks(lo: number, hi: number, n = 4): number[] {
  const span = Math.max(1e-9, hi - lo);
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}

/** Equity over time: the bot's one line over a soft fill, the starting bankroll dashed; hover for the exact values. */
export function EquityChart({ data }: { data: BotSnapshot }) {
  const [range, setRange] = useState("all");
  const [hover, setHover] = useState<number | null>(null);
  const [wrap, W] = useWidth<HTMLDivElement>();
  const bank = data.account.bankroll;
  const all = useMemo(() => data.equity_curve.filter((p) => p.equity > 0 || p.cash > 0), [data.equity_curve]); // a zero row from before the account existed
  const span = RANGES.find((r) => r.key === range)!.s;
  const tEnd = all.length ? all[all.length - 1].ts : 0;
  const pts = all.filter((p) => p.ts >= tEnd - span);
  const H = 240, L = 64, R = 12, T = 14, B = 26;

  if (pts.length < 2) {
    return (
      <section className="card chart-card" ref={wrap}>
        <div className="card-head"><h2>Equity</h2></div>
        <p className="small muted">The curve starts after the first five minutes; one point every five minutes.</p>
      </section>
    );
  }
  const t0 = pts[0].ts, t1 = pts[pts.length - 1].ts;
  const vals = pts.map((p) => p.equity).concat(bank);
  const pad = Math.max(1, (Math.max(...vals) - Math.min(...vals)) * 0.12);
  const lo = Math.min(...vals) - pad, hi = Math.max(...vals) + pad;
  const x = (t: number) => L + ((t - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)},${y(p.equity).toFixed(1)}`).join("");
  const area = `${line}L${x(t1).toFixed(1)},${H - B}L${x(t0).toFixed(1)},${H - B}Z`;
  const yt = niceTicks(lo, hi, 4);
  const xt = Array.from({ length: 5 }, (_, i) => t0 + ((t1 - t0) * i) / 4);
  // dates over several days, date and time over about a day, times within a day
  const spanS = t1 - t0;
  const tFmt: Intl.DateTimeFormatOptions = spanS > 3 * 86400 ? { month: "short", day: "numeric" }
    : spanS > 18 * 3600 ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false } : { hour: "2-digit", minute: "2-digit", hour12: false };
  const fmtT = (t: number) => new Date(t * 1000).toLocaleString([], tFmt);
  // whole dollars on the axis (a $30 move on $10,000 must still read), cents only when the range is under $10
  const tickFmt = (v: number) => usd(v, { cents: hi - lo < 10 });
  const last = pts[pts.length - 1];
  const up = last.equity >= bank;
  const h = hover != null ? pts[hover] : null;
  const change = last.equity - pts[0].equity;

  return (
    <section className="card chart-card">
      <div className="card-head">
        <div>
          <h2>Equity</h2>
          <p className="small muted">
            <span className={`mono strong ${up ? "profit" : "loss"}`}>{usd(last.equity)}</span> now · {signedUsd(change)} over {RANGES.find((r) => r.key === range)!.label === "All" ? "the whole run" : `the last ${RANGES.find((r) => r.key === range)!.label}`}
          </p>
        </div>
        <div className="tabs tabs-sm" role="tablist" aria-label="Range">
          {RANGES.map((r) => <button key={r.key} type="button" role="tab" className="tab" aria-selected={range === r.key} onClick={() => setRange(r.key)}>{r.label}</button>)}
        </div>
      </div>
      <div className="chart-wrap" ref={wrap}>
        <svg width={W} height={H} className={`equity ${up ? "up" : "down"}`} role="img"
          aria-label={`Equity from ${compactUsd(pts[0].equity)} to ${compactUsd(last.equity)}; started at ${compactUsd(bank)}`}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
            const t = t0 + ((e.clientX - r.left - L) / (W - L - R)) * (t1 - t0);
            let best = 0;
            pts.forEach((p, i) => { if (Math.abs(p.ts - t) < Math.abs(pts[best].ts - t)) best = i; });
            setHover(best);
          }}>
          <defs>
            <linearGradient id={`eq-fill-${data.name}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" className="fill-top" />
              <stop offset="100%" className="fill-bottom" />
            </linearGradient>
          </defs>
          {yt.map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className="grid" />
              <text x={L - 8} y={y(v)} className="axis" textAnchor="end" dominantBaseline="middle">{tickFmt(v)}</text>
            </g>
          ))}
          {xt.map((t, i) => (
            <text key={i} x={x(t)} y={H - 6} className="axis" textAnchor={i === 0 ? "start" : i === 4 ? "end" : "middle"}>{fmtT(t)}</text>
          ))}
          <path d={area} fill={`url(#eq-fill-${data.name})`} />
          <line x1={L} x2={W - R} y1={y(bank)} y2={y(bank)} className="ref" />
          <text x={W - R} y={y(bank) - 6} className="axis ref-label" textAnchor="end">start {usd(bank)}</text>
          <path d={line} className="line" />
          <circle cx={x(last.ts)} cy={y(last.equity)} r={4} className="dot-mark" />
          {h && (
            <>
              <line x1={x(h.ts)} x2={x(h.ts)} y1={T} y2={H - B} className="cross" />
              <circle cx={x(h.ts)} cy={y(h.equity)} r={5} className="dot-mark" />
            </>
          )}
        </svg>
        {h && (
          <div className="chart-tip" style={{ left: Math.min(W - 190, Math.max(0, x(h.ts) + 12)), top: 8 }} role="status">
            <span className="small">{clock(h.ts)}</span>
            <strong className="mono">{usd(h.equity, { cents: true })}</strong>
            <span className={`small mono ${tone(h.equity - bank)}`}>{signedUsd(h.equity - bank)} vs start</span>
            <span className="small mono">cash {compactUsd(h.cash)} · in positions {compactUsd(h.exposure)}</span>
          </div>
        )}
      </div>
    </section>
  );
}
