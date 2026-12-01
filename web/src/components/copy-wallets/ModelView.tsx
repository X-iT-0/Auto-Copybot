// The Model tab of the Copy wallets page: how the COPY-M0112 models did on weeks they never saw, and the job's progress.
import { useM0112Model } from "../../lib/api";
import { ago, compactUsd, pct } from "../../lib/format";
import { fmtRetFrac, label, sgn, signed, STYLE_LABELS, STYLE_SHORT } from "../../lib/m0112";
import type { M0112GbmPickKey, M0112Metrics, M0112Model, M0112RetPickKey, M0112Style } from "../../lib/types";

export function JobCard() {
  const { data } = useM0112Model();
  const j = data?.job;
  const m = data?.model;
  if (!data) return null;
  const sum = m?.walk_forward_ret?.summary;
  const g = m?.walk_forward_gbm?.summary;
  return (
    <section className="filter-box pad small" aria-label="Model status">
      <h2 className="box-title">Model</h2>
      {m ? (
        <p>
          v{m.version}, trained {ago(m.trained_at)} on {m.rows.toLocaleString()} snapshots over {m.dates} weeks.
          {g?.top25?.win != null && g.all?.win != null ? (
            <> On unseen weeks the top 25 each week were copied at a profit {pct(g.top25.win, 0)} of the time (every wallet: {pct(g.all.win, 0)}); the 25 together made money in {g.top25.weeks_up} of {g.top25.weeks} weeks.</>
          ) : sum?.top25?.ret != null && sum.all?.ret != null && (
            <> Copy return on unseen weeks: top 25 wallets {fmtRetFrac(sum.top25.ret)} vs all {fmtRetFrac(sum.all.ret)} per 14 days (beat all in {sum.top25.beat_all} of {sum.top25.weeks} weeks).</>
          )}
          {!m.ret && !m.gbm && <> No copy model in this version yet: it is added at the next training.</>}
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

const PICKS: { key: M0112RetPickKey; label: string }[] = [
  { key: "top25", label: "Top 25 by expected return" },
  { key: "top5", label: "Top 5% by expected return" },
  { key: "top20", label: "Top 20% by expected return" },
  { key: "eligible_top10", label: "Passing the hard rules, top 10" },
  { key: "eligible_top25", label: "Passing the hard rules, top 25" },
  { key: "eligible", label: "Every wallet passing the hard rules" },
  { key: "all", label: "Every wallet" },
];

export function ModelView() {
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
          {" "}{((m.slippage ?? m.ret?.slippage ?? m.settings.slippage) * 100).toFixed(0)}¢ slippage. The main model reads each wallet's whole history and predicts
          the <strong>chance that copying it for the next 14 days ends in profit</strong> and the typical return; the Copy list and bots A and B rank by chance × return. A second model, the chance of a smooth fortnight, is kept for bot C (Smooth) and shown further down.
        </p>
      </section>
      {m.gbm ? <CopyModel m={m} /> : m.ret ? <ReturnModel m={m} /> : (
        <section className="card"><p className="small muted">This model version has no copy model yet. It is added at the next training.</p></section>
      )}
      <section className="card">
        <h2>Bot C (Smooth) model</h2>
        <p className="small">
          Chance of a safe fortnight: {pct(m.base_rate, 0)} of snapshots were followed by one (copy profit ≥ 2% of the money put in, drawdown ≤ 10% of bankroll, no 5-loss streak).
          Correlation weights per trading style; the other two are shown for comparison.
        </p>
        <div className="metric-grid">
          <MetricBox title="Correlation weights per style" m={m.walk_forward.corr} chosen={chosen === "corr"} />
          {m.walk_forward.global !== undefined && <MetricBox title="One set of weights for all" m={m.walk_forward.global ?? null} chosen={false} />}
          <MetricBox title="Ridge regression" m={m.walk_forward.ridge} chosen={chosen === "ridge"} />
        </div>
        {m.walk_forward[chosen] && <Calibration m={m.walk_forward[chosen]!} />}
      </section>
      <section className="card flush">
        <div className="results-head"><h2 className="results-count">Bot C (Smooth) indicators and weights</h2></div>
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
                <th className="num" title="Weight in the ridge regression">Ridge weight</th>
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
          <span>Positive = higher values came before smoother fortnights. Bold columns are the weights in use, one per trading style.</span>
        </div>
      </section>
    </div>
  );
}

const GBM_PICKS: { key: M0112GbmPickKey; label: string }[] = [
  { key: "top10", label: "Top 10 each week" },
  { key: "top25", label: "Top 25 each week" },
  { key: "top50", label: "Top 50 each week" },
  { key: "eligible_top25", label: "Passing the hard rules, top 25" },
  { key: "all", label: "Every wallet" },
];

/** The copy model: how its picks did on weeks it had not seen. */
function CopyModel({ m }: { m: M0112Model }) {
  const wf = m.walk_forward_gbm;
  const sum = wf?.summary;
  return (
    <section className="card">
      <h2>The copy model on unseen weeks</h2>
      <p className="small">
        Each of the last {wf?.folds.length ?? 0} weeks was judged by a model trained only on earlier weeks whose outcome was already known. Trained on{" "}
        {m.gbm!.rows.toLocaleString()} wallet-fortnights; {pct(m.gbm!.base_win, 0)} of them were copied at a profit, {fmtRetFrac(m.gbm!.base_ret)} return overall.
        {wf?.auc != null && <> It told profit from loss with an AUC of {wf.auc.toFixed(3)} (0.5 = guessing, 1 = perfect).</>}
      </p>
      {sum && Object.keys(sum).length > 0 ? (
        <table className="calibration">
          <thead><tr><th>Picked by chance × return</th><th className="num">Copied at a profit</th><th className="num">Copy return</th><th className="num">Typical $ each</th><th className="num">Weeks in profit</th><th className="num">Wallet-weeks</th></tr></thead>
          <tbody>
            {GBM_PICKS.filter((p) => sum[p.key]).map((p) => {
              const s = sum[p.key]!;
              return (
                <tr key={p.key}>
                  <td>{p.label}</td>
                  <td className="num mono strong">{pct(s.win, 0)}</td>
                  <td className={`num mono ${signed(s.ret)}`}>{fmtRetFrac(s.ret)}</td>
                  <td className={`num mono ${signed(s.median_usd)}`}>{compactUsd(s.median_usd, { signed: true })}</td>
                  <td className="num mono">{s.weeks_up} of {s.weeks}</td>
                  <td className="num mono">{s.n.toLocaleString()}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <p className="small muted">Not tested yet: needs more weeks of history.</p>}
      <p className="small muted">
        Returns assume every copy fills 1¢ worse than the wallet, with unlimited liquidity: real copying earns less. What to trust is the order and the share copied at a profit;
        the paper bots measure the rest.
      </p>
    </section>
  );
}

/** The main model: weights per indicator and what picking by expected return earned on weeks it had not seen. */
function ReturnModel({ m }: { m: M0112Model }) {
  const r = m.ret!;
  const sum = m.walk_forward_ret?.summary;
  const styles = (["low", "mid", "high"] as M0112Style[]).filter((s) => r.groups?.[s]);
  const feats = r.features.map((f, i) => ({ ...f, i })).sort((a, b) => Math.abs(b.w) - Math.abs(a.w));
  return (
    <>
      <section className="card">
        <h2>Copy return on unseen weeks</h2>
        <p className="small">
          Each week the model was trained only on weeks whose outcome was already known, then ranked that week's wallets. Copy return = PnL ÷ money put in over the
          next 14 days at {(r.slippage * 100).toFixed(0)}¢ slippage. Average over the {r.rows.toLocaleString()} training snapshots: {fmtRetFrac(r.mean_ret)}.
        </p>
        {sum && Object.keys(sum).length > 0 ? (
          <table className="calibration">
            <thead><tr><th>Picked</th><th className="num">Copy return</th><th className="num">Wallet-weeks</th><th className="num">Beat every wallet</th></tr></thead>
            <tbody>
              {PICKS.filter((p) => sum[p.key]).map((p) => {
                const s = sum[p.key]!;
                return (
                  <tr key={p.key}>
                    <td>{p.label}</td>
                    <td className={`num mono ${signed(s.ret)}`}>{fmtRetFrac(s.ret)}</td>
                    <td className="num mono">{s.n.toLocaleString()}</td>
                    <td className="num mono">{p.key === "all" ? "—" : `${s.beat_all} of ${s.weeks} weeks`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : <p className="small muted">Not tested yet: needs more weeks of history.</p>}
      </section>
      <section className="card flush">
        <div className="results-head"><h2 className="results-count">Expected return: indicators and weights</h2></div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Indicator</th>
                <th className="num" title="Rank correlation with the next 14 days' copy return, all training data">Correlation</th>
                <th className="num" title="Correlation in the earlier and the later half of the weeks: an indicator whose sign flips is dropped">Early / late</th>
                <th className="num" title="Weight for all wallets together (0 = dropped as unstable)">All wallets</th>
                {styles.map((s) => (
                  <th key={s} className="num" title={`Weight used for ${STYLE_LABELS[s].toLowerCase()} (${r.groups![s]!.n.toLocaleString()} snapshots, average copy return ${fmtRetFrac(r.groups![s]!.mean_ret)})`}>
                    {STYLE_SHORT[s]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {feats.map((f) => (
                <tr key={f.name}>
                  <td>{label(f.name)}{!f.kept && <span className="small muted"> · dropped (unstable)</span>}</td>
                  <td className={`num mono ${signed(f.rho)}`}>{sgn(f.rho)}</td>
                  <td className="num mono muted">{sgn(f.rho_early)} / {sgn(f.rho_late)}</td>
                  <td className={`num mono ${styles.length ? "muted" : `strong ${signed(f.w)}`}`}>{sgn(f.w)}</td>
                  {styles.map((s) => {
                    const w = r.groups![s]!.w[f.i];
                    return <td key={s} className={`num mono strong ${signed(w)}`}>{sgn(w)}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          <span>
            Positive = wallets ranking higher on it went on to earn more for a copier. A wallet's points on a line = weight × (its rank among training wallets − 50).
            Bold columns are the weights in use.
          </span>
        </div>
      </section>
    </>
  );
}

function JobCardInline() {
  return (
    <>
      <h2>Not trained yet</h2>
      <JobCard />
    </>
  );
}

function MetricBox({ title, m, chosen }: { title: string; m: M0112Metrics | null; chosen: boolean }) {
  return (
    <div className={`metric-box${chosen ? " chosen" : ""}`}>
      <h3>{title}{chosen && <span className="badge ok">in use</span>}</h3>
      {m ? (
        <dl>
          <dt title="Chance that a safe wallet-week scores above an unsafe one (0.5 = guessing, 1 = perfect)">AUC</dt><dd className="mono">{m.auc?.toFixed(3) ?? "—"}</dd>
          <dt title="Lower is better">Log loss</dt><dd className="mono">{m.log_loss?.toFixed(3) ?? "—"}</dd>
          <dt>Test rows</dt><dd className="mono">{m.n.toLocaleString()} · {pct(m.base_rate, 0)} safe</dd>
        </dl>
      ) : <p className="small muted">Not tested yet: needs more weeks of history.</p>}
    </div>
  );
}

/** Predicted vs actual share of safe fortnights per band of smooth score, on unseen weeks. */
function Calibration({ m }: { m: M0112Metrics }) {
  return (
    <div>
      <h3 className="box-title">Calibration on unseen weeks</h3>
      <table className="calibration">
        <thead><tr><th>Smooth score</th><th className="num">Wallet-weeks</th><th className="num">Predicted safe</th><th className="num">Actually safe</th><th><span className="sr-only">Chart</span></th></tr></thead>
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
      <p className="small muted">Bar: share actually safe. Tick: what the model predicted. Close together = the smooth score means what it says.</p>
    </div>
  );
}
