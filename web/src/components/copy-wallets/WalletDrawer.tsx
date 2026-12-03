// The wallet drawer of the Copy wallets page, in two tabs. Analysis: which list and why (copy score, hard rules, timeframes, every
// measure), and the wallet's orders by bet size x price as a grid, the best bands to copy, two ranked bar charts and a table; the
// M0112 model's view sits folded at the end. Wallet: the wallet's own page, live from Polymarket (WalletView.tsx).
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Grid } from "../../pages/Brackets";
import { profileUrl, useBrackets, useCandidate, useM0112Wallet } from "../../lib/api";
import { derive, METRICS, ORDERS, pctTxt, total, type Derived, type Metric } from "../../lib/brackets";
import { ago, cents, clock, compactUsd, count, pct, shortAddr, signedPct, signedUsd, tone } from "../../lib/format";
import { classWord, COMBO_LIMIT, daysWord, evidenceText, GATE_HELP, LIST_META, M0112_WORD, MEASURE_HELP, SCORE_HELP, Z_HELP, type ListKey } from "../../lib/lists";
import type { AllRank, BracketCells, BracketsWallet, Candidate, CandidateGate, RankMeasure } from "../../lib/types";
import { CopyButton, ExternalIcon } from "../ui";
import { WalletView } from "./WalletView";
import { Checklist } from "./CopyChecklist";
import { RuleRow } from "./WalletPanel";

const PERIODS: [string, string][] = [
  ["3d", "3 days"], ["7d", "7 days"], ["14d", "14 days"], ["30d", "30 days"], ["60d", "60 days"], ["90d", "90 days"], ["all", "All time"],
];
/** A band is ranked only with this many settled orders: fewer, and one lucky bet decides its return. */
export const MIN_RANKED = 20;
export type RankBy = "ret" | "pnl" | "winRate";
const RANK_BY: [RankBy, string][] = [["ret", "Return"], ["pnl", "Realized PnL"], ["winRate", "Win rate"]];
const MEASURE_OF: Record<RankBy, RankMeasure> = { ret: "ret", pnl: "pnl", winRate: "win" };
type PeriodRanks = NonNullable<BracketsWallet["ranks"]>[string];

/** "top 0.4%", "top 12%": a rank as the share of ranked wallets at or above it. */
const topShare = (r: AllRank) => {
  const f = r[0] / r[1];
  return `top ${f < 0.01 ? (f * 100).toFixed(1) : Math.max(1, Math.ceil(f * 100))}%`;
};
/** "3rd of 12,345 wallets" (exact) or "top 4% of 12,345 wallets". */
export const allRankText = (r: AllRank) => (r[2] ? `${ordinal(r[0])} of ${count(r[1])} wallets` : `${topShare(r)} of ${count(r[1])} wallets`);
/** Short form for a column: "#3", or "top 4%" below the exact top 1,000. */
const allRankShort = (r: AllRank) => (r[2] ? `#${count(r[0])}` : topShare(r));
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
  const [tab, setTab] = useState<"analysis" | "wallet">("analysis");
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
      <div className="drawer-tabs" role="tablist" aria-label="Wallet views">
        <button type="button" role="tab" className="drawer-tab" aria-selected={tab === "analysis"} onClick={() => setTab("analysis")}>Analysis</button>
        <button type="button" role="tab" className="drawer-tab" aria-selected={tab === "wallet"} onClick={() => setTab("wallet")}>Wallet</button>
      </div>
      <div className="drawer-body" role="tabpanel">
        {tab === "analysis" ? (
          <>
            {cand.isLoading && <p className="muted">Loading…</p>}
            <DataAsOf wallet={wallet} c={c} />
            {c?.combo_share != null && c.combo_share >= COMBO_LIMIT && (
              <div className="banner" role="note">
                Can't copy: {pct(c.combo_share, 0)} of its buy money in the last 30 days went into combo (parlay) markets. future.news can't copy
                combo markets, so those trades would be skipped and the copy would not match the wallet's results.
              </div>
            )}
            {c && <Verdict c={c} />}
            {cand.error && <p className="small">This wallet is on no copy list: no profit, too little evidence, or a copy score under 25.</p>}
            <Bands wallet={wallet} />
            {c && <SecondOpinion wallet={wallet} c={c} />}
          </>
        ) : <WalletView wallet={wallet} />}
      </div>
    </aside>
  );
}

/** A history this old has not been brought up to date yet (the catch-up of step 3 is still on its way to it). */
const STALE_S = 86_400;

/** How current the Analysis figures are: the time the wallet's history is complete to, and when the copy decision and
 *  the grid were last calculated from it. */
