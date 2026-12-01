// The home page: every scored wallet in one of three lists (Copy / Observation / Excluded), the copy rule, and the Model tab.
import { useCallback, useEffect } from "react";
import { useSearchParams } from "react-router-dom";
import { CopySettingsForm } from "../components/copy-wallets/CopySettingsForm";
import { JobCard, ModelView } from "../components/copy-wallets/ModelView";
import { StatusBadge, WalletPanel } from "../components/copy-wallets/WalletPanel";
import { CopyButton, ExternalIcon, Pager, PanelIcon } from "../components/ui";
import { profileUrl, useM0112, useM0112Model } from "../lib/api";
import { PAGE_SIZE } from "../lib/filters";
import { ago, compactUsd, pct, shortAddr } from "../lib/format";
import { fmtN, fmtRet, fmtRetFrac, fmtTop, listCount, LISTS, signed, STATUS, statusTitle, TOPS, whyText } from "../lib/m0112";
import type { M0112Row, M0112Status } from "../lib/types";

type Col = { key: string; label: string; title: string; cell: (r: M0112Row) => React.ReactNode; className?: (r: M0112Row) => string; sortable?: boolean };

const COLUMNS: Col[] = [
  { key: "rank", label: "Score", title: "Chance of profit × typical return: what this list and bots A and B sort by (higher is better)",
    cell: (r) => (r.rank == null ? "—" : (r.rank * 100).toFixed(1)), className: () => "strong" },
  { key: "safety", label: "Chance of profit", title: "Chance that copying this wallet for the next 14 days ends in profit (at 1¢ slippage), judged on its whole history. Underneath: its rank among every scored wallet",
    cell: (r) => (r.safety === null ? "—" : <span className="stack">{r.rank != null ? `${r.safety.toFixed(0)}%` : fmtRet(r.safety)}<span className="sub">{r.top_pct === null ? "" : `top ${fmtTop(r.top_pct)}`}</span></span>),
    className: (r) => (r.rank != null && r.safety !== null && r.safety >= 60 ? "profit" : "") },
  { key: "exp_ret", label: "Typical return", title: "Typical copy return per $ over the next 14 days (the middle outcome, not the average: a few huge wins don't drive it)",
    cell: (r) => fmtRetFrac(r.exp_ret), className: (r) => signed(r.exp_ret) },
  { key: "usd14", label: "Typical $ (14d)", title: "Typical copy result in dollars over the next 14 days, at this wallet's ratio and your bankroll",
    cell: (r) => compactUsd(r.usd14, { signed: true }), className: (r) => signed(r.usd14) },
  { key: "pnl_30", label: "Its PnL 7d / 30d", sortable: false, title: "The wallet's own realized PnL over the last 7 and 30 days",
    cell: (r) => <span className="stack">{compactUsd(r.pnl_7, { signed: true })}<span className="sub">{compactUsd(r.pnl_30, { signed: true })}</span></span>, className: (r) => signed(r.pnl_30) },
  { key: "pos_weeks_4", label: "Weeks +", sortable: false, title: "Of the last 4 weeks, how many ended in profit for the wallet itself",
    cell: (r) => (r.pos_weeks_4 == null ? "—" : `${r.pos_weeks_4}/4`) },
  { key: "win_30", label: "Win 30d", sortable: false, title: "The wallet's own win rate on positions finished in the last 30 days", cell: (r) => (r.win_30 == null ? "—" : pct(r.win_30, 0)) },
  { key: "p_safe", label: "Smooth score", sortable: false, title: "Chance of a safe fortnight (copy PnL ≥ 0, small drawdown, no long losing streak), 0–100: what paper bot C (Smooth) ranks by",
    cell: (r) => (r.p_safe == null ? "—" : r.p_safe.toFixed(0)) },
  { key: "n", label: "Ratio", title: "Copy ratio 1:n: as close to 1:1 as your bankroll allows (range underneath)",
    cell: (r) => <span className="stack">1:{fmtN(r.n)}<span className="sub">max 1:{r.n_max === null ? "—" : fmtN(r.n_max)}</span></span> },
  { key: "copy_pnl", label: "Copy PnL 30d", title: "Your simulated PnL at this wallet's ratio, last 30 days", cell: (r) => compactUsd(r.copy_pnl30, { signed: true }), className: (r) => signed(r.copy_pnl30) },
  { key: "copy_mdd", label: "Copy DD", title: "Max drawdown of the simulated copy, 30 days", cell: (r) => compactUsd(r.copy_mdd30) },
  { key: "trades_day", label: "Buys/day", title: "Buys per day, 30 days", cell: (r) => (r.trades_day === null ? "—" : r.trades_day.toFixed(1)) },
  { key: "active_days", label: "Days", title: "Days traded of the last 30", cell: (r) => (r.active_days === null ? "—" : `${r.active_days}/30`) },
  { key: "streak", label: "Streak", title: "Longest losing streak on record", cell: (r) => r.max_streak ?? "—" },
  { key: "own_pnl", label: "Wallet PnL 30d", title: "The wallet's own PnL on positions entered in the last 30 days", cell: (r) => compactUsd(r.own_pnl30, { signed: true }) },
  { key: "last_buy", label: "Last buy", title: "Latest buy", cell: (r) => ago(r.last_buy), className: () => "muted" },
];

