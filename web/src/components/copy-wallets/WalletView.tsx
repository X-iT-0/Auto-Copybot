// The drawer's Wallet tab, laid out like the wallet's page on future.news: its stats, the profit/loss curve, the positions it
// holds now and the positions it closed in the last day, week, month or year. Read live from Polymarket (cached a minute).
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { useWalletClosed, useWalletPositions, useWalletSummary } from "../../lib/api";
import { ago, cents, clock, compactUsd, count, pct, signedPct, signedUsd, tone } from "../../lib/format";
import type { ClosedPeriod, LivePosition, WalletSummary } from "../../lib/types";
import { Pager } from "../ui";

const PAGE = 25;
const CLOSED_PERIODS: [ClosedPeriod, string][] = [["1d", "1 day"], ["7d", "7 days"], ["30d", "30 days"], ["1y", "1 year"]];
const CURVE_RANGES: [string, string, number][] = [["7d", "1W", 7], ["30d", "1M", 30], ["1y", "1Y", 365], ["all", "All", Infinity]];
const marketUrl = (p: LivePosition) => (p.event_slug ? `https://polymarket.com/event/${p.event_slug}` : null);

export function WalletView({ wallet }: { wallet: string }) {
  const [tab, setTab] = useState<"open" | "closed">("open");
  return (
    <div className="wallet-view">
      <Summary wallet={wallet} />
      <section className="drawer-section" aria-label="Positions">
        <div className="tabs" role="tablist" aria-label="Positions">
          <button type="button" role="tab" className="tab" aria-selected={tab === "open"} onClick={() => setTab("open")}>Positions</button>
          <button type="button" role="tab" className="tab" aria-selected={tab === "closed"} onClick={() => setTab("closed")}>Closed</button>
        </div>
        {tab === "open" ? <OpenPositions wallet={wallet} /> : <ClosedPositions wallet={wallet} />}
      </section>
    </div>
  );
}

