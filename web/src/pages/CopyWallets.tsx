// The home page: every wallet traded in the last 90 days, scored by the weighted copy score and sorted into Copy, Observe or
// no list; the score's weights and their test; each wallet's measures and bet size x price breakdown in the drawer.
// The M0112 model is a second opinion.
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { CopySettingsForm } from "../components/copy-wallets/CopySettingsForm";
import { JobCard, ModelView } from "../components/copy-wallets/ModelView";
import { ListBadge, WalletDrawer } from "../components/copy-wallets/WalletDrawer";
import { CopyButton, ExternalIcon, Pager, PanelIcon } from "../components/ui";
import { profileUrl, useCandidates, useCopyWeights } from "../lib/api";
import { ago, count, pct, shortAddr, signedPct, signedUsd, tone } from "../lib/format";
import {
  classWord, COMBO_LIMIT, daysWord, EXCLUDED_LABEL, evidenceText, GATE_HELP, LIST_META, M0112_WORD, MEASURE_HELP, MISS_SHORT, SCORE_HELP, whyLine, Z_HELP, type ListKey,
} from "../lib/lists";
import type { Candidate, CandidateList, CandidatesPage, PickSummary } from "../lib/types";

const PAGE = 50;
const LIST_KEYS: CandidateList[] = ["copy", "observe"];

type Col = { key: string; label: string; title: string; cell: (r: Candidate) => React.ReactNode; cls?: (r: Candidate) => string; sort?: string };

