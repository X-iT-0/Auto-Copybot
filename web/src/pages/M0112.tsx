import { useCallback, useEffect } from "react";
import { useSearchParams } from "react-router-dom";
import { CopyButton, ExternalIcon } from "../components/ui";
import { profileUrl, useM0112, useM0112Model, useM0112Wallet } from "../lib/api";
import { PAGE_SIZE } from "../lib/filters";
import { ago, compactUsd, pct, shortAddr } from "../lib/format";
import type { M0112Metrics, M0112Row, M0112Status, M0112Style, M0112Wallet } from "../lib/types";
import { PanelIcon, Pager } from "./CopyTargets";

/** Plain-language names of the model's indicators (feature names in wallet_tracker/m0112.py). */
export const FEATURE_LABELS: Record<string, string> = {
  active_days: "Active days (buys), 30d", last_buy: "Hours since last buy", fills_per_day: "Fills per day", rebates: "Share of PnL from rebates",
  pairs: "Merges/splits, 90d", sample: "Finished positions, 30d", smallest: "Smallest copy ÷ minimum order", spread: "Bet size range (90th ÷ 10th)",
  skipped: "Buy dollars too small to copy", max_entry: "Highest average entry", above_70: "Buy dollars above 70¢", avg_entry: "Average entry price",
  edge: "Copy edge (win rate − entry − slippage)", win_rate: "Win rate 30d, lower bound", trend: "Win rate 10d − 30d", copy_pnl: "Copy PnL 30d ÷ bankroll",
  blocks: "10-day blocks in profit", streak30: "Longest losing streak, 30d", streak90: "Longest losing streak, 90d", streak_usd: "Worst streak loss ÷ bankroll",
  mdd: "Copy drawdown ÷ bankroll", capital: "Peak money tied up ÷ bankroll", recovery: "Copy PnL ÷ drawdown", hedging: "Hedged markets share",
  early_exit: "Sold before resolution share", partial_exit: "Partly sold share", size_cv: "Bet size variation", chasing: "Bet after loss ÷ after win",
  revenge: "Buys after a loss ÷ after a win", avg_down: "Averaged down share", all_in: "Largest ÷ median bet", lottery: "Buy dollars under 10¢",
  pace: "Day-to-day money variation", x1: "X1 hedged markets", x2: "X2 sold under 97¢ share", x3: "X3 buys at 95¢+ share", x4: "X4 longest streak on record",
  x5: "X5 copy drawdown", x6: "X6 days traded of 30", x4_n4: "Streaks of 4+, 90d", x4_per100: "Streaks of 3+ per 100", own_return30: "Wallet's own return, 30d",
  slope30: "Daily PnL slope, 30d", r2_30: "Steadiness of the climb (R²)", slope_change: "Slope 10d − 30d", trades_day: "Buys per day",
  log_n: "Copy ratio (log)", headroom: "Room above the minimum order", size_z: "Bet size now vs its normal", entry_z: "Entry price now vs its normal",
  wr_shift: "Win rate 10d − 90d", pace_ratio: "Pace now ÷ its normal",
  copy_return30: "Copy return per dollar, 30d", edge90: "Edge after slippage, 90d", loss_to_win: "Wins one loss wipes out",
  worst_vs_profit: "Worst single loss ÷ 90d profit", style_entry: "Average entry (style)",
};

export const STYLE_LABELS: Record<string, string> = {
  low: "Low-price trader (buys mostly under 45¢)",
  mid: "Mid-price trader (buys mostly at 45–70¢)",
  high: "High-price trader (buys mostly at 70¢+)",
};
const STYLE_SHORT: Record<string, string> = { low: "Under 45¢", mid: "45–70¢", high: "70¢+" };
const label = (k: string) => FEATURE_LABELS[k] ?? k;