function Summary({ wallet }: { wallet: string }) {
  const { data, error, isLoading } = useWalletSummary(wallet);
  if (isLoading) return <p className="muted">Loading the wallet from Polymarket…</p>;
  if (error) return <p className="small">{(error as Error).message}</p>;
  if (!data) return null;
  return (
    <section className="drawer-section" aria-label="Wallet summary">
      <div className="wallet-stats">
        <Stat label="Positions value" value={compactUsd(data.value)} />
        <Stat label="Profit / loss" value={signedUsd(data.pnl)} cls={tone(data.pnl)} sub={`realized ${signedUsd(data.realized_pnl)} · open ${signedUsd(data.unrealized_pnl)}`} />
        <Stat label="Volume" value={compactUsd(data.volume)} />
        <Stat label="Biggest win" value={signedUsd(data.biggest_win)} />
        <Stat label="Trades" value={count(data.trades)} />
        <Stat label="Joined" value={data.joined ? new Date(data.joined * 1000).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" }) : "—"} sub={data.joined ? ago(data.joined) : undefined} />
      </div>
      <PnlCurve data={data} />
    </section>
  );
}

function Stat({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="mini-tile">
      <span className="tile-label">{label}</span>
      <span className={`mono strong ${cls}`}>{value}</span>
      {sub && <span className="small">{sub}</span>}
    </div>
  );
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(560);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(260, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

/** Profit/loss on positions per day: one line, the range's start as a dashed reference; hover for the day's numbers. */
function PnlCurve({ data }: { data: WalletSummary }) {
  const [range, setRange] = useState("30d");
  const [hover, setHover] = useState<number | null>(null);
  const [wrap, W] = useWidth<HTMLDivElement>();
  const days = CURVE_RANGES.find((r) => r[0] === range)![2];
  const pts = useMemo(() => {
    const all = data.curve;
    if (!all.length) return all;
    const end = all[all.length - 1][0];
    return all.filter(([t]) => t >= end - days * 86400);
  }, [data.curve, days]);
  if (pts.length < 2) return <p className="small">No profit/loss history yet.</p>;
  const H = 180, L = 8, R = 64, T = 10, B = 22;
  const ys = pts.map((p) => p[1]);
  const lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.05 || 1;
  const y0 = lo - pad, y1 = hi + pad;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  const x = (t: number) => L + ((t - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
  const line = pts.map(([t, v], i) => `${i ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const change = pts[pts.length - 1][1] - pts[0][1];
  const ticks = [y1 - pad, (y0 + y1) / 2, y0 + pad];
  const h = hover === null ? null : pts[hover];
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const tx = t0 + ((e.clientX - r.left - L) / Math.max(1, W - L - R)) * (t1 - t0);
    let best = 0;
    for (let i = 1; i < pts.length; i++) if (Math.abs(pts[i][0] - tx) < Math.abs(pts[best][0] - tx)) best = i;
    setHover(best);
  };
  return (
    <div className="pnl-curve">
      <div className="drawer-section-head">
        <span>
          <span className="tile-label">Profit / loss, {CURVE_RANGES.find((r) => r[0] === range)![1]}</span>{" "}
          <strong className={`mono ${tone(change)}`}>{signedUsd(change)}</strong>
        </span>
        <div className="tabs tabs-sm" role="group" aria-label="Range">
          {CURVE_RANGES.map(([k, l]) => <button key={k} type="button" className="tab" aria-pressed={k === range} onClick={() => setRange(k)}>{l}</button>)}
        </div>
      </div>
      <div className="chart-wrap" ref={wrap}>
        <svg className="equity" style={{ height: H }} viewBox={`0 0 ${W} ${H}`} onMouseMove={onMove} onMouseLeave={() => setHover(null)}
          role="img" aria-label={`Profit/loss on positions per day: ${signedUsd(change)} over the range`}>
          {ticks.map((v) => (
            <g key={v}>
              <line className="grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} />
              <text className="axis" x={W - R + 6} y={y(v) + 4}>{compactUsd(v)}</text>
            </g>
          ))}
          <line className="ref" x1={L} x2={W - R} y1={y(pts[0][1])} y2={y(pts[0][1])} />
          <text className="axis" x={L} y={H - 6}>{new Date(t0 * 1000).toLocaleDateString([], { month: "short", day: "numeric", year: days > 365 ? "2-digit" : undefined })}</text>
          <text className="axis" x={W - R} y={H - 6} textAnchor="end">{new Date(t1 * 1000).toLocaleDateString([], { month: "short", day: "numeric" })}</text>
          <path className="line" d={line} />
          {h && (
            <>
              <line className="cross" x1={x(h[0])} x2={x(h[0])} y1={T} y2={H - B} />
              <circle className="dot-mark" cx={x(h[0])} cy={y(h[1])} r={4} />
            </>
          )}
        </svg>
        {h && (
          <div className="chart-tip" style={{ left: Math.min(x(h[0]) + 12, W - 200), top: 8 }}>
            <span className="small">{new Date(h[0] * 1000).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" })}</span>
            <span className="mono strong">{signedUsd(h[1])}</span>
            <span className={`small mono ${tone(h[1] - pts[0][1])}`}>{signedUsd(h[1] - pts[0][1])} since the range's start</span>
          </div>
        )}
      </div>
    </div>
  );
}

function Market({ p }: { p: LivePosition }) {
  const url = marketUrl(p);
  const title = url ? <a href={url} target="_blank" rel="noopener noreferrer">{p.title}</a> : p.title;
  return (
    <span className="market-cell">
      {p.icon ? <img src={p.icon} alt="" loading="lazy" /> : <span className="market-icon-blank" aria-hidden="true" />}
      <span className="market-text">
        <span className="market-title">{title}</span>
        <span className={`outcome-chip ${/^(yes|up|over)$/i.test(p.outcome) ? "yes" : /^(no|down|under)$/i.test(p.outcome) ? "no" : ""}`}>{p.outcome}</span>
      </span>
    </span>
  );
}

type OpenSort = "value" | "pnl" | "bet" | "recent";

/** Every position in a market that has not resolved yet: what it paid, what it is worth now, its profit or loss so far. */
function OpenPositions({ wallet }: { wallet: string }) {
  const { data, error, isLoading } = useWalletPositions(wallet);
  const [sort, setSort] = useState<OpenSort>("value");
  const [page, setPage] = useState(1);
  const rows = useMemo(() => {
    const r = [...(data?.rows ?? [])];
    const key: Record<OpenSort, (p: LivePosition) => number> = {
      value: (p) => p.current_value, pnl: (p) => p.total_pnl, bet: (p) => p.current_size * p.avg_price, recent: (p) => p.last_event_at ?? 0,
    };
    return r.sort((a, b) => key[sort](b) - key[sort](a));
  }, [data, sort]);
  if (isLoading) return <p className="muted">Loading positions…</p>;
  if (error) return <p className="small">{(error as Error).message}</p>;
  if (!rows.length) return <p className="small">No open positions.</p>;
  const value = rows.reduce((s, p) => s + p.current_value, 0);
  const bet = rows.reduce((s, p) => s + p.current_size * p.avg_price, 0);
  const pnl = rows.reduce((s, p) => s + p.total_pnl, 0);
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);
  return (
    <>
      <p className="headline">
        <strong className="mono">{count(rows.length)}</strong> open positions{data?.truncated ? " (the first 5,000)" : ""}: {compactUsd(bet)} bet, worth{" "}
        <strong className="mono">{compactUsd(value)}</strong> now, profit/loss <strong className={`mono ${tone(pnl)}`}>{signedUsd(pnl)}</strong>.
      </p>
      <div className="drawer-controls">
        <div className="tabs tabs-sm" role="group" aria-label="Sort by">
          {([["value", "Value"], ["pnl", "Profit / loss"], ["bet", "Bet"], ["recent", "Latest trade"]] as [OpenSort, string][]).map(([k, l]) => (
            <button key={k} type="button" className="tab" aria-pressed={k === sort} onClick={() => { setSort(k); setPage(1); }}>{l}</button>
          ))}
        </div>
      </div>
      <div className="table-wrap">
        <table className="compact-table positions-table">
          <thead>
            <tr><th>Market</th><th className="num">Avg → now</th><th className="num">Bet</th><th className="num">Value</th><th className="num">Profit / loss</th></tr>
          </thead>
          <tbody>
            {shown.map((p) => {
              const cost = p.current_size * p.avg_price;
              return (
                <tr key={`${p.condition_id}-${p.outcome}`} title={`${count(Math.round(p.current_size))} shares · first bought ${clock(p.first_entry_at)} · last trade ${ago(p.last_event_at)}${p.end_date ? ` · ends ${p.end_date}` : ""}`}>
                  <td><Market p={p} /></td>
                  <td className="num mono">{cents(p.avg_price, 0)} → {cents(p.current_price, 0)}</td>
                  <td className="num mono">{compactUsd(cost)}</td>
                  <td className="num mono">{compactUsd(p.current_value)}</td>
                  <td className={`num mono ${tone(p.total_pnl)}`}>{signedUsd(p.total_pnl)}<span className="small"> {signedPct(cost > 0 ? p.unrealized_pnl / cost : null, 0)}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.length > PAGE && <Pager page={page} pages={Math.ceil(rows.length / PAGE)} onPage={setPage} />}
    </>
  );
}

/** Positions sold out or resolved in the period, newest first, with the period's totals. */
function ClosedPositions({ wallet }: { wallet: string }) {
  const [period, setPeriod] = useState<ClosedPeriod>("7d");
  const [page, setPage] = useState(1);
  const { data, error, isLoading, isFetching } = useWalletClosed(wallet, period);
  const rows = data?.rows ?? [];
  const bet = (p: LivePosition) => p.total_size * p.avg_price;
  const won = rows.filter((p) => p.realized_pnl > 0).length;
  const pnl = rows.reduce((s, p) => s + p.realized_pnl, 0);
  const money = rows.reduce((s, p) => s + bet(p), 0);
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);
  return (
    <>
      <div className="drawer-controls">
        <div className="tabs tabs-sm" role="group" aria-label="Closed in the last">
          {CLOSED_PERIODS.map(([k, l]) => <button key={k} type="button" className="tab" aria-pressed={k === period} onClick={() => { setPeriod(k); setPage(1); }}>{l}</button>)}
        </div>
      </div>
      {isLoading && <p className="muted">Loading closed positions{period === "1y" ? " (a year can take a few seconds)" : ""}…</p>}
      {error && <p className="small">{(error as Error).message}</p>}
      {data && !rows.length && <p className="small">Nothing closed in the last {CLOSED_PERIODS.find((p) => p[0] === period)![1]}.</p>}
      {data && rows.length > 0 && (
        <>
          <p className="headline" aria-busy={isFetching}>
            <strong className="mono">{count(rows.length)}</strong> positions closed in the last {CLOSED_PERIODS.find((p) => p[0] === period)![1]}
            {data.truncated ? " (the latest 5,000)" : ""}: <strong className="mono">{count(won)}</strong> with a profit ({pct(won / rows.length, 0)}).
            Realized PnL <strong className={`mono ${tone(pnl)}`}>{signedUsd(pnl)}</strong> on {compactUsd(money)} bet: return{" "}
            <strong className={`mono ${tone(pnl)}`}>{signedPct(money > 0 ? pnl / money : null)}</strong>.
          </p>
          <div className="table-wrap">
            <table className="compact-table positions-table">
              <thead>
                <tr><th>Market</th><th className="num">Avg price</th><th className="num">Bet</th><th className="num">Realized PnL</th><th className="num">Return</th><th className="num">Closed</th></tr>
              </thead>
              <tbody>
                {shown.map((p) => {
                  const b = bet(p);
                  return (
                    <tr key={`${p.condition_id}-${p.outcome}`} title={`${count(Math.round(p.total_size))} shares · first bought ${clock(p.first_entry_at)} · closed ${clock(p.last_event_at)}`}>
                      <td><Market p={p} /></td>
                      <td className="num mono">{cents(p.avg_price, 0)}</td>
                      <td className="num mono">{compactUsd(b)}</td>
                      <td className={`num mono ${tone(p.realized_pnl)}`}>{signedUsd(p.realized_pnl)}</td>
                      <td className={`num mono ${tone(p.realized_pnl)}`}>{signedPct(b > 0 ? p.realized_pnl / b : null, 0)}</td>
                      <td className="num mono">{ago(p.last_event_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {rows.length > PAGE && <Pager page={page} pages={Math.ceil(rows.length / PAGE)} onPage={setPage} />}
        </>
      )}
    </>
  );
}
