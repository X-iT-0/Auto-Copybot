// The wallet side panel of the Copy wallets page: chance of profit, track record, hard rules, ratio, the model's reasons and the 33 copy checks.
import { profileUrl, useM0112Wallet } from "../../lib/api";
import { ago, compactUsd, pct, shortAddr } from "../../lib/format";
import { fmtN, fmtPts, fmtRet, fmtRetFrac, fmtVal, label, lineText, signed, STATUS, statusTitle, STYLE_LABELS } from "../../lib/m0112";
import type { M0112Contribution, M0112Reason, M0112Row, M0112Rule, M0112Status, M0112Wallet } from "../../lib/types";
import { CopyButton, ExternalIcon } from "../ui";
import { Checklist } from "./CopyChecklist";

export function StatusBadge({ row, page }: { row: { status: M0112Status; excluded?: string[] }; page?: { top: number | null } | null }) {
  const s = STATUS[row.status];
  const why = row.excluded?.length ? ` (${row.excluded.join(", ")})` : "";
  return <span className={`badge ${s.cls}`} title={statusTitle(row.status, page) + why}>{s.text}{why}</span>;
}

export function RuleRow({ x }: { x: M0112Rule }) {
  const info = x.hard === false;
  const na = x.passed === null;
  return (
    <li className={x.passed === true ? "pass" : x.passed === false ? "fail" : "na"}>
      <span className="mark" aria-label={info ? "information" : x.passed === true ? "pass" : x.passed === false ? "fail" : /no limit/.test(x.rule) ? "doesn't apply" : "not enough data"}>
        {info ? "i" : x.passed === true ? "✓" : x.passed === false ? "✕" : "–"}
      </span>
      <span className="what">{x.id} · {x.label}<span className="rule">{x.rule}{!info && na && !/no limit/.test(x.rule) ? " · not enough data" : ""}</span></span>
      <span className="val mono">{x.shown}</span>
    </li>
  );
}

export function WalletPanel({ wallet, row, position, onPrev, onNext, onClose }: {
  wallet: string; row?: M0112Row; position: string | null; onPrev?: () => void; onNext?: () => void; onClose: () => void;
}) {
  const { data, isLoading, error } = useM0112Wallet(wallet);
  const hard = data?.exclusions.filter((x) => x.hard !== false) ?? [];
  const info = data?.exclusions.filter((x) => x.hard === false) ?? [];
  const ret = data ? (data.exp_ret != null ? data.exp_ret * 100 : data.safety) : null;
  const gbm = data?.p_profit != null;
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
          {gbm ? (
            <div className="safety-head">
              <span className={`safety-num mono ${data.p_profit! >= 0.6 ? "profit" : ""}`}>{(data.p_profit! * 100).toFixed(0)}%</span>
              <span className="small">
                chance that copying it for the next 14 days ends in profit (1¢ slippage) · typical return <strong className={signed(ret)}>{fmtRet(ret)}</strong>,
                typical <strong className={signed(data.usd14)}>{compactUsd(data.usd14, { signed: true })}</strong> at your bankroll
                {data.p_safe != null && <> · smooth score {data.p_safe.toFixed(0)}</>}
                {" "}· scored {ago(data.scored_at)}{data.model_version ? ` · model v${data.model_version}` : ""}
              </span>
            </div>
          ) : (
          <div className="safety-head">
            <span className={`safety-num mono ${signed(ret)}`}>{fmtRet(ret)}</span>
            <span className="small">
              expected copy return per $ over the next 14 days (1¢ slippage)
              {data.score_pct != null && <> · better than {Math.round(data.score_pct)}% of {data.style ? "wallets of this style" : "wallets"}</>}
              {data.p_safe != null && <> · smooth score {data.p_safe.toFixed(0)}</>}
              {" "}· scored {ago(data.scored_at)}{data.model_version ? ` · model v${data.model_version}` : ""}
            </span>
          </div>
          )}
          {gbm && <History f={data.features} />}
          <section className="check-group">
            <h3>Hard rules</h3>
            {data.style && <p className="small muted">Limits for a {STYLE_LABELS[data.style].toLowerCase()}.</p>}
            <ul>{hard.map((x) => <RuleRow key={x.id} x={x} />)}</ul>
          </section>
          {info.length > 0 && (
            <section className="check-group">
              <h3>Information</h3>
              <p className="small muted">Shown for context; these don't exclude a wallet.</p>
              <ul>{info.map((x) => <RuleRow key={x.id} x={x} />)}</ul>
            </section>
          )}
          <section className="check-group">
            <h3>Copy ratio</h3>
            <p className="small">
              1:{fmtN(data.ratio.n)}: the wallet's peak open money in 90 days was {compactUsd(data.ratio.exposure)}, so a 1:{fmtN(data.ratio.n_min)} copy fits your bankroll.
              {data.ratio.n_max !== null ? ` Its 10th-percentile bet is ${compactUsd(data.ratio.p10)}, so ratios up to 1:${fmtN(data.ratio.n_max)} still clear your minimum order.` : " Not enough bets to size it."}
              {!data.ratio.copyable && <strong className="fail-text"> Those don't overlap: not copyable at your bankroll.</strong>}
            </p>
          </section>
          {data.contributions.length > 0 && (gbm ? <Reasons data={data} /> : <Breakdown data={data} />)}
          <details className="check-group replay">
            <summary><h3>Copy replay · 33 checks</h3></summary>
            <Checklist wallet={wallet} />
          </details>
          <p className="small muted">
            {data.sample} finished positions in 30 days. Win rate {pct(data.summary.win_rate30 ?? null)}, average entry {data.summary.avg_entry != null ? `${(data.summary.avg_entry * 100).toFixed(0)}¢` : "—"}.
            {data.features.own_ret90 != null && <> Own return 90d {fmtRetFrac(data.features.own_ret90)}.</>}
            {data.features.pnl_per_volume != null && <> PnL per $ traded {fmtRetFrac(data.features.pnl_per_volume, 2)}.</>}
          </p>
        </div>
      )}
    </aside>
  );
}

