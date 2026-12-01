// The tracker's 33-check copy replay of one wallet, shown in the Copy wallets side panel.
import { ApiError, useCopyReport } from "../../lib/api";
import { ago, compactUsd } from "../../lib/format";
import type { CopyCheck } from "../../lib/types";

/** The tracker's 33-check copy replay of one wallet (last 30 days at your ratio, minimum order, slippage and bankroll). */
export function Checklist({ wallet }: { wallet: string }) {
  const { data, isLoading, error } = useCopyReport(wallet);
  if (isLoading) return <p className="small muted">Loading the copy checks…</p>;
  if (error instanceof ApiError && error.status === 404) {
    return <p className="small muted">Not checked yet: the tracker replays wallets that traded in the last 2 days with all-time PnL above 0, once a day.</p>;
  }
  if (error || !data) return <p className="small loss">Couldn't load the checks: {(error as Error)?.message}</p>;
  const groups: Record<string, CopyCheck[]> = {};
  for (const c of data.checks) (groups[c.group] ??= []).push(c);
  return (
    <div className="checklist-inner">
      <p className="small">
        <span className={`badge ${data.summary.failed === 0 ? "ok" : "bad"}`}>{data.summary.failed === 0 ? "Passes every check" : `${data.summary.failed} failed`}</span>{" "}
        Checked {ago(data.checked_at)} at 1:{data.settings.ratio}, ${data.settings.min_order} minimum, {(data.settings.slippage * 100).toFixed(0)}¢ slippage,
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