function DataAsOf({ wallet, c }: { wallet: string; c: Candidate | undefined }) {
  const b = useBrackets(wallet).data;
  const asOf = c?.as_of ?? b?.as_of ?? null;
  if (!asOf && !c?.calc_at && !b?.built_at) return null;
  const stale = asOf !== null && Date.now() / 1000 - asOf > STALE_S;
  return (
    <p className={`data-as-of small${stale ? " stale" : ""}`} aria-label="How current these figures are">
      <span title="Every trade, redeem and payout of this wallet up to this time is stored. Trades show up within about 10 minutes.">
        History to <strong className="mono">{clock(asOf)}</strong> ({ago(asOf)})
      </span>
      {c?.calc_at ? <span> · copy decision {ago(c.calc_at)}</span> : null}
      {b?.built_at ? <span> · grid {ago(b.built_at)}</span> : null}
      {stale && <span className="stale-note"> · not brought up to date yet: the catch-up reaches every wallet within a few days</span>}
    </p>
  );
}

function gateValue(g: CandidateGate): string {
  if (g.value === null || g.value === undefined) return "—";
  return g.id === "price95" ? pct(g.value, 0) : signedUsd(g.value);
}

/** The list and what to do; the score, the two hard rules, the five timeframes, and every measure with its points. */
function Verdict({ c }: { c: Candidate }) {
  const m = LIST_META[c.list];
  const p = c.profile;
  return (
    <section className={`verdict-card ${m.tone}`} aria-label="Copy decision">
      <div className="verdict-top">
        <ListBadge list={c.list} big />
        <span className="verdict-score" title={SCORE_HELP}>
          <span className="tile-label">Copy score</span>
          <span className="mono strong">{c.score.toFixed(0)}<span className="small"> / 50 to copy</span></span>
        </span>
      </div>
      <p className="verdict-action"><strong>{m.action}</strong></p>
      <ul className="rule-checks" aria-label="The two hard rules">
        {c.gates.map((g) => (
          <li key={g.id} className={g.passed ? "pass" : "fail"} title={GATE_HELP[g.id]}>
            <span className="mark" aria-label={g.passed ? "passes" : "fails"}>{g.passed ? "✓" : "✕"}</span>
            <span className="what">{g.label}<span className="rule">{g.rule}</span></span>
            <span className="val mono">{gateValue(g)}</span>
          </li>
        ))}
      </ul>
      {p?.pnl_w && (
        <div className="table-wrap">
          <table className="compact-table frames-table">
            <caption className="tile-label" title={MEASURE_HELP.pattern}>By timeframe</caption>
            <thead>
              <tr><th />{p.win_days.map((d, i) => <th key={i} className="num">{i === 4 ? "All time" : daysWord(d)}</th>)}</tr>
            </thead>
            <tbody>
              <tr><th scope="row">Realized PnL</th>{p.pnl_w.map((v, i) => <td key={i} className={`num mono ${tone(v ?? 0)}`}>{v === null ? "—" : signedUsd(v)}</td>)}</tr>
              <tr><th scope="row" title={MEASURE_HELP.vol}>PnL / Vol</th>{p.ret_w.map((v, i) => <td key={i} className={`num mono ${tone(v ?? 0)}`}>{signedPct(v)}</td>)}</tr>
              <tr><th scope="row" title={MEASURE_HELP.active}>Active days</th>{p.active_w.map((v, i) => <td key={i} className="num mono">{pct(v, 0)}</td>)}</tr>
            </tbody>
          </table>
        </div>
      )}
      <ul className="measure-list" aria-label="Every measure of the copy score">
        {c.measures.map((x) => (
          <li key={x.id} title={`${MEASURE_HELP[x.id]}\n\nPoints per class: ${x.classes.map((k) => `${classWord(x.id, k.class)} +${k.points.toFixed(0)}`).join(", ")}`}>
            <span className="what">{x.label}<span className="rule">{classWord(x.id, x.class)}</span></span>
            <span className="band-bar-track" aria-hidden="true"><span className="band-bar" style={{ width: `${x.max > 0 ? (x.points / x.max) * 100 : 0}%` }} /></span>
            <span className="val mono">+{x.points.toFixed(1)}<span className="small"> of {x.max.toFixed(0)}</span></span>
          </li>
        ))}
      </ul>
      <div className="mini-tiles">
        <Mini label="Evidence" value={evidenceText(c)} title={Z_HELP} />
        <Mini label="Win rate" value={pct(p?.win_rate ?? null, 0)} title={MEASURE_HELP.win_rate} />
        <Mini label="Longest losing run, 90d" value={p ? String(p.streak_max) : "—"} sub={p?.streak5 ? `5+ in a row ${p.streak5}×` : undefined} title={MEASURE_HELP.streak} />
        <Mini label="Max drawdown" value={p?.dd_bets == null ? "—" : `${p.dd_bets.toFixed(1)} bets`} sub={p ? signedUsd(-p.dd_usd) : undefined} title={MEASURE_HELP.dd} />
        <Mini label="Hedge share, 90d" value={pct(p?.hedge_90 ?? null, 0)} title={MEASURE_HELP.hedge} />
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
  const [rankBy, setRankBy] = useState<RankBy>("ret");
  const cells: BracketCells = useMemo(() => (data?.windows[period] ?? {}) as BracketCells, [data, period]);
  const sizeBands = data?.size_bands ?? [];
  const priceBands = data?.price_bands ?? [];
  const tot = derive(total(cells));
  const ranks: PeriodRanks = data?.ranks?.[period] ?? {};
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
          <BestBands cells={cells} sizeBands={sizeBands} priceBands={priceBands} rankBy={rankBy} setRankBy={setRankBy} all={ranks} />
          <div className="band-bars-pair">
            <BandBars title="By bet size" bands={sizeBands} cells={cells} axis={0} rankBy={rankBy} all={ranks} />
            <BandBars title="By price" bands={priceBands} cells={cells} axis={1} rankBy={rankBy} all={ranks} />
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

/** One bar per band: its share of orders (bar length), with the win rate, return and its rank beside it. */
function BandBars({ title, bands, cells, axis, rankBy, all: allRanks }: {
  title: string; bands: string[]; cells: BracketCells; axis: 0 | 1; rankBy: RankBy; all: PeriodRanks;
}) {
  const all = total(cells)[ORDERS] || 1;
  const rows = bands.map((label, i) => ({ label, i, d: derive(total(cells, (s, p) => (axis === 0 ? s : p) === i)) })).filter((r) => r.d.orders > 0);
  const vsAll = (i: number) => allRanks[axis === 0 ? `${i},*` : `*,${i}`]?.[MEASURE_OF[rankBy]];
  const max = Math.max(...rows.map((r) => r.d.orders), 1);
  const ranks = rankOf(rows.map((r) => r.d), rankBy);
  const by = RANK_BY.find((r) => r[0] === rankBy)![1].toLowerCase();
  const n = ranks.filter(Boolean).length;
  return (
    <figure className="band-bars ranked" aria-label={`${title}: share of orders, win rate, return and rank by ${by}`}>
      <figcaption className="tile-label">{title}</figcaption>
      <div className="band-bars-head small" aria-hidden="true"><span /><span>share of orders</span><span>won</span><span>return</span><span>rank</span><span>all wallets</span></div>
      {rows.map(({ label, d, i: band }, i) => (
        <div key={label} className={`band-bar-row${ranks[i] === 1 ? " top" : ""}`} title={`${label}: ${count(d.orders)} orders (${pctTxt(d.orders / all)}), ${count(d.won)} of ${count(d.settled)} settled won, realized PnL ${signedUsd(d.pnl)} on ${compactUsd(d.usd)} bet. ${ranks[i] ? `${ordinal(ranks[i]!)} of ${n} in ${by}` : `Not ranked: fewer than ${MIN_RANKED} settled orders`}${vsAll(band) ? `; among all wallets: ${allRankText(vsAll(band)!)}` : ""}`}>
          <span className="mono small band-bar-label">{label}</span>
          <span className="band-bar-track">
            <span className="band-bar" style={{ width: `${(d.orders / max) * 100}%` }} />
            <span className="mono band-bar-val">{pctTxt(d.orders / all)}</span>
          </span>
          <span className="mono small">{pct(d.winRate, 0)}</span>
          <span className={`mono small ${tone(d.ret)}`}>{signedPct(d.ret, 0)}</span>
          <span className="mono small rank">{ranks[i] ? ordinal(ranks[i]!) : "—"}</span>
          <span className="mono small rank-all">{vsAll(band) ? allRankShort(vsAll(band)!) : "—"}</span>
        </div>
      ))}
    </figure>
  );
}

export const ordinal = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th")}`;

const rankValue = (d: Derived, by: RankBy): number | null => (by === "ret" ? d.ret : by === "pnl" ? (d.settled ? d.pnl : null) : d.winRate);

/** Rank (1 = best) of each entry by the measure; null for one with fewer than MIN_RANKED settled orders. Ties share a rank. */
export function rankOf(ds: Derived[], by: RankBy): (number | null)[] {
  const vals = ds.map((d) => (d.settled >= MIN_RANKED ? rankValue(d, by) : null));
  return vals.map((v) => (v === null ? null : 1 + vals.filter((o) => o !== null && o > v).length));
}

/** The bet size x price bands ranked by the chosen measure: what to copy from this wallet, best first. */
function BestBands({ cells, sizeBands, priceBands, rankBy, setRankBy, all: allRanks }: {
  cells: BracketCells; sizeBands: string[]; priceBands: string[]; rankBy: RankBy; setRankBy: (r: RankBy) => void; all: PeriodRanks;
}) {
  const vsAll = (k: string) => allRanks[k]?.[MEASURE_OF[rankBy]];
  const all = Object.entries(cells).map(([k, c]) => ({ k, d: derive(c) })).filter((r) => r.d.orders > 0);
  const ranks = rankOf(all.map((r) => r.d), rankBy);
  const ranked = all.map((r, i) => ({ ...r, rank: ranks[i] })).filter((r) => r.rank !== null).sort((a, b) => a.rank! - b.rank!);
  const by = RANK_BY.find((r) => r[0] === rankBy)![1];
  const top = ranked.slice(0, 5);
  const best = top[0];
  const name = (k: string) => {
    const [s, p] = k.split(",").map(Number);
    return <><strong>{sizeBands[s]}</strong> bets at <strong>{priceBands[p]}</strong></>;
  };
  return (
    <section className="best-bands" aria-label={`Best bands to copy, ranked by ${by.toLowerCase()}`}>
      <div className="drawer-section-head">
        <span className="tile-label">Best to copy, ranked</span>
        <div className="tabs tabs-sm" role="group" aria-label="Rank by">
          {RANK_BY.map(([k, l]) => <button key={k} type="button" className="tab" aria-pressed={k === rankBy} onClick={() => setRankBy(k)}>{l}</button>)}
        </div>
      </div>
      {!best ? (
        <p className="small">No band has {MIN_RANKED}+ settled orders in this period, so none is ranked.</p>
      ) : (
        <>
          <p className="best-headline">
            <span className="rank-badge mono">Ranked 1st in {by.toLowerCase()}</span>
            {vsAll(best.k) && <span className="rank-badge all mono" title="Among every wallet with 20+ settled orders in this band and period">{allRankText(vsAll(best.k)!)}</span>}
            {" "}Copy its {name(best.k)}: return{" "}
            <strong className={`mono ${tone(best.d.ret)}`}>{signedPct(best.d.ret)}</strong>, realized PnL{" "}
            <strong className={`mono ${tone(best.d.pnl)}`}>{signedUsd(best.d.pnl)}</strong>, {count(best.d.won)} of {count(best.d.settled)} settled won ({pct(best.d.winRate, 0)}).
          </p>
          <ol className="best-list" aria-label={`Top ${top.length} by ${by.toLowerCase()}`}>
            <li className="best-head small" aria-hidden="true"><span>rank</span><span>band</span><span>return</span><span>PnL</span><span>won</span><span>all wallets</span></li>
            {top.map((r) => (
              <li key={r.k} className={r.rank === 1 ? "top" : ""} title={`${count(r.d.orders)} orders, ${compactUsd(r.d.usd)} bet; held to resolution: ${r.d.held ? `${pct(r.d.betWinRate, 0)} won at ${cents(r.d.betAvgPrice, 0)} average` : "none"}`}>
                <span className="mono rank">{ordinal(r.rank!)}</span>
                <span className="what">{name(r.k)}</span>
                <span className={`mono ${tone(r.d.ret)}`}>{signedPct(r.d.ret)}</span>
                <span className={`mono ${tone(r.d.pnl)}`}>{signedUsd(r.d.pnl)}</span>
                <span className="mono small">{pct(r.d.winRate, 0)} of {count(r.d.settled)}</span>
                <span className="mono small rank-all" title={vsAll(r.k) ? allRankText(vsAll(r.k)!) : "Not ranked among all wallets yet"}>{vsAll(r.k) ? allRankShort(vsAll(r.k)!) : "—"}</span>
              </li>
            ))}
          </ol>
          <p className="small muted">
            {ranked.length} of {all.length} bands ranked: a band needs {MIN_RANKED}+ settled orders in the period. "All wallets" ranks this wallet against every
            wallet with {MIN_RANKED}+ settled orders in the same band and period (exact in the top 1,000, as a top share below). The bar charts below rank each
            bet size and each price the same way.
          </p>
        </>
      )}
    </section>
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