const STATUS: Record<M0112Status, { text: string; cls: string; title: string }> = {
  target: { text: "Copy", cls: "ok", title: "Passes every exclusion, copyable at your bankroll, safety at or above the threshold" },
  watch: { text: "Watch", cls: "mid", title: "Passes every exclusion, but the safety factor is under the threshold" },
  excluded: { text: "Excluded", cls: "bad", title: "Fails a hard exclusion" },
  too_big: { text: "Too big", cls: "bad", title: "Its open positions don't fit your bankroll at a ratio that still clears the minimum order" },
  thin: { text: "Thin", cls: "mid", title: "Fewer than 10 finished positions in 30 days: too little to judge" },
  unscored: { text: "No model", cls: "mid", title: "No model trained yet" },
};

const SHOW = [
  { value: "targets", label: "Copy (safe, no exclusion)" },
  { value: "passing", label: "Not excluded" },
  { value: "all", label: "Every scored wallet" },
];

type Col = { key: string; label: string; title: string; cell: (r: M0112Row) => React.ReactNode; className?: (r: M0112Row) => string };
const signed = (x: number | null) => (x === null ? "" : x > 0 ? "profit" : x < 0 ? "loss" : "");
const COLUMNS: Col[] = [
  { key: "safety", label: "Safety", title: "Chance the next 14 days of copying are safe (copy PnL ≥ 0, drawdown ≤ 10% of bankroll, no 5-loss streak), from the learned weights",
    cell: (r) => (r.safety === null ? "—" : <span className="stack">{r.safety.toFixed(0)}<span className="sub">{r.top_pct === null ? "" : `top ${fmtTop(r.top_pct)}`}</span></span>),
    className: () => "strong" },
  { key: "n", label: "Ratio", title: "Copy ratio 1:n: as close to 1:1 as your bankroll allows (range underneath)",
    cell: (r) => <span className="stack">1:{fmtN(r.n)}<span className="sub">max 1:{r.n_max === null ? "—" : fmtN(r.n_max)}</span></span> },
  { key: "copy_pnl", label: "Copy PnL 30d", title: "Your simulated PnL at this wallet's ratio, last 30 days", cell: (r) => compactUsd(r.copy_pnl30, { signed: true }), className: (r) => signed(r.copy_pnl30) },
  { key: "slope", label: "Slope", title: "Daily PnL slope: straight-line fit of your cumulative copy PnL over 30 days, $ per day", cell: (r) => (r.slope30 === null ? "—" : `${compactUsd(r.slope30, { signed: true })}/d`), className: (r) => signed(r.slope30) },
  { key: "r2", label: "R²", title: "How straight the climb is: 1 = a steady line, 0 = noise", cell: (r) => (r.r2_30 === null ? "—" : r.r2_30.toFixed(2)) },
  { key: "copy_mdd", label: "Copy DD", title: "Max drawdown of the simulated copy, 30 days", cell: (r) => compactUsd(r.copy_mdd30) },
  { key: "trades_day", label: "Buys/day", title: "Buys per day, 30 days", cell: (r) => (r.trades_day === null ? "—" : r.trades_day.toFixed(1)) },
  { key: "active_days", label: "Days", title: "Days traded of the last 30", cell: (r) => (r.active_days === null ? "—" : `${r.active_days}/30`) },
  { key: "streak", label: "Streak", title: "Longest losing streak on record", cell: (r) => r.max_streak ?? "—" },
  { key: "own_pnl", label: "Wallet PnL 30d", title: "The wallet's own PnL on positions entered in the last 30 days", cell: (r) => compactUsd(r.own_pnl30, { signed: true }) },
  { key: "last_buy", label: "Last buy", title: "Latest buy", cell: (r) => ago(r.last_buy), className: () => "muted" },
];

/** "Copy" in the rank tab: the top share of every scored wallet's safety factor */
export const TOPS = [1, 5, 10, 20];

function fmtTop(p: number) {
  return p < 10 ? `${p.toFixed(1)}%` : `${Math.round(p)}%`;
}

function fmtN(n: number) {
  return n >= 100 ? Math.round(n).toLocaleString() : n >= 10 ? n.toFixed(0) : String(Math.round(n * 10) / 10);
}

