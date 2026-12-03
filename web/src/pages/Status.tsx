// Status: is the stored data complete and current? The daily checks (step 6) and the history services right now.
import type { ReactNode } from "react";
import { Tile, WalletLink } from "../components/ui";
import { useHealth } from "../lib/api";
import { ago, clock, count } from "../lib/format";
import type { CheckName, CheckRun, Health } from "../lib/types";

const CHECKS: { name: CheckName; title: string; what: string }[] = [
  { name: "rows", title: "Row-by-row comparison", what: "200 wallets downloaded again in full and compared with the stored history, row by row. Healthy: nothing missing, nothing extra." },
  { name: "counters", title: "Polymarket's own counters", what: "2,000 wallets' trade count and dollar volume against Polymarket's daily counter. Wallets where we hold over 1% fewer trades are listed for a new download." },
  { name: "staleness", title: "How current the lists are", what: "How old each copy and observe wallet's history is. Old alone is fine for a wallet that hasn't traded; it needs a look when a trade is missing or the catch-up already passed it." },
  { name: "stream", title: "Trade stream coverage", what: "Every wallet the live stream saw trading 30 minutes to 24 hours ago must be synced past that trade." },
];

export default function StatusPage() {
  const { data, error, isLoading } = useHealth();
  return (
    <main className="main status-page">
      <div className="page-head">
        <div>
          <span className="eyebrow">Status</span>
          <h1>Data health</h1>
          <p>Is every wallet's history complete and current? The checks run once a day; the services below update live.</p>
        </div>
      </div>
      {error && <div className="banner" role="alert">Couldn't load the status: {(error as Error).message}</div>}
      {isLoading && <p className="muted">Loading…</p>}
      {data && <Services h={data} />}
      {data && (
        <section className="status-checks" aria-label="Daily checks">
          {CHECKS.map((c) => <CheckCard key={c.name} title={c.title} what={c.what} run={data.checks[c.name]} name={c.name} />)}
          <article className="card check-card waiting">
            <div className="check-head">
              <h2>Blockchain comparison</h2>
              <span className="badge mid" title="Not running">Waiting</span>
            </div>
            <p className="small muted">Compares a sample of transaction hashes with the blockchain. It starts once an allnodes token or an Etherscan key is set.</p>
          </article>
        </section>
      )}
    </main>
  );
}

function Services({ h }: { h: Health }) {
  const s = h.sync;
  const sw = s?.sweep;
  const r = h.refresh;
  const last = r?.last ?? {};
  const syncAge = s ? h.now - s.at : null;
  return (
    <section className="tiles" aria-label="History services now">
      <Tile label="Sync" value={s ? `${count(s.pulled_1h)} pulls/h` : "—"}
        sub={s ? `${count(s.queued)} queued · ${count(s.with_errors)} with errors · reported ${ago(s.at)}${syncAge !== null && syncAge > 300 ? " (not running?)" : ""}` : "No report yet"} />
      <Tile label={sw?.pass && sw.pass > 1 ? `Sweep, pass ${sw.pass}` : "Catch-up"} value={sw ? (sw.done_at ? "Done" : `${Math.floor((100 * sw.pos) / Math.max(sw.total, 1))}%`) : "—"}
        sub={sw ? (sw.done_at ? `finished ${ago(sw.done_at)}` : `${count(sw.pos)} of ${count(sw.total)} wallets${sw.eta_h ? ` · about ${Math.round(sw.eta_h)} h to go` : ""}`) : undefined} />
      <Tile label="Recalculation" value={r?.last_round ? ago(r.last_round) : "—"}
        sub={r?.last_round ? `${count(last.built)} wallets in the last round · ${count(last.holders)} holders of ${count(last.resolved)} resolved markets` : "No round yet"} />
      <Tile label="Redeem follow-ups" value={h.positions ? count(h.positions.followups_waiting) : "—"}
        sub={h.positions?.built ? `pulls waiting · ${count(h.positions.built.open_positions)} open positions indexed` : "Index not built"} />
    </section>
  );
}

function CheckCard({ name, title, what, run }: { name: CheckName; title: string; what: string; run: CheckRun | undefined }) {
  const bad = run?.history.filter((x) => !x.ok).length ?? 0;
  return (
    <article className="card check-card">
      <div className="check-head">
        <h2>{title}</h2>
        {run ? (
          <span className={`badge ${run.ok ? "ok" : "bad"}`} title={run.ok ? "Healthy" : "Needs a look"}>
            {run.ok ? "✓ Healthy" : "! Needs a look"}
          </span>
        ) : (
          <span className="badge mid">Not run yet</span>
        )}
      </div>
      <p className="small muted">{what}</p>
      {run && (
        <>
          <p className="check-summary">{run.summary}</p>
          <p className="small muted">
            Ran {ago(run.at)} ({clock(run.at)}, {run.seconds < 90 ? `${run.seconds} s` : `${Math.round(run.seconds / 60)} min`})
            {run.history.length > 1 && ` · last ${run.history.length} runs: ${run.history.length - bad} healthy${bad ? `, ${bad} needed a look` : ""}`}
          </p>
          <Details name={name} result={run.result} />
        </>
      )}
    </article>
  );
}

type Row = Record<string, unknown> & { wallet: string };

/** The wallets behind a result, when there are any. */
function Details({ name, result }: { name: CheckName; result: Record<string, unknown> }) {
  const list = (k: string) => ((result[k] as Row[] | string[] | undefined) ?? []).map((x) => (typeof x === "string" ? { wallet: x } : x)) as Row[];
  const sections: { title: string; rows: Row[]; cell: (r: Row) => ReactNode }[] = {
    rows: [
      { title: "Wallets that don't match", rows: list("mismatched"), cell: (r: Row) => `${count(r.missing as number)} missing · ${count(r.extra as number)} extra of ${count(r.rows as number)}` },
      { title: "Downloads that failed", rows: list("errors"), cell: (r: Row) => String(r.error) },
    ],
    counters: [
      { title: "Fewer trades than Polymarket counts (download again)", rows: list("fewer"), cell: (r: Row) => `${count(r.our_trades as number)} of ${count(r.pm_trades as number)} trades` },
      { title: "Couldn't compare", rows: list("errors"), cell: (r: Row) => String(r.error) },
    ],
    staleness: [
      { title: "Behind a trade the tracker saw", rows: list("behind_trade"), cell: () => "" },
      { title: "Passed by the catch-up but still old", rows: list("passed_but_old"), cell: () => "" },
      { title: "Oldest histories", rows: list("oldest"), cell: (r: Row) => `${Math.round((r.age_s as number) / 3600)} h old` },
    ],
    stream: [{ title: "Not synced past their trade", rows: list("examples"), cell: (r: Row) => `${Math.round((r.behind_s as number) / 60)} min behind${r.error ? ` · ${r.error}` : ""}` }],
  }[name].filter((s) => s.rows.length);
  if (!sections.length) return null;
  return (
    <>
      {sections.map((s) => (
        <details key={s.title} className="check-details">
          <summary className="small">{s.title} ({s.rows.length})</summary>
          <ul>
            {s.rows.map((r) => (
              <li key={r.wallet}>
                <WalletLink wallet={r.wallet} />
                <span className="small muted">{s.cell(r)}</span>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </>
  );
}
