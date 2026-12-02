// The Bet size x price page: one wallet's buy orders (or all wallets') split by bet size and entry price, per period,
// with money in, realized PnL, trade and bet win rates and edge per cell. Shows where a wallet makes money and where it leaks it.
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Tile, WalletLink } from "../components/ui";
import { useBrackets, useBracketsOverall } from "../lib/api";
import { bestAndWorst, derive, fill, METRICS, metricValue, ORDERS, pctTxt, scaleOf, shares, total, VERDICT_HELP, VERDICT_LABEL, verdictFill, verdictShareFill, verdictShares, type Derived, type Metric } from "../lib/brackets";
import { cents, compactUsd, count, pct, signedCents, signedPct, signedUsd, tone } from "../lib/format";
import type { BracketCell, BracketCells, CellVerdict, Verdict, VerdictOverall, WindowVerdict } from "../lib/types";

const PERIOD_LABEL: Record<string, string> = { "1d": "1 day", "3d": "3 days", "7d": "7 days", "14d": "14 days", "30d": "30 days", "60d": "60 days", "90d": "90 days", all: "All time" };
const ADDR = /^0x[0-9a-fA-F]{40}$/;

type Leak = { wallets: number; leaking: number };

function primary(m: Metric, d: Derived, leak?: Leak): string {
  if (m === "pnl") return d.settled ? signedUsd(d.pnl) : "—";
  if (m === "edge") return signedCents(d.edge);
  if (m === "ret") return signedPct(d.ret);
  if (m === "orders") return count(d.orders);
  if (m === "usd") return compactUsd(d.usd);
  if (m === "verdict") return "—";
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
  const wv: WindowVerdict | undefined = data && "wallet" in data ? data.verdicts?.[period] : undefined;
  const ov: Record<string, VerdictOverall> | undefined = data && !("wallet" in data) ? data.verdicts?.[period] : undefined;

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
          <p>Each buy order sorted by how much was bet and at what price. See where a wallet makes its money and where it loses it. Money bet = dollars spent on buy orders; Return = realized PnL ÷ money bet on the orders settled so far.</p>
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
            <button key={m.key} type="button" className="tab" title={m.help} aria-pressed={m.key === metric} onClick={() => set("metric", m.key === "pnl" ? null : m.key)}>{m.label}</button>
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
            <Tile label="Money bet" value={compactUsd(tot.usd)} sub={`${compactUsd(tot.usd / Math.max(1, tot.orders))} per order on average`} />
            <Tile label="Realized PnL" value={signedUsd(tot.pnl)} cls={tone(tot.pnl)} sub={`${count(tot.settled)} settled orders`} />
            <Tile label="Return (PnL ÷ money bet)" value={signedPct(tot.ret)} cls={tone(tot.ret)} sub={tot.ret !== null ? `${(tot.ret).toFixed(2)} per $1 bet on settled orders` : undefined} />
            <Tile label="Bet win rate" value={pct(tot.betWinRate)}
              sub={`${count(tot.held)} held to resolution at ${cents(tot.betAvgPrice)} · trade win rate ${pct(tot.winRate, 0)}`} />
            <Tile label="Edge" value={signedCents(tot.edge)} cls={tone(tot.edge)} sub="bet win rate − price paid for those bets" />
          </div>

          {empty ? <p className="muted">No buy orders in this period.</p> : (
            <>
              <Summary cells={cells} sizeBands={sizeBands} priceBands={priceBands} />
              {isWallet && wv && <VerdictSummary wv={wv} sizeBands={sizeBands} priceBands={priceBands} />}
              {!isWallet && metric === "verdict" && !ov && <p className="small">Verdicts across all wallets are kept for All time, 90 days and 30 days. Pick one of those periods.</p>}
              {view === "grid"
                ? <Grid cells={cells} leaks={leaks} metric={metric} sizeBands={sizeBands} priceBands={priceBands} overall={!isWallet} wv={wv} ov={ov} />
                : <Table cells={cells} leaks={leaks} sizeBands={sizeBands} priceBands={priceBands} overall={!isWallet} wv={wv} ov={ov} />}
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
      <span className="small"> · {count(r.d.settled)} settled · bets won {pct(r.d.betWinRate, 0)} at {cents(r.d.betAvgPrice, 0)} · edge {signedCents(r.d.edge)}</span>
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

function VerdictSummary({ wv, sizeBands, priceBands }: { wv: WindowVerdict; sizeBands: string[]; priceBands: string[] }) {
  const band = (k: string) => {
    const [s, p] = k.split(",").map(Number);
    return `${sizeBands[s]} at ${priceBands[p]}`;
  };
  const suspects = Object.entries(wv.cells).filter(([, c]) => c.suspect).map(([k]) => band(k));
  const change = wv.kept_pnl - wv.pnl;
  return (
    <section className="card bk-summary" aria-label="Copy verdict">
      <p>
        <strong>Copy verdict:</strong> {count(wv.copy)} bands to copy at the full ratio, {count(wv.reduce)} at a reduced ratio,{" "}
        {count(wv.skip)} to skip, {count(wv.few)} with too few orders to judge.
      </p>
      <p>
        <strong>Leaving out the skip bands:</strong> realized PnL <span className={`mono ${tone(wv.pnl)}`}>{signedUsd(wv.pnl)}</span> →{" "}
        <span className={`mono ${tone(wv.kept_pnl)}`}>{signedUsd(wv.kept_pnl)}</span> ({signedUsd(change)}),
        and {compactUsd(wv.skip_usd)} of the {compactUsd(wv.usd)} it bet would not be copied.
      </p>
      {suspects.length > 0 && (
        <p className="bk-warn" role="note">⚠ Too good to be forecasting alone (edge of 30¢+ over 20+ bets): {suspects.join(", ")}. Check when it bets before copying these.</p>
      )}
    </section>
  );
}

export interface GridProps {
  cells: BracketCells;
  leaks: Record<string, Leak>;
  sizeBands: string[];
  priceBands: string[];
  overall: boolean;
  wv?: WindowVerdict;
  ov?: Record<string, VerdictOverall>;
}

function verdictText(cv: CellVerdict | undefined): string {
  return cv ? `${VERDICT_LABEL[cv.v]}${cv.suspect ? " ⚠" : ""}` : "—";
}

export function Grid({ cells, leaks, metric, sizeBands, priceBands, overall, wv, ov, compact = false }: GridProps & { metric: Metric; compact?: boolean }) {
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
    const cv = wv?.cells[key];
    const vo = ov?.[key];
    const vs = verdictShares(vo);
    const byVerdict = metric === "verdict" && !isTotal;
    const bg = isTotal ? undefined : byVerdict ? (overall ? verdictShareFill(vo) : verdictFill(cv?.v)) : fill(metric, v, scale);
    const main = byVerdict ? (overall ? (vs ? `skip ${pct(vs.skip, 0)}` : "—") : verdictText(cv)) : primary(metric, d, leak);
    const sub = byVerdict && overall && vs ? `copy ${pct(vs.copy, 0)} · ${count(vs.judged)} wallets`
      : `${pctTxt(d.orders / all)} · ${d.betWinRate !== null ? `win ${pct(d.betWinRate, 0)}` : d.winRate === null ? "open" : "win —"}${!compact && metric !== "ret" && d.ret !== null ? ` · ${signedPct(d.ret, 0)}` : ""}`;
    return (
      <td key={key} className={`bk-cell${isTotal ? " total" : ""}`} style={bg ? { background: bg } : undefined}
        tabIndex={0} onMouseEnter={() => setHover(key)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(key)} onBlur={() => setHover(null)}>
        <span className="bk-main mono">{main}</span>
        <span className="bk-sub mono">{sub}</span>
        {hover === key && <Tip d={d} share={d.orders / all} leak={overall ? leak : undefined} cv={isTotal ? undefined : cv} vo={isTotal ? undefined : vo} />}
      </td>
    );
  };

  return (
    <section className={compact ? "bk-grid-card compact" : "card bk-grid-card"} aria-label="Orders by bet size and price">
      <div className="card-head">
        {compact ? <h4 className="tile-label">{METRICS.find((m) => m.key === metric)?.label} by bet size and price</h4> : <h2>{METRICS.find((m) => m.key === metric)?.label} by bet size and price</h2>}
        {metric === "verdict" ? <VerdictLegend overall={overall} /> : <Legend metric={metric} scale={scale} />}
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
      <p className="small">Each cell: the coloured measure, then the share of all orders, the bet win rate (orders held to resolution){compact ? "" : " and the return (PnL ÷ money bet)"}. Hover or focus a cell for every number. Totals are not coloured.</p>
    </section>
  );
}

function Tip({ d, share, leak, cv, vo }: { d: Derived; share: number; leak?: Leak; cv?: CellVerdict; vo?: VerdictOverall }) {
  return (
    <div className="bk-tip" role="tooltip">
      <dl>
        {cv && <><dt>Copy verdict</dt><dd>{verdictText(cv)} <span className="small">({VERDICT_HELP[cv.v]}{cv.z !== null ? `; z ${cv.z.toFixed(1)}` : ""})</span></dd></>}
        {vo && <><dt>Wallets by verdict</dt><dd className="mono">copy {count(vo.copy)} · reduce {count(vo.reduce)} · skip {count(vo.skip)} · few {count(vo.few)}</dd></>}
        <dt>Orders</dt><dd className="mono">{count(d.orders)} ({pct(share)})</dd>
        <dt>Money bet</dt><dd className="mono">{compactUsd(d.usd)}</dd>
        <dt>Realized PnL</dt><dd className={`mono ${tone(d.pnl)}`}>{d.settled ? signedUsd(d.pnl) : "—"}</dd>
        <dt>Return (PnL ÷ money bet)</dt><dd className={`mono ${tone(d.ret)}`}>{signedPct(d.ret)}</dd>
        <dt>Trades won / lost</dt><dd className="mono">{count(d.won)} / {count(d.lost)} ({pct(d.winRate, 0)})</dd>
        <dt>Average price</dt><dd className="mono">{cents(d.avgPrice)}</dd>
        <dt>Held to resolution</dt><dd className="mono">{count(d.held)} at {cents(d.betAvgPrice)}</dd>
        <dt>Bet win rate</dt><dd className="mono">{pct(d.betWinRate)}</dd>
        <dt>Edge</dt><dd className={`mono ${tone(d.edge)}`}>{signedCents(d.edge)}</dd>
        <dt>Still open</dt><dd className="mono">{count(d.open)}</dd>
        {leak && <><dt>Wallets losing here</dt><dd className="mono">{count(leak.leaking)} of {count(leak.wallets)}</dd></>}
      </dl>
    </div>
  );
}

function VerdictLegend({ overall }: { overall: boolean }) {
  if (overall) return <Legend metric="leaking" scale={1} label="Share of wallets that skip the band" />;
  const vs: Verdict[] = ["copy", "reduce", "skip", "few"];
  return (
    <div className="bk-legend" aria-label="Verdicts">
      {vs.map((v) => (
        <span key={v} className="bk-legend-step" title={VERDICT_HELP[v]}>
          <span className={`bk-swatch${v === "few" ? " bk-swatch-empty" : ""}`} style={{ background: verdictFill(v) }} />
          <span className="small">{VERDICT_LABEL[v]}</span>
        </span>
      ))}
    </div>
  );
}

function Legend({ metric, scale, label }: { metric: Metric; scale: number; label?: string }) {
  const div = metric === "pnl" || metric === "edge" || metric === "ret";
  const fmt = (v: number) => (metric === "pnl" ? signedUsd(v) : metric === "ret" ? signedPct(v, 0) : metric === "edge" ? signedCents(v) : metric === "leaking" ? pct(v, 0) : metric === "usd" ? compactUsd(v) : count(Math.round(v)));
  const stops = div ? [-scale, -scale / 4, 0, scale / 4, scale] : [0, scale / 4, scale];
  return (
    <div className="bk-legend" aria-label={label ?? "Colour scale"}>
      {stops.map((v, i) => (
        <span key={i} className="bk-legend-step">
          <span className="bk-swatch" style={{ background: v === 0 && !div ? "transparent" : fill(metric, v, scale) }} />
          <span className="small mono">{fmt(v)}</span>
        </span>
      ))}
    </div>
  );
}

function Table({ cells, leaks, sizeBands, priceBands, overall, wv, ov }: GridProps) {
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
              <th>Bet size</th><th>Price</th><th className="num">Orders</th><th className="num">Share</th><th className="num">Money bet</th>
              <th className="num">Realized PnL</th><th className="num">Return</th><th className="num">Trade win rate</th><th className="num">Avg price</th>
              <th className="num">Held</th><th className="num">Bet win rate</th>
              <th className="num">Edge</th><th className="num">Open</th>{overall && <th className="num">Wallets losing</th>}
              <th>{overall ? "Wallets skipping / copying" : "Copy verdict"}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ k, s, p, d, leak }) => (
              <tr key={k}>
                <td className="mono">{sizeBands[s]}</td><td className="mono">{priceBands[p]}</td>
                <td className="num mono">{count(d.orders)}</td><td className="num mono">{pct(d.orders / all)}</td>
                <td className="num mono">{compactUsd(d.usd)}</td>
                <td className={`num mono ${tone(d.pnl)}`}>{d.settled ? signedUsd(d.pnl) : "—"}</td>
                <td className={`num mono ${tone(d.ret)}`}>{signedPct(d.ret)}</td><td className="num mono">{pct(d.winRate)}</td>
                <td className="num mono">{cents(d.avgPrice)}</td>
                <td className="num mono">{count(d.held)}</td><td className="num mono">{pct(d.betWinRate)}</td><td className={`num mono ${tone(d.edge)}`}>{signedCents(d.edge)}</td>
                <td className="num mono">{count(d.open)}</td>
                {overall && <td className="num mono">{leak && leak.wallets ? `${pct(leak.leaking / leak.wallets, 0)} of ${count(leak.wallets)}` : "—"}</td>}
                <td>{overall ? skipCopy(ov?.[k]) : verdictText(wv?.cells[k])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function skipCopy(o: VerdictOverall | undefined): string {
  const vs = verdictShares(o);
  return vs ? `${pct(vs.skip, 0)} / ${pct(vs.copy, 0)}` : "—";
}