export default function M0112() {
  const [params, setParams] = useSearchParams();
  const update = useCallback(
    (changes: Record<string, string | null>) =>
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(changes)) {
          if (v === null || v === "") next.delete(k);
          else next.set(k, v);
        }
        if (!("page" in changes)) next.delete("page");
        return next;
      }, { replace: true }),
    [setParams],
  );
  const view = params.get("view") === "model" ? "model" : params.get("view") === "rank" ? "rank" : "threshold";
  const top = TOPS.find((x) => String(x) === params.get("top")) ?? 10;
  const show = SHOW.find((s) => s.value === params.get("show")) ?? SHOW[0];
  const sort = params.get("sort") ?? "safety";
  const desc = params.get("desc") !== "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const query = new URLSearchParams({
    show: show.value, sort, desc: String(desc), limit: String(PAGE_SIZE), offset: String((page - 1) * PAGE_SIZE), ...(view === "rank" ? { top: String(top) } : {}),
  }).toString();
  const { data, isLoading, isFetching, error } = useM0112(query);
  const model = useM0112Model();
  const open = view !== "model" ? params.get("w") : null;
  const rows = data?.rows ?? [];
  const select = useCallback((w: string | null) => update({ w, page: params.get("page") }), [update, params]);
  const at = rows.findIndex((r) => r.wallet === open);
  const step = useCallback((d: number) => {
    const i = rows.findIndex((r) => r.wallet === open);
    if (i >= 0 && rows[i + d]) select(rows[i + d].wallet);
  }, [rows, open, select]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest?.("input,textarea,select")) return;
      if (e.key === "Escape") select(null);
      else if (e.key === "ArrowDown") { e.preventDefault(); step(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, select, step]);

  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const sortBy = (key: string) => update(sort === key ? { sort: key, desc: desc ? "0" : null } : { sort: key, desc: null });
  const counts = data?.counts ?? {};
  const scored = Object.values(counts).reduce((a, b) => a + (b ?? 0), 0);

  return (
    <main className={`main${open ? " wide" : ""}`}>
      <div className="page-head">
        <div>
          <h1>COPY-M0112</h1>
          <p>
            Hard exclusions first (hedging, closing early, buying at 95¢+, losing streaks, drawdown, inactivity), then a copy ratio per wallet as close to 1:1 as your
            bankroll allows, then a safety factor whose weights are learned from every tracked wallet's past.
          </p>
        </div>
        <div className="tabs" role="tablist" aria-label="View">
          <button type="button" role="tab" aria-selected={view === "threshold"} className="tab" onClick={() => update({ view: null })}
            title="Copy when the safety factor reaches the threshold: a fixed chance of a safe fortnight">Threshold {data?.threshold ?? 30}</button>
          <button type="button" role="tab" aria-selected={view === "rank"} className="tab" onClick={() => update({ view: "rank" })}
            title="Copy the best-ranked wallets: the top share of every scored wallet's safety factor">Rank (top {top}%)</button>
          <button type="button" role="tab" aria-selected={view === "model"} className="tab" onClick={() => update({ view: "model", w: null })}>Model</button>
        </div>
      </div>

      {view === "model" ? <ModelView /> : (
        <div className={`explorer${open ? " with-panel" : ""}`}>
          <aside className="filters" aria-label="View">
            <section className="filter-box pad">
              <h2 className="box-title">Show</h2>
              <div className="radio-list" role="radiogroup" aria-label="Show">
                {SHOW.map((s) => (
                  <label key={s.value} className="check">
                    <input type="radio" name="show" checked={show.value === s.value} onChange={() => update({ show: s.value === "targets" ? null : s.value })} />
                    <span className="box round" aria-hidden="true" />
                    {s.label}
                  </label>
                ))}
              </div>
            </section>
            {view === "rank" && (
              <section className="filter-box pad">
                <h2 className="box-title">Copy the top</h2>
                <div className="radio-list" role="radiogroup" aria-label="Copy the top">
                  {TOPS.map((x) => (
                    <label key={x} className="check">
                      <input type="radio" name="top" checked={top === x} onChange={() => update({ top: x === 10 ? null : String(x) })} />
                      <span className="box round" aria-hidden="true" />
                      {x}% of scored wallets
                    </label>
                  ))}
                </div>
                {data?.cutoff != null && <p className="small muted">= safety factor {data.cutoff.toFixed(1)} or more today, among {data.scored.toLocaleString()} scored wallets. The cut moves as wallets are rescored.</p>}
              </section>
            )}
            {data && (
              <section className="filter-box pad">
                <h2 className="box-title">Scored wallets</h2>
                <ul className="tally">
                  {(Object.keys(STATUS) as M0112Status[]).filter((s) => counts[s]).map((s) => (
                    <li key={s}><span className={`badge ${STATUS[s].cls}`} title={statusTitle(s, data)}>{STATUS[s].text}</span><span className="mono">{(counts[s] ?? 0).toLocaleString()}</span></li>
                  ))}
                </ul>
              </section>
            )}
            <JobCard />
          </aside>

          <section className="card flush results" aria-labelledby="m-title" aria-busy={isFetching}>
            <div className="results-head">
              <h2 id="m-title" className="results-count">
                <span className="mono">{data ? data.total.toLocaleString() : "…"}</span> {show.value === "targets" ? "to copy" : "wallets"}
                {data && (
                  <span className="small">
                    {" "}· {scored.toLocaleString()} scored ·{" "}
                    {view === "rank" ? `copy the top ${top}% (safety ≥ ${data.cutoff?.toFixed(1) ?? "—"})` : `copy at safety ≥ ${data.threshold}`}
                  </span>
                )}
              </h2>
              <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
            </div>
            {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load COPY-M0112: {(error as Error).message}</div>}
            <div className={`table-wrap${isFetching && !isLoading ? " stale" : ""}`}>
              <table>
                <thead>
                  <tr>
                    <th className="sticky-col c1"><span className="sr-only">Details</span></th>
                    <th className="sticky-col c2">Wallet</th>
                    <th>Status</th>
                    {COLUMNS.map((c) => (
                      <th key={c.key} className="num" title={c.title} aria-sort={sort === c.key ? (desc ? "descending" : "ascending") : undefined}>
                        <button type="button" onClick={() => sortBy(c.key)}>
                          {c.label}<span className="sort-arrow" aria-hidden="true">{sort === c.key ? (desc ? "↓" : "↑") : ""}</span>
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const isOpen = open === r.wallet;
                    return (
                      <tr key={r.wallet} className={`expandable${isOpen ? " open" : ""}`} aria-selected={isOpen} onClick={(e) => {
                        if ((e.target as HTMLElement).closest("a,button:not(.row-toggle)")) return;
                        select(isOpen ? null : r.wallet);
                      }}>
                        <td className="toggle-cell sticky-col c1">
                          <button type="button" className="icon-btn row-toggle" aria-pressed={isOpen} aria-controls="check-panel" aria-label={`${isOpen ? "Hide" : "Show"} details for ${r.wallet}`}>
                            <PanelIcon />
                          </button>
                        </td>
                        <td className="sticky-col c2">
                          <span className="wallet-cell">
                            <a href={profileUrl(r.wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${r.wallet} on future.news`}>
                              {shortAddr(r.wallet)}<ExternalIcon />
                            </a>
                            <CopyButton text={r.wallet} />
                          </span>
                        </td>
                        <td><StatusBadge row={r} page={data} /></td>
                        {COLUMNS.map((c) => <td key={c.key} className={`num mono ${c.className?.(r) ?? ""}`}>{c.cell(r)}</td>)}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {isLoading && <div className="table-empty">Loading…</div>}
              {!isLoading && !error && rows.length === 0 && (
                <div className="table-empty">
                  {scored === 0
                    ? "No wallet scored yet. The COPY-M0112 job loads each candidate's history first; results appear as it goes."
                    : show.value === "targets"
                      ? "No wallet clears every exclusion with a safety factor at the threshold yet. \"Not excluded\" shows the nearest ones."
                      : "No wallet matches."}
                </div>
              )}
            </div>
            <div className="table-foot">
              <span>Copy numbers use each wallet's own ratio, your minimum order, slippage and bankroll (set on Copy targets). Status order: excluded, too big, thin, then copy or watch.</span>
              <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
            </div>
          </section>

          {open && (
            <WalletPanel
              wallet={open}
              row={rows[at]}
              position={at >= 0 ? `${at + 1} of ${rows.length}` : null}
              onPrev={at > 0 ? () => step(-1) : undefined}
              onNext={at >= 0 && at < rows.length - 1 ? () => step(1) : undefined}
              onClose={() => select(null)}
            />
          )}
        </div>
      )}
      {model.data && !model.data.job_running && (
        <p className="small fail-text" role="status">The COPY-M0112 job isn't running, so scores are not being refreshed. Start it with: python -m wallet_tracker m0112</p>
      )}
    </main>
  );
}

function statusTitle(s: M0112Status, page?: { top: number | null; threshold: number } | null) {
  if (page?.top != null && s === "target") return `Passes every exclusion, copyable at your bankroll, and ranks in the top ${page.top}% of safety factors`;
  if (page?.top != null && s === "watch") return `Passes every exclusion, but ranks below the top ${page.top}%`;
  if (page && s === "target") return `Passes every exclusion, copyable at your bankroll, safety factor ${page.threshold} or more`;
  return STATUS[s].title;
}

function StatusBadge({ row, page }: { row: { status: M0112Status; excluded?: string[] }; page?: { top: number | null; threshold: number } | null }) {
  const s = STATUS[row.status];
  const why = row.excluded?.length ? ` (${row.excluded.join(", ")})` : "";
  return <span className={`badge ${s.cls}`} title={statusTitle(row.status, page) + why}>{s.text}{why}</span>;
}

function JobCard() {
  const { data } = useM0112Model();
  const j = data?.job;
  const m = data?.model;
  if (!data) return null;
  const wf = m ? m.walk_forward[m.method] : null;
  return (
    <section className="filter-box pad small" aria-label="Model status">
      <h2 className="box-title">Model</h2>
      {m ? (
        <p>
          v{m.version}, trained {ago(m.trained_at)} on {m.rows.toLocaleString()} snapshots over {m.dates} weeks. Weights: {m.method === "corr" ? "correlation" : "ridge regression"}.
          {wf?.auc != null && <> Tested on unseen weeks: AUC {wf.auc.toFixed(2)}{wf.at_threshold.safe_rate != null && <>, {pct(wf.at_threshold.safe_rate, 0)} of wallets scored ≥ {data.threshold} were safe ({wf.at_threshold.n.toLocaleString()})</>}.</>}
        </p>
      ) : (
        <p>Not trained yet: needs 500 snapshots whose next three weeks are known{j ? ` (${j.labelled.toLocaleString()} so far)` : ""}.</p>
      )}
      {j && (
        <p className="muted">
          History loaded for {j.active_loaded.toLocaleString()} of {j.active.toLocaleString()} candidates (+{j.idle_loaded.toLocaleString()} stopped wallets for training) · {j.per_min}/min · {j.snapshots.toLocaleString()} snapshots
        </p>
      )}
    </section>
  );
}

function WalletPanel({ wallet, row, position, onPrev, onNext, onClose }: {
  wallet: string; row?: M0112Row; position: string | null; onPrev?: () => void; onNext?: () => void; onClose: () => void;
}) {
  const { data, isLoading, error } = useM0112Wallet(wallet);
  return (
    <aside id="check-panel" className="check-panel" aria-label={`Details for ${wallet}`}>
      <div className="panel-head">
        <div className="panel-title">
          <span className="wallet-cell">
            <a href={profileUrl(wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${wallet} on future.news`}>
              {shortAddr(wallet)}<ExternalIcon />
            </a>
            <CopyButton text={wallet} />
          </span>
          {(row ?? data) && <StatusBadge row={row ?? { status: data!.status }} />}
        </div>
        <div className="panel-nav">
          {position && <span className="small mono">{position}</span>}
          <button type="button" className="icon-btn" onClick={onPrev} disabled={!onPrev} aria-label="Previous wallet" title="Previous wallet (Up arrow)">↑</button>
          <button type="button" className="icon-btn" onClick={onNext} disabled={!onNext} aria-label="Next wallet" title="Next wallet (Down arrow)">↓</button>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close details" title="Close (Esc)">✕</button>
        </div>
      </div>
      {isLoading && <div className="checklist muted">Loading…</div>}
      {error && <div className="checklist loss">Couldn't load: {(error as Error).message}</div>}
      {data && (
        <div className="checklist">
          <div className="safety-head">
            <span className="safety-num mono">{data.safety === null ? "—" : data.safety.toFixed(0)}</span>
            <span className="small">safety factor of 100 · scored {ago(data.scored_at)}{data.model_version ? ` · model v${data.model_version}` : ""}</span>
          </div>
          <section className="check-group">
            <h3>Hard exclusions</h3>
            <ul>
              {data.exclusions.map((x) => (
                <li key={x.id} className={x.passed === true ? "pass" : x.passed === false ? "fail" : "na"}>
                  <span className="mark" aria-label={x.passed === true ? "pass" : x.passed === false ? "fail" : "not enough data"}>{x.passed === true ? "✓" : x.passed === false ? "✕" : "–"}</span>
                  <span className="what">{x.id} · {x.label}<span className="rule">{x.rule}</span></span>
                  <span className="val mono">{x.shown}</span>
                </li>
              ))}
            </ul>
          </section>
          <section className="check-group">
            <h3>Copy ratio</h3>
            <p className="small">
              1:{fmtN(data.ratio.n)}: the wallet's peak open money in 90 days was {compactUsd(data.ratio.exposure)}, so a 1:{fmtN(data.ratio.n_min)} copy fits your bankroll.
              {data.ratio.n_max !== null ? ` Its 10th-percentile bet is ${compactUsd(data.ratio.p10)}, so ratios up to 1:${fmtN(data.ratio.n_max)} still clear your minimum order.` : " Not enough bets to size it."}
              {!data.ratio.copyable && <strong className="fail-text"> Those don't overlap: not copyable at your bankroll.</strong>}
            </p>
          </section>
          {data.contributions.length > 0 && <Breakdown data={data} />}
          <p className="small muted">
            {data.sample} finished positions in 30 days. Win rate {pct(data.summary.win_rate30 ?? null)}, average entry {data.summary.avg_entry != null ? `${(data.summary.avg_entry * 100).toFixed(0)}¢` : "—"}.
          </p>
        </div>
      )}
    </aside>
  );
}

/** How the safety factor is built: the average wallet's safety, then every weighted indicator's push, adding up to this wallet's. */
function Breakdown({ data }: { data: M0112Wallet }) {
  const cs = data.contributions;
  const maxEffect = Math.max(0.01, ...cs.map((c) => Math.abs(c.effect)));
  const up = cs.filter((c) => c.effect > 0).reduce((a, c) => a + c.effect, 0);
  const down = cs.filter((c) => c.effect < 0).reduce((a, c) => a + c.effect, 0);
  return (
    <section className="check-group" aria-label="How the safety factor is built">
      <h3>How the safety factor is built</h3>
      {data.style && (
        <p className="small">
          Judged as a <strong>{STYLE_LABELS[data.style].toLowerCase()}</strong>: the weights below were learned from wallets of this style, so the
          same number can count differently than it would for another style.
        </p>
      )}
      <p className="small">
        Each indicator pushes the score by its weight × how far this wallet is from the average wallet (in standard deviations). The pushes add up,
        then convert to 0–100. Total: <span className="profit mono">+{up.toFixed(2)}</span> safer, <span className="loss mono">−{Math.abs(down).toFixed(2)}</span> riskier.
      </p>
      <div className="bd-row bd-end">
        <span>Average {data.style ? "wallet of this style" : "wallet"}</span><span className="mono">{data.baseline == null ? "—" : data.baseline.toFixed(0)}</span>
      </div>
      <ul className="effects breakdown">
        {cs.map((c) => (
          <li key={c.name} title={`${label(c.name)}
this wallet ${fmtVal(c.value)} · average ${c.average == null ? "—" : fmtVal(c.average)}
weight ${c.weight == null ? "—" : sgn(c.weight)} × ${c.z == null ? "—" : c.z.toFixed(2)} sd = ${sgn(c.effect)}`}>
            <span className="what">{label(c.name)}
              <span className="rule mono">{fmtVal(c.value)} vs avg {c.average == null ? "—" : fmtVal(c.average)} · weight {c.weight == null ? "—" : sgn(c.weight)}</span>
            </span>
            <span className="effect-bar" aria-hidden="true">
              <span className={c.effect >= 0 ? "pos" : "neg"} style={{ width: `${(Math.abs(c.effect) / maxEffect) * 50}%` }} />
            </span>
            <span className={`val mono ${c.effect >= 0 ? "profit" : "loss"}`}>{sgn(c.effect).replace(/(\.\d\d)\d$/, "$1")}</span>
          </li>
        ))}
      </ul>
      <div className="bd-row bd-end">
        <span>This wallet</span><span className="mono strong">{data.safety == null ? "—" : data.safety.toFixed(0)}</span>
      </div>
    </section>
  );
}

function fmtVal(v: number | null) {
  if (v === null || v === undefined) return "no data";
  const a = Math.abs(v);
  return a >= 100 ? Math.round(v).toLocaleString() : a >= 1 ? v.toFixed(2) : v.toFixed(3);
}

function ModelView() {
  const { data, error, isLoading } = useM0112Model();
  if (isLoading) return <p className="muted">Loading…</p>;
  if (error) return <div className="banner" role="alert">Couldn't load the model: {(error as Error).message}</div>;
  const m = data?.model;
  if (!m) return <section className="card"><JobCardInline /></section>;
  const chosen = m.method;
  const styles = (["low", "mid", "high"] as M0112Style[]).filter((s) => m.groups?.[s]);
  const idx = new Map(m.features.map((f, i) => [f.name, i]));
  const feats = [...m.features].sort((a, b) => Math.abs(b.w_corr) - Math.abs(a.w_corr));
  return (
    <div className="model-view">
      <section className="card">
        <h2>Model v{m.version}</h2>
        <p className="small">
          Trained {ago(m.trained_at)} on {m.rows.toLocaleString()} weekly snapshots ({m.dates} weeks) with bankroll {compactUsd(m.settings.bankroll)}, {compactUsd(m.settings.min_order)} minimum,
          {" "}{(m.settings.slippage * 100).toFixed(0)}¢ slippage. {pct(m.base_rate, 0)} of snapshots were followed by a safe fortnight (copy profit ≥ 2% of the money put in, drawdown ≤ 10% of bankroll, no 5-loss streak).
          In use: <strong>correlation weights per trading style</strong>. Every stable indicator keeps a weight, so each wallet's factor is a readable sum; each style's
          weights are its own correlations, pulled toward the all-wallet ones while the style has few snapshots. The other two are shown for comparison.
        </p>
        <div className="metric-grid">
          <MetricBox threshold={data!.threshold} title="Correlation weights per style" m={m.walk_forward.corr} chosen={chosen === "corr"} />
          {m.walk_forward.global !== undefined && <MetricBox threshold={data!.threshold} title="One set of weights for all" m={m.walk_forward.global ?? null} chosen={false} />}
          <MetricBox threshold={data!.threshold} title="Ridge regression" m={m.walk_forward.ridge} chosen={chosen === "ridge"} />
        </div>
        {m.walk_forward[chosen] && <Calibration m={m.walk_forward[chosen]!} />}
      </section>
      <section className="card flush">
        <div className="results-head"><h2 className="results-count">Indicators and weights</h2></div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Indicator</th>
                <th className="num" title="Spearman correlation with a safe next fortnight, all training data">Correlation</th>
                <th className="num" title="Correlation in the earlier and the later half of the weeks: an indicator whose sign flips is dropped">Early / late</th>
                <th className="num" title="Weight for all wallets together (0 = dropped as unstable)">All wallets</th>
                {styles.map((s) => (
                  <th key={s} className="num" title={`Weight used for ${STYLE_LABELS[s].toLowerCase()} (${m.groups![s]!.n.toLocaleString()} snapshots, ${pct(m.groups![s]!.base_rate, 0)} safe)`}>
                    {STYLE_SHORT[s]}
                  </th>
                ))}
                <th className="num" title="Weight in the ridge regression, per standard deviation of the indicator">Ridge weight</th>
              </tr>
            </thead>
            <tbody>
              {feats.map((f) => (
                <tr key={f.name}>
                  <td>{label(f.name)}{!f.kept && <span className="small muted"> · dropped (unstable)</span>}{f.sign_dropped && <span className="small muted"> · not in ridge (overlaps another, sign would flip)</span>}</td>
                  <td className={`num mono ${signed(f.rho)}`}>{sgn(f.rho)}</td>
                  <td className="num mono muted">{sgn(f.rho_early)} / {sgn(f.rho_late)}</td>
                  <td className="num mono muted">{sgn(f.w_corr)}</td>
                  {styles.map((s) => {
                    const w = m.groups![s]!.w[idx.get(f.name)!];
                    return <td key={s} className={`num mono strong ${signed(w)}`}>{sgn(w)}</td>;
                  })}
                  <td className={`num mono ${chosen === "ridge" ? "strong" : "muted"}`}>{sgn(f.w_ridge)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          <span>
            Positive = higher values came before safer fortnights. Bold columns are the weights in use, one per trading style. Raw entry price isn't an input: it decides the style,
            and edge, return and "wins one loss wipes out" carry what the price means for safety.
          </span>
        </div>
      </section>
    </div>
  );
}

const sgn = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(3)}`;

function JobCardInline() {
  return (
    <>
      <h2>Not trained yet</h2>
      <JobCard />
    </>
  );
}

function MetricBox({ title, m, chosen, threshold }: { title: string; m: M0112Metrics | null; chosen: boolean; threshold: number }) {
  return (
    <div className={`metric-box${chosen ? " chosen" : ""}`}>
      <h3>{title}{chosen && <span className="badge ok">in use</span>}</h3>
      {m ? (
        <dl>
          <dt title="Chance that a safe wallet-week scores above an unsafe one (0.5 = guessing, 1 = perfect)">AUC</dt><dd className="mono">{m.auc?.toFixed(3) ?? "—"}</dd>
          <dt title="Lower is better">Log loss</dt><dd className="mono">{m.log_loss?.toFixed(3) ?? "—"}</dd>
          <dt>Scored ≥ {threshold}</dt><dd className="mono">{m.at_threshold.n.toLocaleString()} · {pct(m.at_threshold.safe_rate, 0)} safe</dd>
          <dt>Test rows</dt><dd className="mono">{m.n.toLocaleString()} · {pct(m.base_rate, 0)} safe</dd>
        </dl>
      ) : <p className="small muted">Not tested yet: needs more weeks of history.</p>}
    </div>
  );
}

/** Predicted vs actual share of safe fortnights per band of safety factor, on unseen weeks. */
function Calibration({ m }: { m: M0112Metrics }) {
  return (
    <div>
      <h3 className="box-title">Calibration on unseen weeks</h3>
      <table className="calibration">
        <thead><tr><th>Safety factor</th><th className="num">Wallet-weeks</th><th className="num">Predicted safe</th><th className="num">Actually safe</th><th><span className="sr-only">Chart</span></th></tr></thead>
        <tbody>
          {m.calibration.map((b) => (
            <tr key={b.from} title={`${Math.round(b.from * 100)}–${Math.round(b.to * 100)}: predicted ${pct(b.predicted, 0)}, actual ${pct(b.actual, 0)} (${b.n})`}>
              <td className="mono">{Math.round(b.from * 100)}–{Math.round(b.to * 100)}</td>
              <td className="num mono">{b.n.toLocaleString()}</td>
              <td className="num mono">{pct(b.predicted, 0)}</td>
              <td className="num mono">{pct(b.actual, 0)}</td>
              <td className="cal-cell" aria-hidden="true">
                <span className="cal-track"><span className="cal-bar" style={{ width: `${b.actual * 100}%` }} /><span className="cal-tick" style={{ left: `${b.predicted * 100}%` }} /></span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted">Bar: share actually safe. Tick: what the model predicted. Close together = the safety factor means what it says.</p>
    </div>
  );
}

