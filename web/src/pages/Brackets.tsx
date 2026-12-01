// The Bet size x price page: one wallet's buy orders (or all wallets') split by bet size and entry price, per period,
// with money in, realized PnL, win rate and edge per cell. Shows where a wallet makes money and where it leaks it.
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Tile, WalletLink } from "../components/ui";
import { useBrackets, useBracketsOverall } from "../lib/api";
import { bestAndWorst, derive, fill, METRICS, metricValue, ORDERS, pctTxt, scaleOf, shares, total, type Derived, type Metric } from "../lib/brackets";
import { cents, compactUsd, count, pct, signedCents, signedPct, signedUsd, tone } from "../lib/format";
import type { BracketCell, BracketCells } from "../lib/types";

const PERIOD_LABEL: Record<string, string> = { "1d": "1 day", "3d": "3 days", "7d": "7 days", "14d": "14 days", "30d": "30 days", "60d": "60 days", "90d": "90 days", all: "All time" };
const ADDR = /^0x[0-9a-fA-F]{40}$/;

type Leak = { wallets: number; leaking: number };

function primary(m: Metric, d: Derived, leak?: Leak): string {
  if (m === "pnl") return d.settled ? signedUsd(d.pnl) : "—";
  if (m === "edge") return signedCents(d.edge);
  if (m === "orders") return count(d.orders);
  if (m === "usd") return compactUsd(d.usd);
  return leak && leak.wallets ? pct(leak.leaking / leak.wallets, 0) : "—";
}