const COLUMNS: Col[] = [
  { key: "score", sort: "score", label: "Copy score", title: SCORE_HELP,
    cell: (r) => <span className="score-cell"><span className="score-bar" aria-hidden="true"><span style={{ width: `${Math.max(0, Math.min(r.score, 100))}%` }} /></span>{r.score.toFixed(0)}</span> },
  { key: "frames", label: "Profit by timeframe", title: MEASURE_HELP.pattern, cell: (r) => <Frames r={r} /> },
  { key: "evidence", sort: "strength", label: "Evidence", title: Z_HELP, cell: evidenceText },
  { key: "pnl", sort: "pnl", label: "PnL, all", title: "Realized PnL over its whole history", cell: (r) => signedUsd(r.pnl), cls: (r) => tone(r.pnl) },
  { key: "pnl_30", sort: "pnl_30", label: "PnL, 30d", title: "Realized PnL over the last 30 days", cell: (r) => signedUsd(r.pnl_30), cls: (r) => tone(r.pnl_30) },
  { key: "roi", sort: "roi", label: "Return", title: "Realized PnL ÷ money in its finished positions, whole history", cell: (r) => signedPct(r.roi), cls: (r) => tone(r.roi) },
  { key: "active", sort: "active_30", label: "Active", title: "Days with a buy, of the last 30", cell: (r) => (r.active_30 == null ? "—" : `${r.active_30}/30`) },
  { key: "gap", sort: "gap", label: "Last buy", title: "Time since its latest buy, as of the wallet's last recalculation", cell: (r) => ago(r.last_buy), cls: () => "muted" },
  { key: "combo", sort: "combo", label: "Combos", title: "Share of its buy money in combo (parlay) markets, last 30 days. future.news can't copy combo markets",
    cell: (r) => (r.combo_share == null ? "—" : r.combo_share >= COMBO_LIMIT ? <span className="stack">{pct(r.combo_share, 0)}<span className="sub">can't copy</span></span> : pct(r.combo_share, 0)),
    cls: (r) => ((r.combo_share ?? 0) >= COMBO_LIMIT ? "fail-text" : "") },
  { key: "p95", label: "95¢+", title: "Share of its buy money at 95¢ or more (must be under 15%)", cell: (r) => pct(r.share_95, 0), cls: (r) => ((r.share_95 ?? 0) >= 0.15 ? "fail-text" : "") },
  { key: "m0112", label: "M0112", title: "Second opinion: the M0112 model's status and chance of profit. Not used for the lists",
    cell: (r) => (r.m0112 ? <span className="stack">{M0112_WORD[r.m0112.status] ?? r.m0112.status}<span className="sub">{r.m0112.chance != null ? `${r.m0112.chance.toFixed(0)}%` : ""}</span></span> : "—"), cls: () => "muted" },
];

export default function CopyWallets() {
  const [params, setParams] = useSearchParams();
  const update = useCallback(
    (changes: Record<string, string | null>) =>
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(changes)) {
          if (v === null || v === "") next.delete(k);
          else next.set(k, v);
        }
        if (!("page" in changes) && !("w" in changes && Object.keys(changes).length === 1)) next.delete("page");
        return next;
      }, { replace: true }),
    [setParams],
  );
  const view = params.get("view") === "model" ? "model" : "list";
  const list = (LIST_KEYS.find((l) => l === params.get("list")) ?? "copy") as CandidateList;
  const sort = params.get("sort") ?? "score";
  const desc = params.get("desc") !== "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const q = params.get("q") ?? "";
  const [draft, setDraft] = useState(q);
  const query = new URLSearchParams({ show: list, sort, desc: String(desc), limit: String(PAGE), offset: String((page - 1) * PAGE), ...(q ? { q } : {}) }).toString();
  const { data, isLoading, isFetching, error } = useCandidates(query);
  const rows = data?.rows ?? [];
  const open = view === "list" ? params.get("w") : null;
  const select = useCallback((w: string | null) => update({ w }), [update]);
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

  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE));
  const sortBy = (key: string) => update(sort === key ? { sort: key, desc: desc ? "0" : null } : { sort: key === "score" ? null : key, desc: null });

  return (
    <main className={`main${open ? " drawer-open" : ""}`}>
      <div className="page-head">
        <div>
          <span className="eyebrow">Weighted copy score, tested on 11 past dates{data?.built_at ? ` · lists built ${ago(data.built_at)}` : ""}{data?.refreshed_at ? ` · changed wallets updated ${ago(data.refreshed_at)}` : ""}</span>
          <h1>Copy wallets</h1>
          <p>Every wallet that traded in the last 90 days gets a copy score: points for its class in 14 measures, weighted by what copying such wallets earned on 11 past dates. Score 50+ and both hard rules passed: copy. Click a wallet for its measures and where it makes its money.</p>
        </div>
        <div className="tabs" role="tablist" aria-label="View">
          <button type="button" role="tab" aria-selected={view === "list"} className="tab" onClick={() => update({ view: null })}>Wallets</button>
          <button type="button" role="tab" aria-selected={view === "model"} className="tab" onClick={() => update({ view: "model", w: null })}>M0112 model</button>
        </div>
      </div>

      {view === "model" ? <ModelTab /> : (
        <>
          <ListCards data={data} list={list} onPick={(l) => update({ list: l === "copy" ? null : l, w: null, sort: null, desc: null })} />
          <RuleStrip data={data} list={list} />

          <section className="card flush results" aria-labelledby="list-title" aria-busy={isFetching}>
            <div className="results-head">
              <h2 id="list-title" className="results-count">
                <ListBadge list={list} /> <span className="mono">{data ? count(data.total) : "…"}</span>
                <span className="small"> {LIST_META[list].action}</span>
              </h2>
              <form className="search-row" onSubmit={(e) => { e.preventDefault(); update({ q: draft.trim().toLowerCase() || null }); }}>
                <input className="input input-sm" placeholder="Find a wallet: 0x…" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Find a wallet by address" />
                {q && <button type="button" className="link-btn" onClick={() => { setDraft(""); update({ q: null }); }}>Clear</button>}
              </form>
              <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
            </div>
            {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load the lists: {(error as Error).message}</div>}
            <div className={`table-wrap${isFetching && !isLoading ? " stale" : ""}`}>
              <table>
                <thead>
                  <tr>
                    <th className="sticky-col c1"><span className="sr-only">Details</span></th>
                    <th className="sticky-col c2">Wallet</th>
                    <th className="num">#</th>
                    <th>{list === "observe" ? "What it still misses" : "Why it's here"}</th>
                    {COLUMNS.map((c) => !c.sort ? <th key={c.key} className="num" title={c.title}>{c.label}</th> : (
                      <th key={c.key} className="num" title={c.title} aria-sort={sort === c.sort ? (desc ? "descending" : "ascending") : undefined}>
                        <button type="button" onClick={() => sortBy(c.sort!)}>
                          {c.label}<span className="sort-arrow" aria-hidden="true">{sort === c.sort ? (desc ? "↓" : "↑") : ""}</span>
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => {
                    const isOpen = open === r.wallet;
                    return (
                      <tr key={r.wallet} className={`expandable${isOpen ? " open" : ""}`} aria-selected={isOpen} onClick={(e) => {
                        if ((e.target as HTMLElement).closest("a,button:not(.row-toggle)")) return;
                        select(isOpen ? null : r.wallet);
                      }}>
                        <td className="toggle-cell sticky-col c1">
                          <button type="button" className="icon-btn row-toggle" aria-pressed={isOpen} aria-controls="wallet-drawer" aria-label={`${isOpen ? "Hide" : "Show"} details for ${r.wallet}`}>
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
                        <td className="num mono muted">{(page - 1) * PAGE + i + 1}</td>
                        <td><Why r={r} /></td>
                        {COLUMNS.map((c) => <td key={c.key} className={`num mono ${c.cls?.(r) ?? ""}`}>{c.cell(r)}</td>)}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {isLoading && <div className="table-empty">Loading…</div>}
              {!isLoading && !error && rows.length === 0 && <div className="table-empty">{q ? "No wallet in this list starts with that address." : "No wallet in this list."}</div>}
            </div>
            <div className="table-foot">
              <span>Sorted by copy score unless you pick a column. Copy size per wallet: the lowest ratio (1:1 to 1:100) at which its open money of the last 30 days fits $1,000.</span>
              <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
            </div>
          </section>

          {open && (
            <>
              <div className="drawer-scrim" onClick={() => select(null)} aria-hidden="true" />
              <WalletDrawer
                wallet={open}
                position={at >= 0 ? `${(page - 1) * PAGE + at + 1} of ${count(data?.total)}` : null}
                onPrev={at > 0 ? () => step(-1) : undefined}
                onNext={at >= 0 && at < rows.length - 1 ? () => step(1) : undefined}
                onClose={() => select(null)}
              />
            </>
          )}
        </>
      )}
    </main>
  );
}

function Why({ r }: { r: Candidate }) {
  if (r.list === "observe") {
    const miss: (keyof typeof MISS_SHORT)[] = [...r.missing, ...(r.score < 50 ? (["score"] as const) : [])];
    return <span className="miss-chips">{miss.map((m) => <span key={m} className="miss-chip" title={m === "score" ? SCORE_HELP : GATE_HELP[m]}>✕ {MISS_SHORT[m]}</span>)}</span>;
  }
  return <span className="small">{whyLine(r)}</span>;
}

/** The five timeframes as five marks: ✓ profitable, ✕ lost, · nothing finished in it; hover for the numbers. */
function Frames({ r }: { r: Candidate }) {
  const p = r.profile;
  if (!p?.pnl_w) return <>—</>;
  return (
    <span className="frames" aria-label={classWord("pattern", r.measures.find((m) => m.id === "pattern")?.class ?? "")}>
      {p.pnl_w.map((v, i) => {
        const up = v !== null && v > 0;
        const label = i === 4 ? "all time" : daysWord(p.win_days[i]);
        return (
          <span key={i} className={`frame ${v === null ? "na" : up ? "up" : "down"}`} title={`${label}: ${v === null ? "nothing finished" : signedUsd(v)}, PnL / Vol ${signedPct(p.ret_w[i])}`}>
            {v === null ? "·" : up ? "✓" : "✕"}
          </span>
        );
      })}
    </span>
  );
}

/** The two lists and "not on a list" as cards: icon, name, count, what it means and what happens to its wallets. */
function ListCards({ data, list, onPick }: { data?: CandidatesPage; list: CandidateList; onPick: (l: CandidateList) => void }) {
  const ex = data?.excluded;
  const none = ex ? ex.loss + ex.weak + ex.few + (ex.low ?? 0) + ex.empty : null;
  const keys: ListKey[] = ["copy", "observe", "none"];
  return (
    <nav className="list-cards" aria-label="Lists">
      {keys.map((k) => {
        const m = LIST_META[k];
        const n = k === "none" ? none : data?.counts[k as CandidateList];
        const body = (
          <>
            <span className="list-card-top"><span className={`list-icon-lg ${m.tone}`} aria-hidden="true">{m.icon}</span>{m.label}</span>
            <span className="list-card-count mono">{n == null ? "…" : count(n)}</span>
            <span className="list-card-what">{m.what}</span>
            <span className="list-card-action">{m.action}</span>
          </>
        );
        return k === "none" ? (
          <div key={k} className={`list-card ${m.tone} static`} title={ex ? `${count(ex.scanned)} wallets traded in the last 90 days` : "Counted at the next rebuild of the lists"}>{body}</div>
        ) : (
          <button key={k} type="button" className={`list-card ${m.tone}`} aria-pressed={k === list} onClick={() => onPick(k as CandidateList)}>{body}</button>
        );
      })}
    </nav>
  );
}

/** The rule: the score line and two hard rules; folded below, every measure's weights and how the score did on past dates. */
function RuleStrip({ data, list }: { data?: CandidatesPage; list: CandidateList }) {
  const miss = list === "observe" ? data?.missing : undefined;
  const ex = data?.excluded;
  const steps: { id: keyof typeof MISS_SHORT; text: string; help: string }[] = [
    { id: "score", text: "Copy score 50 or more", help: SCORE_HELP },
    { id: "recent", text: "Not losing in the last 30 days", help: GATE_HELP.recent },
    { id: "price95", text: "Under 15% of money at 95¢+", help: GATE_HELP.price95 },
  ];
  return (
    <section className="card rule-strip" aria-label="The copy rule">
      <div className="rule-strip-head">
        <h2>The copy rule</h2>
        <span className="small">Copied when it meets all three. Hover a step for the details.</span>
      </div>
      <ol className="rule-steps">
        {steps.map((st, i) => (
          <li key={st.id} title={st.help}>
            <span className="rule-num mono">{i + 1}</span>
            <span className="rule-text">{st.text}</span>
            {miss && miss[st.id] ? <span className="rule-miss mono">{count(miss[st.id])} observed miss this</span> : null}
          </li>
        ))}
      </ol>
      {ex && (
        <p className="small rule-foot">
          <strong>Not on a list:</strong>{" "}
          {(["loss", "weak", "few", "low"] as const).filter((k) => ex[k] != null).map((k) => `${count(ex[k])} ${EXCLUDED_LABEL[k].toLowerCase()}`).join(", ")}.
        </p>
      )}
      <details className="weights-fold">
        <summary><strong>How the score is weighted</strong> <span className="small">14 measures, each class's points, and how the score did on past dates</span></summary>
        <Weights />
      </details>
    </section>
  );
}

const CHECK_ROWS: [string, string][] = [
  ["score 50+", "Copy list: score 50+, both rules"], ["score 25+", "Score 25+, both rules"], ["top 25 per date", "Top 25 by score, per date"],
  ["old_rule", "The rule of 1 Dec (5 pass/fail checks)"], ["all_picks", "Every wallet tested"],
];

/** Every measure's classes and points, and the out-of-sample check against the old rule. */
function Weights() {
  const { data, error } = useCopyWeights();
  if (error) return <p className="small">{(error as Error).message}</p>;
  if (!data) return <p className="small muted">Loading…</p>;
  const top = Math.max(...data.measures.flatMap((m) => m.classes.map((c) => c.points)), 1);
  const row = (k: string, label: string) => {
    const s: PickSummary | undefined = data.check?.[k];
    if (!s || !s.picks) return null;
    return (
      <tr key={k}>
        <td>{label}</td>
        <td className="num mono">{count(s.picks)}</td>
        <td className={`num mono ${tone(s.mean ?? 0)}`}>{signedUsd(s.mean ?? 0)}</td>
        <td className="num mono">{signedUsd(s.median ?? 0)}</td>
        <td className="num mono">{pct(s.profitable ?? 0, 0)}</td>
        <td className="num mono">{s.dates_positive}</td>
      </tr>
    );
  };
  return (
    <div className="weights">
      <p className="small">
        {SCORE_HELP} A class's points: how much more copying such a wallet made, per $1,000 over 14 days, than the measure's worst class, with every
        other measure held equal. The points come from the data, so where they differ from what one would expect, the data decided. Fitted on{" "}
        {count(data.picks)} picks, {ago(data.fitted_at)}.
      </p>
      <div className="table-wrap">
        <table className="compact-table">
          <caption className="tile-label">Tested on dates it was not fitted on: copy PnL per $1,000 over the next 14 days</caption>
          <thead>
            <tr><th>Wallets picked</th><th className="num">Picks</th><th className="num">Average</th><th className="num">Median</th><th className="num">Profitable</th><th className="num">Dates positive</th></tr>
          </thead>
          <tbody>{CHECK_ROWS.map(([k, l]) => row(k, l))}</tbody>
        </table>
      </div>
      <div className="weights-grid">
        {data.measures.map((m) => (
          <figure key={m.id} className="band-bars weight-card" aria-label={`${m.label}: points per class`}>
            <figcaption className="tile-label" title={MEASURE_HELP[m.id]}>{m.label}</figcaption>
            {m.classes.map((c) => (
              <div key={c.class} className="band-bar-row weight-row" title={`${classWord(m.id, c.class)}: +${c.points.toFixed(1)} points, ${count(c.picks)} past picks`}>
                <span className="small band-bar-label">{classWord(m.id, c.class)}</span>
                <span className="band-bar-track">
                  <span className="band-bar" style={{ width: `${(c.points / top) * 100}%` }} />
                  <span className="mono band-bar-val">+{c.points.toFixed(1)}</span>
                </span>
              </div>
            ))}
          </figure>
        ))}
      </div>
    </div>
  );
}

/** The M0112 model in plain words first, then its technical detail and settings. */
function ModelTab() {
  return (
    <div className="model-tab">
      <section className="card">
        <h2>What the M0112 model is, in short</h2>
        <ul className="plain-list">
          <li><strong>What it does:</strong> reads about 100 numbers about each wallet (PnL by period, win rate, streaks, activity…) and estimates the chance that copying it for the next 14 days ends in profit.</li>
          <li><strong>Where it's used:</strong> paper bots A, B and C rank wallets by it. The copy lists on the Wallets tab do <em>not</em> use it; they use the copy rule, which was tested on more data (11 past dates, 6,226 copied wallets).</li>
          <li><strong>Why it's a second opinion:</strong> its hard exclusions (hedging, 95¢ buys, rebates, too big for the bankroll) did not pick out worse wallets when tested: copy-list wallets it excludes were still profitable 65–68% of the time. Wallets that pass the copy rule and that it also rates "Copy" did best, so it is shown beside each wallet.</li>
        </ul>
      </section>
      <div className="model-tab-grid">
        <JobCard />
        <CopySettingsForm />
      </div>
      <details className="card folded-card">
        <summary><h2>Technical detail: training, accuracy on unseen weeks, indicators</h2></summary>
        <ModelView />
      </details>
    </div>
  );
}
