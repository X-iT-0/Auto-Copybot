// The Copy bands page: every wallet's copy verdict per bet size x price band, as a list. For each wallet: its realized
// PnL, the PnL with its skip (leak) bands left out, and how many bands to copy at the full ratio, a reduced ratio or skip.
// The copy list by default (wallets with strong evidence, any age: candidates.db); all wallets with 10+ buy orders on request. Each row opens the wallet's grid.
import { Link, useSearchParams } from "react-router-dom";
import { Pager, Tile, WalletLink } from "../components/ui";
import { useBandVerdicts } from "../lib/api";
import { compactUsd, count, pct, signedUsd, tone } from "../lib/format";
import type { BandVerdictRow } from "../lib/types";

const PER_PAGE = 50;
const PERIODS: [string, string][] = [["all", "All time"], ["90d", "90 days"], ["30d", "30 days"]];
const COLUMNS: { key: string; label: string; title: string }[] = [
  { key: "gap", label: "Activity", title: "Days since its last buy, and the pause rule: half size for 14 days after a 7-30 day pause; observed after a 30+ day pause until it proves itself again" },
  { key: "orders", label: "Buy orders", title: "Buy orders placed in the period" },
  { key: "usd", label: "Money in", title: "Money put into those orders" },
  { key: "pnl", label: "Realized PnL", title: "Realized PnL of all its bands" },
  { key: "kept_pnl", label: "Without skip bands*", title: "Realized PnL with the skip (leak) bands left out. Judged with hindsight on the same period, so it overstates what skipping is worth" },
  { key: "gain", label: "Skipping adds*", title: "PnL without skip bands − realized PnL, with hindsight" },
  { key: "copy", label: "Copy", title: "Bands with a proven, profitable edge: copy at the full ratio" },
  { key: "skip", label: "Skip", title: "Bands that lose money: do not copy" },
];