export default function Brackets() {
  const [params, setParams] = useSearchParams();
  const wallet = (params.get("wallet") ?? "").toLowerCase();
  const isWallet = ADDR.test(wallet);
  const period = params.get("period") ?? "30d";
  const view = params.get("view") === "table" ? "table" : "grid";
  let metric = (params.get("metric") as Metric) ?? "pnl";
  if (isWallet && metric === "leaking") metric = "pnl";
  const [draft, setDraft] = useState(wallet);

  const one = useBrackets(isWallet ? wallet : null);
  const all = useBracketsOverall(!isWallet);
  const data = isWallet ? one.data : all.data;
  const error = isWallet ? one.error : all.error;
  const loading = isWallet ? one.isLoading : all.isLoading;

  const set = (k: string, v: string | null) => setParams((prev) => {
    const n = new URLSearchParams(prev);
    if (v === null || v === "") n.delete(k);
    else n.set(k, v);
    return n;
  }, { replace: true });

  // cells of the chosen period, in the same shape for one wallet and for all wallets
  const { cells, leaks } = useMemo(() => {
    const c: BracketCells = {};
    const l: Record<string, Leak> = {};
    if (data && "wallet" in data) Object.assign(c, data.windows[period] ?? {});
    else if (data) for (const [k, v] of Object.entries(data.windows[period] ?? {})) {
      c[k] = v.sum;
      l[k] = { wallets: v.wallets, leaking: v.leaking };
    }
    return { cells: c, leaks: l };
  }, [data, period]);

  const sizeBands = data?.size_bands ?? [];
  const priceBands = data?.price_bands ?? [];
  const periods = data?.periods ?? Object.keys(PERIOD_LABEL);
  const tot = derive(total(cells));
  const empty = !loading && !error && data && tot.orders === 0;

  return (
    <main className="main">
      <div className="page-head">
        <div>
          <h1>Bet size × price</h1>
          <p>Each buy order sorted by how much was bet and at what price. See where a wallet makes its money and where it loses it.</p>
        </div>
      </div>

      <form className="bk-controls" onSubmit={(e) => { e.preventDefault(); set("wallet", draft.trim()); }}>
        <label className="bk-field">
          <span className="tile-label">Wallet</span>
          <input className="input" placeholder="0x… (empty: all wallets)" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Wallet address" />
        </label>
        <button className="btn btn-primary btn-sm" type="submit">Show</button>
        {isWallet && <button className="btn btn-secondary btn-sm" type="button" onClick={() => { setDraft(""); set("wallet", null); }}>All wallets</button>}
        {draft && !ADDR.test(draft.trim()) && <span className="small">An address is 0x followed by 40 characters.</span>}
      </form>

      <div className="bk-controls">
        <div className="tabs tabs-sm" role="group" aria-label="Period">
          {periods.map((p) => <button key={p} type="button" className="tab" aria-pressed={p === period} onClick={() => set("period", p === "30d" ? null : p)}>{PERIOD_LABEL[p] ?? p}</button>)}
        </div>
        <div className="tabs tabs-sm" role="group" aria-label="Colour by">
          {METRICS.filter((m) => !m.overallOnly || !isWallet).map((m) => (
            <button key={m.key} type="button" className="tab" aria-pressed={m.key === metric} onClick={() => set("metric", m.key === "pnl" ? null : m.key)}>{m.label}</button>
          ))}
        </div>
        <div className="tabs tabs-sm" role="group" aria-label="View">
          <button type="button" className="tab" aria-pressed={view === "grid"} onClick={() => set("view", null)}>Grid</button>
          <button type="button" className="tab" aria-pressed={view === "table"} onClick={() => set("view", "table")}>Table</button>
        </div>
      </div>

      {error && <div className="banner" role="alert">{(error as Error).message}</div>}
      {loading && <p className="muted">Loading…</p>}

      {data && !error && (
        <>
          <div className="bk-who">
            {isWallet ? <WalletLink wallet={wallet} /> : <span className="muted">All {count((data as { wallets: number }).wallets)} wallets with statistics</span>}
            <span className="small">{PERIOD_LABEL[period] ?? period} · orders placed in the period · PnL of the ones settled so far</span>
          </div>

          <div className="tiles">
            <Tile label="Buy orders" value={count(tot.orders)} sub={tot.open ? `${count(tot.open)} still open` : "all settled"} />
            <Tile label="Money in" value={compactUsd(tot.usd)} />
            <Tile label="Realized PnL" value={signedUsd(tot.pnl)} cls={tone(tot.pnl)} sub={tot.ret !== null ? `${signedPct(tot.ret)} on settled money` : undefined} />
            <Tile label="Win rate" value={pct(tot.winRate)} sub={tot.avgPrice !== null ? `average price ${cents(tot.avgPrice)}` : undefined} />
            <Tile label="Edge" value={signedCents(tot.edge)} cls={tone(tot.edge)} sub="win rate − average price" />
          </div>

          {empty ? <p className="muted">No buy orders in this period.</p> : (
            <>
              <Summary cells={cells} sizeBands={sizeBands} priceBands={priceBands} />
              {view === "grid"
                ? <Grid cells={cells} leaks={leaks} metric={metric} sizeBands={sizeBands} priceBands={priceBands} overall={!isWallet} />
                : <Table cells={cells} leaks={leaks} sizeBands={sizeBands} priceBands={priceBands} overall={!isWallet} />}
            </>
          )}
        </>
      )}
    </main>
  );
}

function Summary({ cells, sizeBands, priceBands }: { cells: BracketCells; sizeBands: string[]; priceBands: string[] }) {
  const sh = shares(cells, sizeBands, priceBands);
  const { best, leaks } = bestAndWorst(cells, sizeBands, priceBands);
  const n = total(cells)[ORDERS];
  const line = (r: (typeof best)[number]) => (
    <li key={r.key}>
      <span className="mono">{r.size}</span> at <span className="mono">{r.price}</span>: <span className={`mono ${tone(r.d.pnl)}`}>{signedUsd(r.d.pnl)}</span>
      <span className="small"> · {count(r.d.settled)} settled · win {pct(r.d.winRate, 0)} at {cents(r.d.avgPrice, 0)} · edge {signedCents(r.d.edge)}</span>
    </li>
  );
  return (
    <section className="card bk-summary">
      <p><strong>Of {count(n)} buy orders, by bet size:</strong> {sh.text(sh.bySize)}.</p>
      <p><strong>By price:</strong> {sh.text(sh.byPrice)}.</p>
      <div className="bk-lists">
        <div>
          <h3 className="tile-label">Makes its money in</h3>
          {best.length ? <ul>{best.map(line)}</ul> : <p className="small">No profitable cell with 5+ settled orders.</p>}
        </div>
        <div>
          <h3 className="tile-label">Loses money in (leaks)</h3>
          {leaks.length ? <ul>{leaks.map(line)}</ul> : <p className="small">No losing cell with 5+ settled orders.</p>}
        </div>
      </div>
    </section>
  );
}