/** Copy targets and COPY-M0112 on one page: every scored wallet in one of three lists, with every check in the side panel. */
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
        if (!("page" in changes)) next.delete("page");
        return next;
      }, { replace: true }),
    [setParams],
  );
  const view = params.get("view") === "model" ? "model" : "list";
  const list = LISTS.find((l) => l.key === params.get("list")) ?? LISTS[0];
  const top = TOPS.find((x) => String(x) === params.get("top")) ?? null; // null: the threshold rule (chance of profit 60%+)
  const sort = params.get("sort") ?? "rank";
  const desc = params.get("desc") !== "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const query = new URLSearchParams({
    show: list.key, sort, desc: String(desc), limit: String(PAGE_SIZE), offset: String((page - 1) * PAGE_SIZE), ...(top != null ? { top: String(top) } : {}),
  }).toString();
  const { data, isLoading, isFetching, error } = useM0112(query);
  const model = useM0112Model();
  const open = view === "list" ? params.get("w") : null;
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
          <span className="eyebrow">COPY-M0112 · model v{model.data?.model?.version ?? "—"}</span>
          <h1>Copy wallets</h1>
          <p>
            Every scored wallet sits in one of three lists. Hard rules first, then a copy ratio that fits your bankroll, then the model reads each wallet's whole
            history: the chance that copying it for the next 14 days ends in profit, and the typical result. Click a wallet for every rule, indicator and copy check.
          </p>
        </div>
        <div className="tabs" role="tablist" aria-label="View">
          <button type="button" role="tab" aria-selected={view === "list"} className="tab" onClick={() => update({ view: null })}>Wallets</button>
          <button type="button" role="tab" aria-selected={view === "model"} className="tab" onClick={() => update({ view: "model", w: null })}>Model</button>
        </div>
      </div>

      {view === "model" ? <ModelView /> : (
        <>
          <nav className="class-cards" aria-label="Lists">
            {LISTS.map((l) => (
              <button key={l.key} type="button" className={`class-card ${l.tone}`} aria-pressed={l.key === list.key}
                onClick={() => update({ list: l.key === "copy" ? null : l.key, w: null })}>
                <span className="class-top"><span className={`pip ${l.tone}`} aria-hidden="true" />{l.label}</span>
                <span className="class-count mono">{data ? listCount(counts, l).toLocaleString() : "…"}</span>
                <span className="class-blurb">{l.blurb}</span>
              </button>
            ))}
          </nav>

          <div className={`explorer${open ? " with-panel" : ""}`}>
            <aside className="filters" aria-label="Copy rule and settings">
              <section className="filter-box pad">
                <h2 className="box-title">Copy rule</h2>
                <div className="radio-list" role="radiogroup" aria-label="Copy rule">
                  <label className="check">
                    <input type="radio" name="rule" checked={top == null} onChange={() => update({ top: null })} />
                    <span className="box round" aria-hidden="true" />
                    Chance of profit 60%+
                  </label>
                  {TOPS.map((x) => (
                    <label key={x} className="check">
                      <input type="radio" name="rule" checked={top === x} onChange={() => update({ top: String(x) })} />
                      <span className="box round" aria-hidden="true" />
                      Top {x}% of scored wallets
                    </label>
                  ))}
                </div>
                {top != null && data?.cutoff != null && (
                  <p className="small muted">= chance of profit {data.cutoff.toFixed(0)}% or more today, among {data.scored.toLocaleString()} scored wallets.</p>
                )}
              </section>
              {data && (
                <section className="filter-box pad">
                  <h2 className="box-title">By status</h2>
                  <ul className="tally">
                    {(Object.keys(STATUS) as M0112Status[]).filter((s) => counts[s]).map((s) => (
                      <li key={s}><span className={`badge ${STATUS[s].cls}`} title={statusTitle(s, data)}>{STATUS[s].text}</span><span className="mono">{(counts[s] ?? 0).toLocaleString()}</span></li>
                    ))}
                  </ul>
                </section>
              )}
              <CopySettingsForm />
              <JobCard />
            </aside>

            <section className="card flush results" aria-labelledby="m-title" aria-busy={isFetching}>
              <div className="results-head">
                <h2 id="m-title" className="results-count">
                  <span className={`pip ${list.tone}`} aria-hidden="true" /> {list.label}{" "}
                  <span className="mono">{data ? data.total.toLocaleString() : "…"}</span>
                  {data && <span className="small"> · {scored.toLocaleString()} scored · {top != null ? `copy the top ${top}%` : "copy at a chance of profit of 60%+"}</span>}
                </h2>
                <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
              </div>
              {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load the wallets: {(error as Error).message}</div>}
              <div className={`table-wrap${isFetching && !isLoading ? " stale" : ""}`}>
                <table>
                  <thead>
                    <tr>
                      <th className="sticky-col c1"><span className="sr-only">Details</span></th>
                      <th className="sticky-col c2">Wallet</th>
                      <th>{list.key === "copy" ? "Status" : list.key === "observation" ? "What it's missing" : "Why excluded"}</th>
                      {COLUMNS.map((c) => c.sortable === false ? <th key={c.key} className="num" title={c.title}>{c.label}</th> : (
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
                          <td>
                            <span className="why-cell"><StatusBadge row={r} page={data} />{list.key !== "copy" && <span className="small why">{whyText(r, top)}</span>}</span>
                          </td>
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
                      : list.key === "copy"
                        ? "No wallet meets the copy rule yet. The Observation list shows the nearest ones and what each is missing."
                        : "No wallet in this list."}
                  </div>
                )}
              </div>
              <div className="table-foot">
                <span>Copy numbers use each wallet's own ratio and your minimum order, slippage and bankroll (left). Chances and returns assume 1¢ slippage.</span>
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
        </>
      )}
      {model.data && !model.data.job_running && (
        <p className="small fail-text" role="status">The COPY-M0112 job isn't running, so scores are not being refreshed. Start it with: python -m wallet_tracker m0112</p>
      )}
    </main>
  );
}