export default function Bands() {
  const [params, setParams] = useSearchParams();
  const scope = params.get("scope") === "all" ? "all" : "shortlist";
  const win = params.get("period") ?? "all";
  const sort = params.get("sort") ?? "kept_pnl";
  const desc = params.get("dir") !== "asc";
  const q = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const { data, error, isLoading, isFetching } = useBandVerdicts({ win, scope, sort, desc, q, limit: PER_PAGE, offset: (page - 1) * PER_PAGE });

  const update = (u: Record<string, string | null>) => setParams((prev) => {
    const n = new URLSearchParams(prev);
    for (const [k, v] of Object.entries(u)) {
      if (v === null || v === "") n.delete(k);
      else n.set(k, v);
    }
    if (!("page" in u)) n.delete("page");
    return n;
  }, { replace: true });
  const sortBy = (k: string) => update(sort === k ? { dir: desc ? "asc" : null } : { sort: k === "kept_pnl" ? null : k, dir: null });

  const band = (k: string | null) => {
    if (!k || !data) return "—";
    const [s, p] = k.split(",").map(Number);
    return `${data.size_bands[s]} at ${data.price_bands[p]}`;
  };
  const t = data?.total;
  const pages = t ? Math.ceil(t.wallets / PER_PAGE) : 1;

  return (
    <main className="main">
      <div className="page-head">
        <div>
          <h1>Copy bands</h1>
          <p>Which bet size × price bands of each wallet to copy at the full ratio, at a reduced ratio, or skip, and what skipping its leaks is worth.</p>
        </div>
      </div>

      <div className="bk-controls">
        <div className="tabs tabs-sm" role="group" aria-label="Wallets">
          <button type="button" className="tab" aria-pressed={scope === "shortlist"} onClick={() => update({ scope: null })}>Copy list</button>
          <button type="button" className="tab" aria-pressed={scope === "all"} onClick={() => update({ scope: "all" })}>All wallets</button>
        </div>
        <div className="tabs tabs-sm" role="group" aria-label="Period">
          {PERIODS.map(([k, label]) => <button key={k} type="button" className="tab" aria-pressed={k === win} onClick={() => update({ period: k === "all" ? null : k })}>{label}</button>)}
        </div>
        <label className="bk-field">
          <span className="tile-label">Find a wallet</span>
          <input className="input" placeholder="0x…" defaultValue={q} aria-label="Wallet address starts with"
            onKeyDown={(e) => { if (e.key === "Enter") update({ q: (e.target as HTMLInputElement).value.trim() }); }} />
        </label>
        {isFetching && !isLoading && <span className="small muted">Updating…</span>}
      </div>

      {error && <div className="banner" role="alert">{(error as Error).message}</div>}
      {isLoading && <p className="muted">Loading…</p>}

      {data && t && (
        <>
          <div className="tiles">
            <Tile label="Wallets" value={count(t.wallets)} sub={scope === "shortlist" ? "on the copy list: strong evidence, any age" : "with 10+ buy orders"} />
            <Tile label="Realized PnL" value={signedUsd(t.pnl)} cls={tone(t.pnl)} sub="all their bands" />
            <Tile label="Without skip bands*" value={signedUsd(t.kept_pnl)} cls={tone(t.kept_pnl)} sub={`${signedUsd(t.kept_pnl - t.pnl)} from skipping leaks`} />
            <Tile label="Have a band to copy" value={pct(t.wallets ? t.with_copy / t.wallets : null, 0)} sub={`${count(t.with_copy)} wallets`} />
            <Tile label="Have a band to skip" value={pct(t.wallets ? t.with_skip / t.wallets : null, 0)} sub={`${count(t.with_skip)} wallets · ${count(t.with_suspect)} with a ⚠ band`} />
          </div>

          <section className="card flush" aria-label="Wallets with their copy verdicts">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Wallet</th>
                    <th>Type</th>
                    {COLUMNS.map((c) => (
                      <th key={c.key} className="num" title={c.title} aria-sort={sort === c.key ? (desc ? "descending" : "ascending") : undefined}>
                        <button type="button" onClick={() => sortBy(c.key)}>
                          {c.label}<span className="sort-arrow" aria-hidden="true">{sort === c.key ? (desc ? "↓" : "↑") : ""}</span>
                        </button>
                      </th>
                    ))}
                    <th className="num" title="Bands with mixed evidence or too few orders: copy at a reduced ratio">Reduce</th>
                    <th>Best copy band</th>
                    <th>Worst leak</th>
                    <th><span className="sr-only">Grid</span></th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r) => (
                    <tr key={r.wallet}>
                      <td><WalletLink wallet={r.wallet} /></td>
                      <td className="small">{r.type ?? "—"}{r.n_suspect > 0 && <span className="bk-flag" title="A band with an edge too good to be forecasting alone: check its timing"> ⚠</span>}</td>
                      <td className="small" title={r.note ?? undefined}>{activity(r)}</td>
                      <td className="num mono">{count(r.orders)}</td>
                      <td className="num mono">{compactUsd(r.usd)}</td>
                      <td className={`num mono ${tone(r.pnl)}`}>{signedUsd(r.pnl)}</td>
                      <td className={`num mono ${tone(r.kept_pnl)}`}>{signedUsd(r.kept_pnl)}</td>
                      <td className={`num mono ${tone(r.gain)}`}>{r.gain ? signedUsd(r.gain) : "—"}</td>
                      <td className="num mono">{count(r.n_copy)}</td>
                      <td className="num mono">{count(r.n_skip)}</td>
                      <td className="num mono">{count(r.n_reduce + r.n_few)}</td>
                      <td className="small mono">{band(r.best)}</td>
                      <td className="small mono">{band(r.worst)}</td>
                      <td><Link className="btn btn-secondary btn-sm" to={`/brackets?wallet=${r.wallet}&metric=verdict${win === "30d" ? "" : `&period=${win}`}`}>Grid</Link></td>
                    </tr>
                  ))}
                  {!data.rows.length && <tr><td colSpan={14} className="muted">No wallets match.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
          <Pager page={page} pages={pages} onPage={(p) => update({ page: p === 1 ? null : String(p) })} />
          <p className="small">
            * With hindsight: the bands are judged on the same period they are scored on. Tested on unseen data (verdicts set before the last 30 days,
            scored on the last 30 days), shortlist bands judged Copy returned +12.1%, Reduce +3.2% and Skip +1.2%; across all wallets, Skip bands returned −10.5%.
          </p>
          <p className="small">
            Copy = profitable with an edge of at least 2 standard errors over the bets held to resolution (or, for bands it mostly resells, +5% returned over 30+ orders).
            Skip = loses money with a negative edge or −5% returned. Reduce = everything else; bands with under 10 settled orders are not judged.
          </p>
        </>
      )}
    </main>
  );
}

/** "active", "paused 12 d", "½ size · back from 9 d", "observed · back from 40 d": what the pause rule does to it now. */
function activity(r: BandVerdictRow): string {
  if (r.gap_days === undefined) return "—"; // verdicts.db built before the pause rule
  if (r.size === 0.5) return `½ size · back from ${Math.round(r.pause_days ?? 0)} d`;
  if (r.list === "observe" && r.pause_days !== null && r.pause_days !== undefined && r.pause_days >= 30) return `observed · back from ${Math.round(r.pause_days)} d`;
  if (r.gap_days === null) return "—";
  return r.gap_days < 7 ? "active" : `paused ${Math.round(r.gap_days)} d`;
}
