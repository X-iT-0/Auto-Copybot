// The wallet drawer of the Copy wallets page: which list and why (each check of the copy rule), the key numbers, and the
// wallet's orders by bet size x price as a grid, two bar charts and a table. The M0112 model's view sits folded at the end.
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Grid } from "../../pages/Brackets";
import { profileUrl, useBrackets, useCandidate, useM0112Wallet } from "../../lib/api";
import { derive, METRICS, ORDERS, pctTxt, total, type Derived, type Metric } from "../../lib/brackets";
import { ago, cents, compactUsd, count, pct, shortAddr, signedPct, signedUsd, tone } from "../../lib/format";
import { CHECK_HELP, evidenceText, LIST_META, M0112_WORD, SCORE_HELP, type ListKey } from "../../lib/lists";
import type { BracketCells, Candidate, CandidateCheck } from "../../lib/types";
import { CopyButton, ExternalIcon } from "../ui";
import { Checklist } from "./CopyChecklist";
import { RuleRow } from "./WalletPanel";

const PERIODS: [string, string][] = [["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["all", "All time"]];
const DRAWER_METRICS: Metric[] = ["pnl", "ret", "orders", "edge"];

export function ListBadge({ list, big = false }: { list: ListKey; big?: boolean }) {
  const m = LIST_META[list];
  return (
    <span className={`list-badge ${m.tone}${big ? " big" : ""}`} title={`${m.what} ${m.action}`}>
      <span className="list-icon" aria-hidden="true">{m.icon}</span>{m.label}
    </span>
  );
}

export function WalletDrawer({ wallet, position, onPrev, onNext, onClose }: {
  wallet: string; position: string | null; onPrev?: () => void; onNext?: () => void; onClose: () => void;
}) {
  const cand = useCandidate(wallet);
  const c = cand.data;
  const list: ListKey | null = c ? c.list : cand.error ? "none" : null;
  return (
    <aside id="wallet-drawer" className="wallet-drawer" aria-label={`Details for ${wallet}`}>
      <div className="panel-head">
        <div className="panel-title">
          <span className="wallet-cell">
            <a href={profileUrl(wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${wallet} on future.news`}>
              {shortAddr(wallet)}<ExternalIcon />
            </a>
            <CopyButton text={wallet} />
          </span>
          {list && <ListBadge list={list} />}
        </div>
        <div className="panel-nav">
          {position && <span className="small mono">{position}</span>}
          <button type="button" className="icon-btn" onClick={onPrev} disabled={!onPrev} aria-label="Previous wallet" title="Previous wallet (Up arrow)">↑</button>
          <button type="button" className="icon-btn" onClick={onNext} disabled={!onNext} aria-label="Next wallet" title="Next wallet (Down arrow)">↓</button>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close details" title="Close (Esc)">✕</button>
        </div>
      </div>
      <div className="drawer-body">
        {cand.isLoading && <p className="muted">Loading…</p>}
        {c && <Verdict c={c} />}
        {cand.error && <p className="small">This wallet is on no copy list: it lost money overall or shows no real edge.</p>}
        <Bands wallet={wallet} />
        {c && <SecondOpinion wallet={wallet} c={c} />}
      </div>
    </aside>
  );
}

function checkValue(x: CandidateCheck): string {
  if (x.value === null || x.value === undefined) return x.id === "pause" ? "no long pause" : "—";
  if (typeof x.value === "string") return x.value;
  if (x.id === "price95") return pct(x.value, 0);
  return signedUsd(x.value);
}

/** The list, what to do, and every check of the copy rule with its value. */
function Verdict({ c }: { c: Candidate }) {
  const m = LIST_META[c.list];
  return (
    <section className={`verdict-card ${m.tone}`} aria-label="Copy decision">
      <div className="verdict-top">
        <ListBadge list={c.list} big />
        <span className="verdict-score" title={SCORE_HELP}>
          <span className="tile-label">Rank score</span>
          <span className="mono strong">{c.score.toFixed(0)}<span className="small"> / 100</span></span>
        </span>
      </div>
      <p className="verdict-action"><strong>{m.action}</strong> {c.note && c.list !== "observe" ? c.note : ""}</p>
      <ul className="rule-checks" aria-label="The copy rule, check by check">
        {c.checks.map((x) => (
          <li key={x.id} className={x.passed ? "pass" : "fail"} title={CHECK_HELP[x.id]}>
            <span className="mark" aria-label={x.passed ? "passes" : "fails"}>{x.passed ? "✓" : "✕"}</span>
            <span className="what">{x.label}<span className="rule">{x.rule}</span></span>
            <span className="val mono">{checkValue(x)}</span>
          </li>
        ))}
      </ul>
      <div className="mini-tiles">
        <Mini label="Realized PnL, all" value={signedUsd(c.pnl)} cls={tone(c.pnl)} />
        <Mini label="PnL, 30 days" value={signedUsd(c.pnl_30)} cls={tone(c.pnl_30)} />
        <Mini label="Return" value={signedPct(c.roi)} cls={tone(c.roi)} title="Realized PnL ÷ money in its finished positions, whole history" />
        <Mini label="Evidence" value={evidenceText(c)} title={CHECK_HELP.evidence} />
        <Mini label="Days active of 30" value={c.active_30 == null ? "—" : `${c.active_30} / 30`} />
        <Mini label="Last buy" value={ago(c.last_buy)} sub={c.age_days != null ? `trading for ${Math.round(c.age_days)} days` : undefined} />
      </div>
    </section>
  );
}

function Mini({ label, value, sub, cls = "", title }: { label: string; value: string; sub?: string; cls?: string; title?: string }) {
  return (
    <div className="mini-tile" title={title}>
      <span className="tile-label">{label}</span>
      <span className={`mono strong ${cls}`}>{value}</span>
      {sub && <span className="small">{sub}</span>}
    </div>
  );
}

/** The wallet's orders by bet size and price: a sentence for its main band, the grid, a bar chart per axis and a table. */
function Bands({ wallet }: { wallet: string }) {
  const { data, isLoading, error } = useBrackets(wallet);
  const [period, setPeriod] = useState("30d");
  const [metric, setMetric] = useState<Metric>("pnl");
  const cells: BracketCells = useMemo(() => (data?.windows[period] ?? {}) as BracketCells, [data, period]);
  const sizeBands = data?.size_bands ?? [];
  const priceBands = data?.price_bands ?? [];
  const tot = derive(total(cells));
  return (
    <section className="drawer-section" aria-label="Orders by bet size and price">
      <div className="drawer-section-head">
        <h3>Orders by bet size × price</h3>
        <Link className="small" to={`/brackets?wallet=${wallet}&period=${period}`}>Open full page →</Link>
      </div>
      <div className="drawer-controls">
        <div className="tabs tabs-sm" role="group" aria-label="Period">
          {PERIODS.map(([k, l]) => <button key={k} type="button" className="tab" aria-pressed={k === period} onClick={() => setPeriod(k)}>{l}</button>)}
        </div>
        <div className="tabs tabs-sm" role="group" aria-label="Colour by">
          {DRAWER_METRICS.map((k) => {
            const m = METRICS.find((x) => x.key === k)!;
            return <button key={k} type="button" className="tab" title={m.help} aria-pressed={k === metric} onClick={() => setMetric(k)}>{m.label}</button>;
          })}
        </div>
      </div>
      {isLoading && <p className="muted">Loading…</p>}
      {error && <p className="small">{(error as Error).message}</p>}
      {data && (tot.orders === 0 ? <p className="small">No buy orders in this period.</p> : (
        <>
          <Headline cells={cells} sizeBands={sizeBands} priceBands={priceBands} tot={tot} />
          <Grid cells={cells} leaks={{}} metric={metric} sizeBands={sizeBands} priceBands={priceBands} overall={false} compact />
          <div className="band-bars-pair">
            <BandBars title="By bet size" bands={sizeBands} cells={cells} axis={0} />
            <BandBars title="By price" bands={priceBands} cells={cells} axis={1} />
          </div>
          <BandTable cells={cells} sizeBands={sizeBands} priceBands={priceBands} />
        </>
      ))}
    </section>
  );
}

/** "6,000 of 10,000 orders (60%) were $10–100 at 30–60¢; 5,400 of the settled ones won (90%); PnL $24k on $120k bet: return +20%." */
function Headline({ cells, sizeBands, priceBands, tot }: { cells: BracketCells; sizeBands: string[]; priceBands: string[]; tot: Derived }) {
  const top = Object.entries(cells).map(([k, c]) => ({ k, d: derive(c) })).sort((a, b) => b.d.orders - a.d.orders)[0];
  if (!top) return null;
  const [s, p] = top.k.split(",").map(Number);
  const d = top.d;
  return (
    <p className="headline">
      <strong className="mono">{count(d.orders)}</strong> of its {count(tot.orders)} orders (<strong className="mono">{pctTxt(d.orders / tot.orders)}</strong>) were{" "}
      <strong>{sizeBands[s]}</strong> bets at <strong>{priceBands[p]}</strong>.{" "}
      {d.settled > 0 ? (
        <>
          Of the {count(d.settled)} settled, <strong className="mono">{count(d.won)}</strong> won (<strong className="mono">{pct(d.winRate, 0)}</strong>).
          Realized PnL <strong className={`mono ${tone(d.pnl)}`}>{signedUsd(d.pnl)}</strong> on {compactUsd(d.usd)} bet: return{" "}
          <strong className={`mono ${tone(d.ret)}`}>{signedPct(d.ret)}</strong> ({d.ret == null ? "—" : `${d.ret >= 0 ? "+" : "−"}$${Math.abs(d.ret).toFixed(2)} per $1`}).
        </>
      ) : <>None settled yet.</>}
      {" "}Whole period: <span className={`mono ${tone(tot.pnl)}`}>{signedUsd(tot.pnl)}</span> on {compactUsd(tot.usd)} bet, return{" "}
      <span className={`mono ${tone(tot.ret)}`}>{signedPct(tot.ret)}</span>.
    </p>
  );
}

/** One bar per band: its share of orders (bar length), with the win rate and return beside it. */
function BandBars({ title, bands, cells, axis }: { title: string; bands: string[]; cells: BracketCells; axis: 0 | 1 }) {
  const all = total(cells)[ORDERS] || 1;
  const rows = bands.map((label, i) => ({ label, d: derive(total(cells, (s, p) => (axis === 0 ? s : p) === i)) })).filter((r) => r.d.orders > 0);
  const max = Math.max(...rows.map((r) => r.d.orders), 1);
  return (
    <figure className="band-bars" aria-label={`${title}: share of orders, win rate and return`}>
      <figcaption className="tile-label">{title}</figcaption>
      <div className="band-bars-head small" aria-hidden="true"><span /><span>share of orders</span><span>won</span><span>return</span></div>
      {rows.map(({ label, d }) => (
        <div key={label} className="band-bar-row" title={`${label}: ${count(d.orders)} orders (${pctTxt(d.orders / all)}), ${count(d.won)} of ${count(d.settled)} settled won, realized PnL ${signedUsd(d.pnl)} on ${compactUsd(d.usd)} bet`}>
          <span className="mono small band-bar-label">{label}</span>
          <span className="band-bar-track">
            <span className="band-bar" style={{ width: `${(d.orders / max) * 100}%` }} />
            <span className="mono band-bar-val">{pctTxt(d.orders / all)}</span>
          </span>
          <span className="mono small">{pct(d.winRate, 0)}</span>
          <span className={`mono small ${tone(d.ret)}`}>{signedPct(d.ret, 0)}</span>
        </div>
      ))}
    </figure>
  );
}

/** Every band with orders, most orders first. */
function BandTable({ cells, sizeBands, priceBands }: { cells: BracketCells; sizeBands: string[]; priceBands: string[] }) {
  const all = total(cells)[ORDERS] || 1;
  const rows = Object.entries(cells).map(([k, c]) => ({ k, d: derive(c) })).filter((r) => r.d.orders > 0).sort((a, b) => b.d.orders - a.d.orders);
  return (
    <details className="drawer-table">
      <summary className="tile-label">Every band as a table ({rows.length})</summary>
      <div className="table-wrap">
        <table className="compact-table">
          <thead>
            <tr>
              <th>Bet size</th><th>Price</th><th className="num">Orders</th><th className="num">Won / settled</th><th className="num">Win rate</th>
              <th className="num" title="Held to resolution: the share whose outcome won, and the average price paid">Won at resolution</th>
              <th className="num">Money bet</th><th className="num">Realized PnL</th><th className="num" title="Realized PnL ÷ money bet on settled orders">Return</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ k, d }) => {
              const [s, p] = k.split(",").map(Number);
              return (
                <tr key={k}>
                  <td className="mono">{sizeBands[s]}</td><td className="mono">{priceBands[p]}</td>
                  <td className="num mono">{count(d.orders)} <span className="small">{pctTxt(d.orders / all)}</span></td>
                  <td className="num mono">{count(d.won)} / {count(d.settled)}</td>
                  <td className="num mono">{pct(d.winRate, 0)}</td>
                  <td className="num mono">{d.held ? `${pct(d.betWinRate, 0)} at ${cents(d.betAvgPrice, 0)}` : "—"}</td>
                  <td className="num mono">{compactUsd(d.usd)}</td>
                  <td className={`num mono ${tone(d.pnl)}`}>{d.settled ? signedUsd(d.pnl) : "—"}</td>
                  <td className={`num mono ${tone(d.ret)}`}>{signedPct(d.ret)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** The M0112 model's view, folded: a second opinion, not part of the copy decision. */
function SecondOpinion({ wallet, c }: { wallet: string; c: Candidate }) {
  const [open, setOpen] = useState(false);
  const m = c.m0112;
  return (
    <details className="drawer-section folded" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <h3>Second opinion: M0112 model</h3>
        <span className="small">
          {m ? <>{M0112_WORD[m.status] ?? m.status}{m.chance != null ? ` · chance of profit ${m.chance.toFixed(0)}%` : ""}</> : "not scored by the model"}
        </span>
      </summary>
      {open && <M0112Detail wallet={wallet} />}
    </details>
  );
}

function M0112Detail({ wallet }: { wallet: string }) {
  const { data, error } = useM0112Wallet(wallet);
  if (error) return <p className="small">The model has not scored this wallet: it only scores wallets that are copyable at your bankroll settings.</p>;
  if (!data) return <p className="small muted">Loading…</p>;
  const hard = data.exclusions.filter((x) => x.hard !== false);
  return (
    <div className="check-group">
      <p className="small">
        The model predicts the chance that copying this wallet for 14 days ends in profit. It does not decide the lists: its exclusions did not pick out
        worse wallets in the walk-forward test, so it is shown for reference only.
      </p>
      <ul>{hard.map((x) => <RuleRow key={x.id} x={x} />)}</ul>
      <details className="replay">
        <summary className="tile-label">Copy replay · 33 checks</summary>
        <Checklist wallet={wallet} />
      </details>
    </div>
  );
}
