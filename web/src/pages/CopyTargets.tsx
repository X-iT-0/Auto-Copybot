import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { CopyButton, ExternalIcon } from "../components/ui";
import { profileUrl, useCopy, useCopyReport, useCopySettings, useSaveCopySettings } from "../lib/api";
import { PAGE_SIZE } from "../lib/filters";
import { ago, compactUsd, pct, shortAddr } from "../lib/format";
import type { CopyCheck, CopyRow, CopySettings } from "../lib/types";

const cents = (x: number | null | undefined) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(0)}¢`);
const pts = (x: number | null | undefined) => (x === null || x === undefined ? "—" : `${x >= 0 ? "+" : ""}${(x * 100).toFixed(1)}`);

/** "show" URL value -> max checks failed sent to the API */
export const SHOW: { value: string; label: string; maxFailed: number }[] = [
  { value: "0", label: "Targets (pass every check)", maxFailed: 0 },
  { value: "1", label: "Fail at most 1 check", maxFailed: 1 },
  { value: "2", label: "Fail at most 2 checks", maxFailed: 2 },
  { value: "3", label: "Fail at most 3 checks", maxFailed: 3 },
  { value: "all", label: "Every checked wallet", maxFailed: 999 },
];

type Col = { key: string; label: string; title: string; cell: (r: CopyRow) => React.ReactNode; className?: (r: CopyRow) => string };
const COLUMNS: Col[] = [
  { key: "copy_pnl", label: "Copy PnL", title: "Your simulated PnL copying this wallet over the last 30 days, at your settings",
    cell: (r) => compactUsd(r.copy_pnl, { signed: true }), className: (r) => `strong ${(r.copy_pnl ?? 0) > 0 ? "profit" : (r.copy_pnl ?? 0) < 0 ? "loss" : ""}` },
  { key: "copy_mdd", label: "Copy DD", title: "Max drawdown of your simulated copy, 30 days", cell: (r) => compactUsd(r.copy_mdd) },
  { key: "score", label: "PnL ÷ DD", title: "Copy PnL divided by copy drawdown: the ranking score", cell: (r) => (r.score === null ? "—" : r.score.toFixed(2)) },
  { key: "win_rate", label: "Win 30d", title: "Share of finished positions entered in the last 30 days that made money (10-day figure underneath)",
    cell: (r) => <span className="stack">{pct(r.win_rate)}<span className="sub">10d {pct(r.win_rate_10)}</span></span> },
  { key: "edge", label: "Edge", title: "Win rate − (average entry + slippage), in points: above 0 means copying beats break-even", cell: (r) => pts(r.edge),
    className: (r) => ((r.edge ?? 0) > 0 ? "profit" : "loss") },
  { key: "avg_entry", label: "Avg entry", title: "Dollar-weighted average buy price, 30 days", cell: (r) => cents(r.avg_entry) },
  { key: "max_entry", label: "Max entry", title: "Highest average entry of any position, 30 days", cell: (r) => cents(r.max_entry),
    className: (r) => ((r.max_entry ?? 0) > 0.8 ? "loss" : "") },
  { key: "streak", label: "Loss streak", title: "Longest run of losing positions in entry order, 30 days", cell: (r) => r.streak ?? "—" },
  { key: "active_days", label: "Active days", title: "Days with at least one buy, of the last 30", cell: (r) => (r.active_days === null ? "—" : `${r.active_days}/30`) },
  { key: "positions", label: "Positions", title: "Finished positions entered in the last 30 days", cell: (r) => r.positions ?? "—" },
  { key: "last_trade", label: "Last trade", title: "Latest trade", cell: (r) => ago(r.last_trade_ts), className: () => "muted" },
];

export default function CopyTargets() {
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

  const show = SHOW.find((s) => s.value === params.get("show")) ?? SHOW[0];
  const sort = params.get("sort") ?? "score";
  const desc = params.get("desc") !== "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const query = new URLSearchParams({ max_failed: String(show.maxFailed), sort, desc: String(desc), limit: String(PAGE_SIZE), offset: String((page - 1) * PAGE_SIZE) }).toString();
  const { data, isLoading, isFetching, error } = useCopy(query);
  const open = params.get("w");
  const rows = data?.rows ?? [];
  const select = useCallback((w: string | null) => update({ w, page: params.get("page") }), [update, params]);
  const at = rows.findIndex((r) => r.wallet === open);
  const step = useCallback((d: number) => {
    const i = rows.findIndex((r) => r.wallet === open);
    const next = rows[i + d];
    if (i >= 0 && next) select(next.wallet);
  }, [rows, open, select]);

  // Esc closes the panel; up/down arrows move through the wallets on this page (not while typing in a box)
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el.closest?.("input,textarea,select")) return;
      if (e.key === "Escape") select(null);
      else if (e.key === "ArrowDown") { e.preventDefault(); step(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, select, step]);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const sortBy = (key: string) => update(sort === key ? { sort: key, desc: desc ? "0" : null } : { sort: key, desc: null });

  return (
    <main className={`main${open ? " wide" : ""}`}>
      <div className="page-head">
        <div>
          <h1>Copy targets</h1>
          <p>
            Wallets whose last 30 days you could have copied at your ratio, after slippage and the minimum order, with losses you can survive.
            Each wallet is checked against 33 rules once a day. Click a row to see every check in the side panel.
          </p>
        </div>
      </div>

      <div className={`explorer${open ? " with-panel" : ""}`}>
        <aside className="filters" aria-label="Settings and view">
          <SettingsForm />
          <section className="filter-box pad">
            <h2 className="box-title">Show</h2>
            <div className="radio-list" role="radiogroup" aria-label="Show">
              {SHOW.map((s) => (
                <label key={s.value} className="check">
                  <input type="radio" name="show" checked={show.value === s.value} onChange={() => update({ show: s.value === "0" ? null : s.value })} />
                  <span className="box round" aria-hidden="true" />
                  {s.label}
                </label>
              ))}
            </div>
          </section>
          <p className="small filters-note">
            Checks use the last 30 days (losing streak also 90). Stage 1 only checks wallets that traded in the last 2 days, have all-time PnL above 0 and an average bet of at least ratio × minimum order.
          </p>
        </aside>

        <section className="card flush results" aria-labelledby="copy-title" aria-busy={isFetching}>
          <div className="results-head">
            <h2 id="copy-title" className="results-count">
              <span className="mono">{data ? data.total.toLocaleString() : "…"}</span> {show.value === "0" ? (data?.total === 1 ? "target" : "targets") : "wallets"}
              {data && (
                <span className="small">
                  {" "}· {data.passing.toLocaleString()} pass every check · {data.checked.toLocaleString()} checked of {data.candidates.toLocaleString()} candidates
                </span>
              )}
            </h2>
            <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
          </div>
          {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load copy checks: {(error as Error).message}</div>}
          <div className={`table-wrap${isFetching && !isLoading ? " stale" : ""}`}>
            <table>
              <thead>
                <tr>
                  <th className="sticky-col c1"><span className="sr-only">Details</span></th>
                  <th className="sticky-col c2">Wallet</th>
                  <th className="num" aria-sort={sort === "failed" ? (desc ? "descending" : "ascending") : undefined}>
                    <button type="button" onClick={() => sortBy("failed")} title="Checks failed (n/a checks lacked data and do not count)">
                      Checks<span className="sort-arrow" aria-hidden="true">{sort === "failed" ? (desc ? "↓" : "↑") : ""}</span>
                    </button>
                  </th>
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
                {rows.map((r) => {
                  const isOpen = open === r.wallet;
                  return (
                    <tr key={r.wallet} className={`expandable${isOpen ? " open" : ""}`} aria-selected={isOpen} onClick={(e) => {
                      if ((e.target as HTMLElement).closest("a,button:not(.row-toggle)")) return;
                      select(isOpen ? null : r.wallet);
                    }}>
                      <td className="toggle-cell sticky-col c1">
                        <button type="button" className="icon-btn row-toggle" aria-pressed={isOpen} aria-controls="check-panel" aria-label={`${isOpen ? "Hide" : "Show"} checks for ${r.wallet}`}>
                          <PanelIcon />
                        </button>
                      </td>
                      <td className="sticky-col c2">
                        <span className="wallet-cell">
                          <a href={profileUrl(r.wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${r.wallet} on future.news`}>
                            {shortAddr(r.wallet)}
                            <ExternalIcon />
                          </a>
                          <CopyButton text={r.wallet} />
                        </span>
                      </td>
                      <td className="num"><ChecksBadge row={r} /></td>
                      {COLUMNS.map((c) => (
                        <td key={c.key} className={`num mono ${c.className?.(r) ?? ""}`}>{c.cell(r)}</td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {isLoading && <div className="table-empty">Loading copy checks…</div>}
            {!isLoading && !error && rows.length === 0 && (
              <div className="table-empty">
                {data && data.checked === 0
                  ? "No wallet checked with these settings yet. The tracker checks candidates continuously; the first results appear within a few minutes."
                  : show.value === "0"
                    ? "No wallet passes every check yet. Try \"Fail at most 1 check\" to see the closest ones, and open a row to see what they miss."
                    : "No wallet matches."}
              </div>
            )}
          </div>
          <div className="table-foot">
            <span>Copy numbers replay each buy at your ratio, filled {data ? `${(data.settings.slippage * 100).toFixed(0)}¢` : "3¢"} worse, skipping copies under the minimum order; sells are followed proportionally.</span>
            <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
          </div>
        </section>

        {open && (
          <CheckPanel
            wallet={open}
            row={rows[at]}
            position={at >= 0 ? `${at + 1} of ${rows.length}` : null}
            onPrev={at > 0 ? () => step(-1) : undefined}
            onNext={at >= 0 && at < rows.length - 1 ? () => step(1) : undefined}
            onClose={() => select(null)}
          />
        )}
      </div>
    </main>
  );
}

function ChecksBadge({ row }: { row: CopyRow }) {
  const total = row.checks_total ?? 0;
  const title = row.failed ? `Failed:\n${row.failed_checks.join("\n")}` : "Passes every check";
  return (
    <span className={`badge ${row.failed === 0 ? "ok" : "bad"}`} title={title}>
      {row.failed === 0 ? `${total - row.na}/${total - row.na}` : `${row.failed} failed`}
    </span>
  );
}

export const PanelIcon = () => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
    <rect x="1.8" y="2.5" width="12.4" height="11" rx="2" />
    <path d="M10 2.5v11" />
  </svg>
);