interface GridProps {
  cells: BracketCells;
  leaks: Record<string, Leak>;
  sizeBands: string[];
  priceBands: string[];
  overall: boolean;
}

function Grid({ cells, leaks, metric, sizeBands, priceBands, overall }: GridProps & { metric: Metric }) {
  const [hover, setHover] = useState<string | null>(null);
  const all = total(cells)[ORDERS] || 1;
  const values = Object.entries(cells).map(([k, c]) => metricValue(metric, c, leaks[k]));
  const scale = scaleOf(metric, values);
  const rowTot = (s: number) => total(cells, (x) => x === s);
  const colTot = (p: number) => total(cells, (_, y) => y === p);

  const cell = (key: string, c: BracketCell | undefined, isTotal: boolean, leak?: Leak) => {
    if (!c || !c[ORDERS]) return <td key={key} className="bk-cell empty" aria-label="no orders">·</td>;
    const d = derive(c);
    const v = metricValue(metric, c, leak);
    return (
      <td key={key} className={`bk-cell${isTotal ? " total" : ""}`} style={isTotal ? undefined : { background: fill(metric, v, scale) }}
        tabIndex={0} onMouseEnter={() => setHover(key)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(key)} onBlur={() => setHover(null)}>
        <span className="bk-main mono">{primary(metric, d, leak)}</span>
        <span className="bk-sub mono">{pctTxt(d.orders / all)} · {d.winRate === null ? "open" : `win ${pct(d.winRate, 0)}`}</span>
        {hover === key && <Tip d={d} share={d.orders / all} leak={overall ? leak : undefined} />}
      </td>
    );
  };

  return (
    <section className="card bk-grid-card" aria-label="Orders by bet size and price">
      <div className="card-head">
        <h2>{METRICS.find((m) => m.key === metric)?.label} by bet size and price</h2>
        <Legend metric={metric} scale={scale} />
      </div>
      <div className="table-wrap">
        <table className="bk-grid">
          <thead>
            <tr>
              <th scope="col">Bet size ↓ · Price →</th>
              {priceBands.map((p) => <th key={p} scope="col" className="num">{p}</th>)}
              <th scope="col" className="num">All prices</th>
            </tr>
          </thead>
          <tbody>
            {sizeBands.map((s, si) => {
              const rt = rowTot(si);
              if (!rt[ORDERS]) return null;
              return (
                <tr key={s}>
                  <th scope="row" className="mono">{s}</th>
                  {priceBands.map((_, pi) => cell(`${si},${pi}`, cells[`${si},${pi}`], false, leaks[`${si},${pi}`]))}
                  {cell(`r${si}`, rt, true)}
                </tr>
              );
            })}
            <tr className="bk-total-row">
              <th scope="row">All sizes</th>
              {priceBands.map((_, pi) => cell(`c${pi}`, colTot(pi), true))}
              {cell("all", total(cells), true)}
            </tr>
          </tbody>
        </table>
      </div>
      <p className="small">Each cell: the coloured measure, then the share of all orders and the win rate. Hover or focus a cell for every number. Totals are not coloured.</p>
    </section>
  );
}

