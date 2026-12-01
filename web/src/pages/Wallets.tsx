// The All wallets page: every wallet the tracker has seen, filtered and sorted, 50 per page.
import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import FilterPanel from "../components/FilterPanel";
import { CopyButton, ExternalIcon } from "../components/ui";
import { profileUrl, useStatus, useWallets } from "../lib/api";
import { activeFilterCount, apiQuery, CATEGORY_LABEL, PAGE_SIZE } from "../lib/filters";
import { ago, compactUsd, count, days, pct, shortAddr } from "../lib/format";
import type { WalletRow } from "../lib/types";

type Col = { key: string; label: string; title?: string; cell: (r: WalletRow) => React.ReactNode; className?: (r: WalletRow) => string };
const COLUMNS: Col[] = [
  { key: "age", label: "Age", cell: (r) => days(r.age_days), className: () => "muted" },
  { key: "cash", label: "Cash", cell: (r) => compactUsd(r.cash), title: "Uninvested pUSD + USDC.e" },
  { key: "volume", label: "Volume", cell: (r) => compactUsd(r.volume_usdc) },
  { key: "markets", label: "Markets", cell: (r) => count(r.market_count) },
  { key: "avg_bet", label: "Avg bet", cell: (r) => compactUsd(r.avg_bet) },
  { key: "pnl", label: "PnL", cell: (r) => compactUsd(r.pnl, { signed: true }), title: "Polymarket all-time realized PnL, after fees (excludes rebates, rewards and open positions)",
    className: (r) => `strong ${(r.pnl ?? 0) > 0 ? "profit" : (r.pnl ?? 0) < 0 ? "loss" : ""}` },
  { key: "win_rate", label: "Win rate", cell: (r) => pct(r.win_rate) },
  { key: "drawdown", label: "Max DD", cell: (r) => compactUsd(r.max_drawdown), title: "Largest peak-to-trough fall of the daily all-time realized PnL curve" },
  { key: "last_trade", label: "Last trade", cell: (r) => ago(r.last_trade_ts), className: () => "muted" },
];

export function topCategories(cats: Record<string, number>, n = 2): { shown: string[]; rest: string[] } {
  const order = Object.entries(cats).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([k]) => k);
  return { shown: order.slice(0, n), rest: order.slice(n) };
}

function Categories({ cats }: { cats: Record<string, number> }) {
  const { shown, rest } = topCategories(cats);
  if (!shown.length) return <span className="muted">—</span>;
  const all = Object.entries(cats).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${CATEGORY_LABEL[k] ?? k}: ${n.toLocaleString()} markets`).join("\n");
  return (
    <span className="cats" title={all}>
      {shown.map((c) => <span key={c} className="chip cat">{CATEGORY_LABEL[c] ?? c}</span>)}
      {rest.length > 0 && <span className="chip more">+{rest.length}</span>}
    </span>
  );
}

export default function Wallets() {
  const [params, setParams] = useSearchParams();
  const query = apiQuery(params);
  const { data, isLoading, isFetching, error } = useWallets(query);
  const { data: status } = useStatus();

  /** Change filters; any change other than paging goes back to page 1. */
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

  const sort = params.get("sort") ?? "pnl";
  const desc = params.get("desc") !== "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const active = activeFilterCount(params);
  const rows = data?.rows ?? [];

  const sortBy = (key: string) => update(sort === key ? { sort: key, desc: desc ? "0" : null } : { sort: key, desc: null });
  const reset = () => setParams((prev) => {
    const next = new URLSearchParams();
    for (const k of ["sort", "desc"]) if (prev.has(k)) next.set(k, prev.get(k)!);
    return next;
  }, { replace: true });

  return (
    <main className="main">
      <div className="page-head">
        <div>
          <h1>Wallets</h1>
          <p>Every Polymarket wallet the tracker has seen trading, with its numbers. Click an address to open it on future.news.</p>
        </div>
      </div>

      <div className="explorer">
        <FilterPanel params={params} update={update} onReset={reset} active={active} />

        <section className="card flush results" aria-labelledby="results-title" aria-busy={isFetching}>
          <div className="results-head">
            <h2 id="results-title" className="results-count">
              <span className="mono">{data ? total.toLocaleString() : "…"}</span> {total === 1 ? "wallet matches" : "wallets match"}
              {status && <span className="small"> of {status.wallets_with_metrics.toLocaleString()} with metrics</span>}
            </h2>
            <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
          </div>
          {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load wallets: {(error as Error).message}</div>}
          <div className={`table-wrap${isFetching && !isLoading ? " stale" : ""}`}>
            <table>
              <thead>
                <tr>
                  <th>Wallet</th>
                  <th>Categories</th>
                  {COLUMNS.map((c) => (
                    <th key={c.key} className="num" title={c.title} aria-sort={sort === c.key ? (desc ? "descending" : "ascending") : undefined}>
                      <button type="button" onClick={() => sortBy(c.key)}>
                        {c.label}
                        <span className="sort-arrow" aria-hidden="true">{sort === c.key ? (desc ? "↓" : "↑") : ""}</span>
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.wallet}>
                    <td>
                      <span className="wallet-cell">
                        <a href={profileUrl(r.wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${r.wallet} on future.news`}>
                          {shortAddr(r.wallet)}
                          <ExternalIcon />
                        </a>
                        <CopyButton text={r.wallet} />
                      </span>
                    </td>
                    <td><Categories cats={r.categories} /></td>
                    {COLUMNS.map((c) => (
                      <td key={c.key} className={`num mono ${c.className?.(r) ?? ""}`}
                        title={c.key === "markets" && r.truncated ? "Very active wallet: numbers cover its newest 50,000 positions" : undefined}>
                        {c.cell(r)}
                        {c.key === "markets" && r.truncated && "+"}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {isLoading && <div className="table-empty">Loading wallets…</div>}
            {!isLoading && !error && rows.length === 0 && (
              <div className="table-empty">
                {status && status.wallets_with_metrics === 0
                  ? "No wallet has metrics yet. Start the tracker (python -m wallet_tracker up) and they appear here as it loads them."
                  : "No wallet matches these filters. Loosen a range or untick a category."}
              </div>
            )}
          </div>
          <div className="table-foot">
            <span>All-time numbers. PnL and max drawdown are Polymarket's realized PnL (after fees, without rebates); win rate is over every closed position. Metrics refresh when a wallet trades, and every 3 days.</span>
            <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
          </div>
        </section>
      </div>
    </main>
  );
}

function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onPage(page - 1)} disabled={page <= 1}>Previous</button>
      <span className="small mono">Page {page.toLocaleString()} of {pages.toLocaleString()}</span>
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onPage(page + 1)} disabled={page >= pages}>Next</button>
    </nav>
  );
}