/** The wallet's own track record over time: what the model reads before judging it. */
export function History({ f }: { f: Record<string, number | null> }) {
  const w = [7, 14, 30, 60];
  const n = (k: string) => f[k] ?? null;
  return (
    <section className="check-group" aria-label="Its track record">
      <h3>Its track record</h3>
      <table className="calibration history">
        <thead><tr><th>Last</th>{w.map((d) => <th key={d} className="num">{d} days</th>)}</tr></thead>
        <tbody>
          <tr><td>Realized PnL</td>{w.map((d) => <td key={d} className={`num mono ${signed(n(`pnl_${d}`))}`}>{compactUsd(n(`pnl_${d}`), { signed: true })}</td>)}</tr>
          <tr><td>Return on money in</td>{w.map((d) => <td key={d} className={`num mono ${signed(n(`ret_${d}`))}`}>{fmtRetFrac(n(`ret_${d}`))}</td>)}</tr>
          <tr><td>Win rate</td>{w.map((d) => <td key={d} className="num mono">{pct(n(`win_${d}`), 0)}</td>)}</tr>
          <tr><td>Days active</td>{w.map((d) => <td key={d} className="num mono">{n(`active_${d}`) == null ? "—" : `${n(`active_${d}`)}/${d}`}</td>)}</tr>
          <tr><td>Trades</td>{w.map((d) => <td key={d} className="num mono">{n(`trades_${d}`)?.toLocaleString() ?? "—"}</td>)}</tr>
        </tbody>
      </table>
      <p className="small">
        Profitable weeks: <strong>{n("pos_weeks_4") ?? "—"} of the last 4</strong>, {n("pos_weeks_8") ?? "—"} of 8; {n("pos_week_streak") ?? 0} in a row now
        {n("learned") ? <> after losing {compactUsd(n("pnl_before_streak"))} before (it lost first, then turned profitable)</> : null}.
        {n("max_gap_30") != null && <> Longest pause in 30 days: {n("max_gap_30")} days.</>}
        {n("account_age") != null && <> Account {Math.round(n("account_age")!)} days old{n("lag_to_first_trade") != null ? `, first trade ${Math.round(n("lag_to_first_trade")!)} days after it was created` : ""}.</>}
      </p>
    </section>
  );
}