function Tip({ d, share, leak }: { d: Derived; share: number; leak?: Leak }) {
  return (
    <div className="bk-tip" role="tooltip">
      <dl>
        <dt>Orders</dt><dd className="mono">{count(d.orders)} ({pct(share)})</dd>
        <dt>Money in</dt><dd className="mono">{compactUsd(d.usd)}</dd>
        <dt>Realized PnL</dt><dd className={`mono ${tone(d.pnl)}`}>{d.settled ? signedUsd(d.pnl) : "—"}</dd>
        <dt>Return</dt><dd className="mono">{signedPct(d.ret)}</dd>
        <dt>Won / lost</dt><dd className="mono">{count(d.won)} / {count(d.lost)}</dd>
        <dt>Win rate</dt><dd className="mono">{pct(d.winRate)}</dd>
        <dt>Average price</dt><dd className="mono">{cents(d.avgPrice)}</dd>
        <dt>Edge</dt><dd className={`mono ${tone(d.edge)}`}>{signedCents(d.edge)}</dd>
        <dt>Still open</dt><dd className="mono">{count(d.open)}</dd>
        {leak && <><dt>Wallets losing here</dt><dd className="mono">{count(leak.leaking)} of {count(leak.wallets)}</dd></>}
      </dl>
    </div>
  );
}

function Legend({ metric, scale }: { metric: Metric; scale: number }) {
  const div = metric === "pnl" || metric === "edge";
  const fmt = (v: number) => (metric === "pnl" ? signedUsd(v) : metric === "edge" ? signedCents(v) : metric === "leaking" ? pct(v, 0) : metric === "usd" ? compactUsd(v) : count(Math.round(v)));
  const stops = div ? [-scale, -scale / 4, 0, scale / 4, scale] : [0, scale / 4, scale];
  return (
    <div className="bk-legend" aria-label="Colour scale">
      {stops.map((v, i) => (
        <span key={i} className="bk-legend-step">
          <span className="bk-swatch" style={{ background: v === 0 && !div ? "transparent" : fill(metric, v, scale) }} />
          <span className="small mono">{fmt(v)}</span>
        </span>
      ))}
    </div>
  );
}

function Table({ cells, leaks, sizeBands, priceBands, overall }: GridProps) {
  const all = total(cells)[ORDERS] || 1;
  const rows = Object.entries(cells).map(([k, c]) => {
    const [s, p] = k.split(",").map(Number);
    return { k, s, p, d: derive(c), leak: leaks[k] };
  }).sort((a, b) => a.s - b.s || a.p - b.p);
  return (
    <section className="card flush" aria-label="Orders by bet size and price, as a table">
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Bet size</th><th>Price</th><th className="num">Orders</th><th className="num">Share</th><th className="num">Money in</th>
              <th className="num">Realized PnL</th><th className="num">Return</th><th className="num">Win rate</th><th className="num">Avg price</th>
              <th className="num">Edge</th><th className="num">Open</th>{overall && <th className="num">Wallets losing</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ k, s, p, d, leak }) => (
              <tr key={k}>
                <td className="mono">{sizeBands[s]}</td><td className="mono">{priceBands[p]}</td>
                <td className="num mono">{count(d.orders)}</td><td className="num mono">{pct(d.orders / all)}</td>
                <td className="num mono">{compactUsd(d.usd)}</td>
                <td className={`num mono ${tone(d.pnl)}`}>{d.settled ? signedUsd(d.pnl) : "—"}</td>
                <td className="num mono">{signedPct(d.ret)}</td><td className="num mono">{pct(d.winRate)}</td>
                <td className="num mono">{cents(d.avgPrice)}</td><td className={`num mono ${tone(d.edge)}`}>{signedCents(d.edge)}</td>
                <td className="num mono">{count(d.open)}</td>
                {overall && <td className="num mono">{leak && leak.wallets ? `${pct(leak.leaking / leak.wallets, 0)} of ${count(leak.wallets)}` : "—"}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