function CheckPanel({ wallet, row, position, onPrev, onNext, onClose }: {
  wallet: string; row?: CopyRow; position: string | null; onPrev?: () => void; onNext?: () => void; onClose: () => void;
}) {
  return (
    <aside id="check-panel" className="check-panel" aria-label={`Checks for ${wallet}`}>
      <div className="panel-head">
        <div className="panel-title">
          <span className="wallet-cell">
            <a href={profileUrl(wallet)} target="_blank" rel="noopener noreferrer" className="addr mono" title={`Open ${wallet} on future.news`}>
              {shortAddr(wallet)}
              <ExternalIcon />
            </a>
            <CopyButton text={wallet} />
          </span>
          {row && <ChecksBadge row={row} />}
        </div>
        <div className="panel-nav">
          {position && <span className="small mono">{position}</span>}
          <button type="button" className="icon-btn" onClick={onPrev} disabled={!onPrev} aria-label="Previous wallet" title="Previous wallet (Up arrow)">↑</button>
          <button type="button" className="icon-btn" onClick={onNext} disabled={!onNext} aria-label="Next wallet" title="Next wallet (Down arrow)">↓</button>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close checks" title="Close (Esc)">✕</button>
        </div>
      </div>
      <Checklist wallet={wallet} />
    </aside>
  );
}