/** Why the copy model rates this wallet as it does: the indicators that moved its chance of profit most. */
function Reasons({ data }: { data: M0112Wallet }) {
  const rs = data.contributions as M0112Reason[];
  const max = Math.max(0.5, ...rs.map((r) => Math.abs(r.effect)));
  return (
    <section className="check-group" aria-label="Why this chance">
      <h3>Why this chance</h3>
      <p className="small">
        The indicators that moved this wallet's chance of profit the most. Each line: its value, where it sits among the training wallets, and how many points of
        chance it adds or removes compared with the same wallet at the typical value. The model reads them together, so the lines don't simply add up.
      </p>
      <ul className="effects breakdown">
        {rs.map((r) => (
          <li key={r.name} title={`${label(r.name)}\nthis wallet ${fmtVal(r.value)}, typical wallet ${fmtVal(r.typical)}`}>
            <span className="what">{label(r.name)}
              <span className="rule">{fmtVal(r.value)}{r.pct != null ? ` · higher than ${Math.round(r.pct)}% of wallets` : ""} · typical {fmtVal(r.typical)}</span>
            </span>
            <span className="effect-bar" aria-hidden="true">
              <span className={r.effect >= 0 ? "pos" : "neg"} style={{ width: `${(Math.abs(r.effect) / max) * 50}%` }} />
            </span>
            <span className={`val mono ${r.effect >= 0 ? "profit" : "loss"}`}>{fmtPts(r.effect)} pts</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** How the expected return is built: every weighted indicator's points add up to the score, which maps to a return. */
function Breakdown({ data }: { data: M0112Wallet }) {
  const cs = data.contributions as M0112Contribution[];
  const maxPts = Math.max(0.01, ...cs.map((c) => Math.abs(c.points)));
  const up = cs.filter((c) => c.points > 0).reduce((a, c) => a + c.points, 0);
  const down = cs.filter((c) => c.points < 0).reduce((a, c) => a + c.points, 0);
  const score = data.score ?? up + down;
  return (
    <section className="check-group" aria-label="How the expected return is built">
      <h3>How the expected return is built</h3>
      {data.style && (
        <p className="small">
          Judged as a <strong>{STYLE_LABELS[data.style].toLowerCase()}</strong>: the weights below were learned from wallets of this style, and the wallet is
          compared with their past fortnights.
        </p>
      )}
      <p className="small">
        Each indicator ranks the wallet among the training wallets (0–100%). A wallet in the middle gets 0 points; above or below the middle earns weight × (rank − 50)
        points. The points add up to a score, which the model turns into an expected return. Total: <span className="profit mono">{fmtPts(up)}</span> points up,{" "}
        <span className="loss mono">{fmtPts(down)}</span> down.
      </p>
      <div className="bd-row bd-end">
        <span>Average {data.style ? "wallet of this style" : "wallet"} (0 points)</span><span className="mono">{fmtRetFrac(data.baseline)}</span>
      </div>
      <ul className="effects breakdown">
        {cs.map((c) => (
          <li key={c.name} title={`${label(c.name)}\nthis wallet ${fmtVal(c.value)}${c.value == null ? " (counts as the middle)" : ""}\n${lineText(c)}`}>
            <span className="what">{label(c.name)}
              <span className="rule">{fmtVal(c.value)} · {lineText(c)}</span>
            </span>
            <span className="effect-bar" aria-hidden="true">
              <span className={c.points >= 0 ? "pos" : "neg"} style={{ width: `${(Math.abs(c.points) / maxPts) * 50}%` }} />
            </span>
            <span className={`val mono ${c.points >= 0 ? "profit" : "loss"}`}>{fmtPts(c.points)}</span>
          </li>
        ))}
      </ul>
      <div className="bd-row">
        <span>Score{data.score_pct != null ? `, better than ${Math.round(data.score_pct)}% of wallets` : ""}</span><span className="mono">{fmtPts(score)} points</span>
      </div>
      <div className="bd-row bd-end">
        <span>This wallet's expected return</span><span className="mono strong">{fmtRetFrac(data.exp_ret ?? (data.safety == null ? null : data.safety / 100))}</span>
      </div>
    </section>
  );
}