function Checklist({ wallet }: { wallet: string }) {
  const { data, isLoading, error } = useCopyReport(wallet);
  if (isLoading) return <div className="checklist muted">Loading checks…</div>;
  if (error || !data) return <div className="checklist loss">Couldn't load checks: {(error as Error)?.message}</div>;
  const groups: Record<string, CopyCheck[]> = {};
  for (const c of data.checks) (groups[c.group] ??= []).push(c);
  return (
    <div className="checklist">
      <p className="small">
        Checked {ago(data.checked_at)} with ratio 1:{data.settings.ratio}, ${data.settings.min_order} minimum, {(data.settings.slippage * 100).toFixed(0)}¢ slippage,
        ${data.settings.bankroll.toLocaleString()} bankroll · {data.summary.positions} finished and {data.summary.open_positions} open positions in 30 days
        · copying them would have cost {compactUsd(data.summary.copy_cost)}.
        {data.stale_settings && <strong className="fail-text"> Settings changed since; a new check is queued.</strong>}
      </p>
      <div className="check-groups">
        {Object.entries(groups).map(([g, cs]) => (
          <section key={g} className="check-group">
            <h3>{g}</h3>
            <ul>
              {cs.map((c) => (
                <li key={c.id} className={c.passed === true ? "pass" : c.passed === false ? "fail" : "na"}>
                  <span className="mark" aria-label={c.passed === true ? "pass" : c.passed === false ? "fail" : "not enough data"}>
                    {c.passed === true ? "✓" : c.passed === false ? "✕" : "–"}
                  </span>
                  <span className="what">{c.label}<span className="rule">{c.rule}</span></span>
                  <span className="val mono">{c.shown}</span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

const FIELDS: { key: keyof CopySettings; label: string; unit: string; hint: string; toView: (v: number) => number; fromView: (v: number) => number }[] = [
  { key: "ratio", label: "Copy ratio 1 :", unit: "", hint: "You put in 1/ratio of each of the wallet's buys", toView: (v) => v, fromView: (v) => v },
  { key: "min_order", label: "Minimum order", unit: "$", hint: "Copies smaller than this are skipped", toView: (v) => v, fromView: (v) => v },
  { key: "slippage", label: "Slippage", unit: "¢", hint: "How much worse than the wallet you fill, per share", toView: (v) => Math.round(v * 1000) / 10, fromView: (v) => v / 100 },
  { key: "bankroll", label: "Bankroll", unit: "$", hint: "Your copy-trading capital: drawdown and losing-streak checks are against it", toView: (v) => v, fromView: (v) => v },
];

function SettingsForm() {
  const { data } = useCopySettings();
  const save = useSaveCopySettings();
  const [form, setForm] = useState<Record<string, string>>({});
  useEffect(() => {
    if (data) setForm(Object.fromEntries(FIELDS.map((f) => [f.key, String(f.toView(data.settings[f.key]))])));
  }, [data]);
  if (!data) return <section className="filter-box pad muted">Loading settings…</section>;

  const parsed = Object.fromEntries(FIELDS.map((f) => [f.key, f.fromView(Number(form[f.key]))])) as unknown as CopySettings;
  const invalid = FIELDS.filter((f) => {
    const v = parsed[f.key];
    const [lo, hi] = data.limits[f.key];
    return form[f.key] === "" || !Number.isFinite(v) || v < lo || v > hi;
  }).map((f) => f.key);
  const changed = FIELDS.some((f) => parsed[f.key] !== data.settings[f.key]);
  const isDefault = FIELDS.every((f) => data.settings[f.key] === data.defaults[f.key]);

  return (
    <form className="filter-box pad settings" onSubmit={(e) => { e.preventDefault(); if (!invalid.length && changed) save.mutate(parsed); }}>
      <div className="filters-head">
        <h2 className="box-title">Your settings</h2>
        {!isDefault && (
          <button type="button" className="link-btn" onClick={() => save.mutate(data.defaults)}>Defaults</button>
        )}
      </div>
      {FIELDS.map((f) => (
        <label key={f.key} className="setting">
          <span className="field-label" title={f.hint}>{f.label}</span>
          <span className={`affix${invalid.includes(f.key) ? " invalid" : ""}`}>
            <input className="input range-input mono" inputMode="decimal" value={form[f.key] ?? ""} aria-invalid={invalid.includes(f.key)}
              onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
            {f.unit && <span className="unit" aria-hidden="true">{f.unit}</span>}
          </span>
        </label>
      ))}
      <button type="submit" className="btn btn-primary btn-sm" disabled={!changed || invalid.length > 0 || save.isPending}>
        {save.isPending ? "Saving…" : "Save and re-check"}
      </button>
      {save.isError && <span className="small loss" role="alert">{(save.error as Error).message}</span>}
      {save.isSuccess && !changed && <span className="small" role="status">Saved. Every candidate is being re-checked with these settings.</span>}
    </form>
  );
}

export function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onPage(page - 1)} disabled={page <= 1}>Previous</button>
      <span className="small mono">Page {page.toLocaleString()} of {pages.toLocaleString()}</span>
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onPage(page + 1)} disabled={page >= pages}>Next</button>
    </nav>
  );
}
