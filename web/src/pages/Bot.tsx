import { useEffect, useState } from "react";
import { CopyButton, ExternalIcon } from "../components/ui";
import { profileUrl, useBot, useBotAction } from "../lib/api";
import { ago, compactUsd, pct, shortAddr } from "../lib/format";
import type { BotDecision, BotSettings, BotSnapshot } from "../lib/types";

const cents = (x: number | null | undefined, d = 1) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(d)}¢`);
const clock = (ts: number | null | undefined) => (ts ? new Date(ts * 1000).toLocaleString([], { hour12: false, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—");
const signedUsd = (x: number | null | undefined) => compactUsd(x, { signed: true });
const tone = (x: number | null | undefined) => ((x ?? 0) > 0 ? "profit" : (x ?? 0) < 0 ? "loss" : "");

export default function Bot() {
  const { data, error, isLoading } = useBot();
  const act = useBotAction();
  if (isLoading) return <main className="main"><p className="muted">Loading the paper bot…</p></main>;
  if (error || !data) return <main className="main"><div className="banner" role="alert">Couldn't load the paper bot: {(error as Error)?.message}</div></main>;
  const a = data.account;

  return (
    <main className="main wide bot-page">
      <div className="page-head">
        <div>
          <h1>Paper bot <span className="badge mid" title="Every decision is made and priced against the live order book, but no order is sent">paper · no real orders</span></h1>
          <p>
            Copies the COPY-M0112 wallets as the real bot will: each target fill is decided the moment it is seen on-chain and filled against the live book, with a
            simulated {compactUsd(a.bankroll)} account. Started {ago(a.started_at)}.
          </p>
        </div>
        <div className="bot-controls">
          <button type="button" className={`btn btn-sm ${data.killed ? "btn-danger-on" : "btn-danger"}`} aria-pressed={data.killed} disabled={act.isPending}
            onClick={() => act.mutate({ path: "kill", body: { on: !data.killed } })}
            title={data.killed ? "Orders are stopped. Click to allow them again." : "Stop all new orders now (also: python -m wallet_tracker bot --kill)"}>
            {data.killed ? "Kill switch ON · release" : "Kill switch"}
          </button>
          <ResetButton onReset={() => act.mutate({ path: "reset", body: { confirm: "reset" } })} />
        </div>
      </div>

      {(data.killed || a.day_stopped) && (
        <div className="banner" role="alert">
          {data.killed ? "Kill switch is on: no orders are placed, sells are not followed." : "Daily loss stop hit: no new buys until 00:00 UTC."}
        </div>
      )}

      <section className="tiles" aria-label="Account">
        <Tile label="Equity" value={compactUsd(data.equity)} sub={`${signedUsd(data.pnl)} since start (${pct(data.pnl / a.bankroll)})`} cls={tone(data.pnl)} />
        <Tile label="Cash" value={compactUsd(a.cash)} sub={`${compactUsd(data.exposure)} in ${data.open.length} open positions`} />
        <Tile label="Realized" value={signedUsd(data.realized)} sub={`${data.closed.length} closed`} cls={tone(data.realized)} />
        <Tile label="Unrealized" value={signedUsd(data.unrealized)} sub="marked at the best bid" cls={tone(data.unrealized)} />
        <Tile label="Today" value={signedUsd(data.equity - a.day_start_equity)} sub={`stop at −${compactUsd(data.settings.daily_stop * a.bankroll)}`} cls={tone(data.equity - a.day_start_equity)} />
        <Tile label="Fills vs theirs" value={data.slippage.avg_vs_theirs == null ? "—" : `${data.slippage.avg_vs_theirs >= 0 ? "+" : "−"}${Math.abs(data.slippage.avg_vs_theirs * 100).toFixed(1)}¢`}
          sub={data.slippage.fill_rate == null ? "no copies yet" : `${pct(data.slippage.fill_rate, 0)} of wanted $ filled · ${data.slippage.n} buys`} />
      </section>

      <div className="bot-grid">
        <div className="bot-main">
          <EquityCurve data={data} />
          <section className="card flush">
            <div className="results-head"><h2 className="results-count">Wallets</h2></div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Wallet</th><th>Status</th><th className="num">Safety</th>
                    <th className="num" title="Ratio used now: the wallet's peak open money must fit its equal share of the bankroll">Ratio</th>
                    <th className="num" title="Its equal share of the bankroll">Share</th><th className="num">In use</th><th className="num">Open</th>
                    <th className="num">Realized</th><th className="num">Unrealized</th><th className="num" title="Losing copy positions in a row">Streak</th>
                  </tr>
                </thead>
                <tbody>
                  {data.wallets.map((w) => (
                    <tr key={w.wallet}>
                      <td>
                        <span className="wallet-cell">
                          <a href={profileUrl(w.wallet)} target="_blank" rel="noopener noreferrer" className="addr mono">{shortAddr(w.wallet)}<ExternalIcon /></a>
                          <CopyButton text={w.wallet} />
                        </span>
                      </td>
                      <td>
                        {w.paused ? (
                          <span className="stack left">
                            <span className="badge bad" title={w.paused.reason}>Paused</span>
                            <span className="sub">{w.paused.reason} <button type="button" className="link-btn small" onClick={() => act.mutate({ path: "resume", body: { wallet: w.wallet } })}>Resume</button></span>
                          </span>
                        ) : w.selected ? <span className="badge ok">Copying</span> : <span className="badge mid" title="No longer a Copy wallet: open positions are held and sells followed, no new buys">Holding</span>}
                      </td>
                      <td className="num mono">{w.safety?.toFixed(0) ?? "—"}</td>
                      <td className="num mono">{w.ratio ? `1:${w.ratio >= 10 ? Math.round(w.ratio) : w.ratio}` : "—"}</td>
                      <td className="num mono">{compactUsd(w.budget)}</td>
                      <td className="num mono">{compactUsd(w.exposure)}</td>
                      <td className="num mono">{w.open}</td>
                      <td className={`num mono ${tone(w.realized)}`}>{signedUsd(w.realized)}</td>
                      <td className={`num mono ${tone(w.unrealized)}`}>{signedUsd(w.unrealized)}</td>
                      <td className="num mono">{w.streak}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {data.wallets.length === 0 && <div className="table-empty">No wallet selected to copy right now.</div>}
            </div>
          </section>

          <section className="card flush">
            <div className="results-head"><h2 className="results-count">Open positions <span className="small">{data.open.length}</span></h2></div>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Market</th><th>Wallet</th><th className="num">Shares</th><th className="num">Cost</th><th className="num">Mark</th><th className="num">Value</th><th className="num">Unrealized</th><th className="num">Opened</th></tr></thead>
                <tbody>
                  {data.open.map((p) => (
                    <tr key={p.wallet + p.token}>
                      <td><span className="stack left">{p.title ?? "…"}<span className="sub">{p.outcome}</span></span></td>
                      <td className="mono">{shortAddr(p.wallet)}</td>
                      <td className="num mono">{p.shares.toFixed(1)}</td>
                      <td className="num mono">{compactUsd(p.cost + p.fees)}</td>
                      <td className="num mono">{cents(p.mark_now)}</td>
                      <td className="num mono">{compactUsd(p.value)}</td>
                      <td className={`num mono ${tone(p.unrealized)}`}>{signedUsd(p.unrealized)}</td>
                      <td className="num mono muted">{ago(p.opened_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {data.open.length === 0 && <div className="table-empty">No open copy positions.</div>}
            </div>
          </section>

          <Decisions data={data} />

          {data.closed.length > 0 && (
            <section className="card flush">
              <div className="results-head"><h2 className="results-count">Closed positions <span className="small">{data.closed.length}</span></h2></div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Market</th><th>Wallet</th><th className="num">Result</th><th className="num">PnL</th><th className="num">Closed</th></tr></thead>
                  <tbody>
                    {data.closed.map((p) => (
                      <tr key={p.wallet + p.token}>
                        <td><span className="stack left">{p.title ?? "…"}<span className="sub">{p.outcome}</span></span></td>
                        <td className="mono">{shortAddr(p.wallet)}</td>
                        <td className="num">{p.payout == null ? "sold" : p.payout >= 0.5 ? "won" : "lost"}</td>
                        <td className={`num mono ${tone(p.pnl)}`}>{signedUsd(p.pnl)}</td>
                        <td className="num mono muted">{ago(p.closed_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>

        <aside className="bot-side">
          <SettingsCard s={data.settings} onSave={(body) => act.mutate({ path: "settings", body, method: "PUT" })} error={act.isError ? (act.error as Error).message : null} />
          <section className="filter-box pad">
            <h2 className="box-title">Decisions so far</h2>
            <ul className="tally">
              {Object.entries(data.counts).sort((x, y) => y[1] - x[1]).map(([k, v]) => <li key={k}><span>{k}</span><span className="mono">{v}</span></li>)}
              {Object.keys(data.counts).length === 0 && <li className="muted">None yet: waiting for a target fill.</li>}
            </ul>
          </section>
          <section className="filter-box pad">
            <h2 className="box-title">Events</h2>
            <ul className="events">
              {data.events.map((e, i) => (
                <li key={i}><span className="small muted mono">{clock(e.ts)}</span> {e.wallet && <span className="mono">{shortAddr(e.wallet)} </span>}{e.text}</li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </main>
  );
}

function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="tile">
      <span className="tile-label">{label}</span>
      <span className={`tile-value mono ${cls}`}>{value}</span>
      {sub && <span className="small muted">{sub}</span>}
    </div>
  );
}

function ResetButton({ onReset }: { onReset: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(t);
  }, [armed]);
  return armed ? (
    <button type="button" className="btn btn-sm btn-danger" onClick={() => { setArmed(false); onReset(); }}>Click again to wipe the paper account</button>
  ) : (
    <button type="button" className="btn btn-secondary btn-sm" onClick={() => setArmed(true)} title="Start over with a fresh paper account">Reset account</button>
  );
}

function SettingsCard({ s, onSave, error }: { s: BotSettings; onSave: (b: Partial<BotSettings>) => void; error: string | null }) {
  const [select, setSelect] = useState(s.select);
  const [stop, setStop] = useState(String(s.daily_stop * 100));
  const [streak, setStreak] = useState(String(s.streak_pause));
  useEffect(() => { setSelect(s.select); setStop(String(s.daily_stop * 100)); setStreak(String(s.streak_pause)); }, [s]);
  const changed = select !== s.select || Number(stop) / 100 !== s.daily_stop || Number(streak) !== s.streak_pause;
  return (
    <form className="filter-box pad settings" onSubmit={(e) => { e.preventDefault(); onSave({ select, daily_stop: Number(stop) / 100, streak_pause: Number(streak) }); }}>
      <h2 className="box-title">Bot settings</h2>
      <div className="radio-list" role="radiogroup" aria-label="Wallets to copy">
        <label className="check"><input type="radio" name="sel" checked={select === "threshold"} onChange={() => setSelect("threshold")} /><span className="box round" aria-hidden="true" />Copy wallets with safety ≥ 30</label>
        <label className="check"><input type="radio" name="sel" checked={select === "rank"} onChange={() => setSelect("rank")} /><span className="box round" aria-hidden="true" />Copy the top 10% by rank</label>
      </div>
      <label className="setting"><span className="field-label">Daily loss stop</span>
        <span className="affix"><input className="input range-input mono" inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} /><span className="unit">%</span></span></label>
      <label className="setting"><span className="field-label">Pause a wallet after</span>
        <span className="affix"><input className="input range-input mono" inputMode="numeric" value={streak} onChange={(e) => setStreak(e.target.value)} /><span className="unit">losses</span></span></label>
      <button type="submit" className="btn btn-primary btn-sm" disabled={!changed}>Save</button>
      {error && <span className="small loss" role="alert">{error}</span>}
      <p className="small muted">The bankroll is split equally between the wallets copied; ratio, minimum order and slippage come from your copy settings.</p>
    </form>
  );
}

function Decisions({ data }: { data: BotSnapshot }) {
  return (
    <section className="card flush">
      <div className="results-head"><h2 className="results-count">Decisions <span className="small">every target fill, newest first</span></h2></div>
      <div className="table-wrap">
        <table className="fills">
          <thead><tr><th>Time</th><th>Wallet</th><th>Market</th><th>Theirs</th><th>Bot</th><th className="num" title="Seconds from their block to the decision">After</th></tr></thead>
          <tbody>
            {data.decisions.map((d) => (
              <tr key={d.id}>
                <td className="mono muted">{clock(d.their.block_ts ?? d.ts)}</td>
                <td className="mono">{shortAddr(d.wallet)}</td>
                <td><span className="stack left">{d.title ?? "…"}<span className="sub">{d.outcome}</span></span></td>
                <td className="mono"><span className={d.their.side === "BUY" ? "profit" : "loss"}>{d.their.side === "BUY" ? "Buy" : "Sell"}</span> {compactUsd(d.their.usdc)} @ {cents(d.their.price)}</td>
                <td><DecisionText d={d} /></td>
                <td className="num mono small">{d.their.block_ts ? `${(d.decided_at - d.their.block_ts).toFixed(1)} s` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {data.decisions.length === 0 && <div className="table-empty">No target fill yet. Every fill of a watched wallet appears here with what the bot did and why.</div>}
      </div>
    </section>
  );
}

function DecisionText({ d }: { d: BotDecision }) {
  if (d.action === "skip" || d.action === "error") return <span className="small muted">{d.action === "error" ? "Error: " : "Skipped: "}{d.reason}</span>;
  const vs = d.vs_theirs == null ? "" : ` (${d.vs_theirs >= 0 ? "+" : "−"}${Math.abs(d.vs_theirs * 100).toFixed(1)}¢ vs theirs)`;
  if (d.action === "sell") {
    return (
      <span className="stack left">
        <span className="mono">Sold {(d.fraction! * 100).toFixed(0)}%: {d.shares?.toFixed(1)} sh for {compactUsd(d.usd)}{d.avg_price != null && ` @ ${cents(d.avg_price)}`}{vs}</span>
        {(d.unsold_shares ?? 0) > 0.01 && <span className="sub fail-text">{d.unsold_shares!.toFixed(1)} sh not sold above the floor</span>}
      </span>
    );
  }
  return (
    <span className="stack left">
      <span className="mono">Bought {compactUsd(d.usd)} @ {cents(d.avg_price)}{vs} at 1:{d.ratio}</span>
      <span className="sub">
        cap {cents(d.cap)}{d.trimmed_from ? ` · trimmed from ${compactUsd(d.trimmed_from)} to fit limits` : ""}
        {(d.unfilled ?? 0) > 0.005 && <span className="fail-text"> · {compactUsd(d.unfilled)} unfilled under the cap</span>}
      </span>
    </span>
  );
}

/** Equity over time: one line, the starting bankroll as a reference, hover for the value. */
function EquityCurve({ data }: { data: BotSnapshot }) {
  const pts = data.equity_curve;
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 160, P = 8;
  if (pts.length < 2) {
    return <section className="card"><h2>Equity</h2><p className="small muted">The curve starts after the first five minutes; one point every five minutes.</p></section>;
  }
  const t0 = pts[0].ts, t1 = pts[pts.length - 1].ts;
  const vals = pts.map((p) => p.equity).concat(data.account.bankroll);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const x = (t: number) => P + ((t - t0) / Math.max(1, t1 - t0)) * (W - 2 * P);
  const y = (v: number) => H - P - ((v - lo) / Math.max(0.01, hi - lo)) * (H - 2 * P);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)},${y(p.equity).toFixed(1)}`).join("");
  const h = hover != null ? pts[hover] : null;
  return (
    <section className="card">
      <div className="card-head"><h2>Equity</h2><span className="small muted">{h ? `${clock(h.ts)} · ${compactUsd(h.equity)} (cash ${compactUsd(h.cash)})` : `${compactUsd(lo)} – ${compactUsd(hi)}`}</span></div>
      <svg viewBox={`0 0 ${W} ${H}`} className="equity" role="img" aria-label={`Equity from ${compactUsd(pts[0].equity)} to ${compactUsd(pts[pts.length - 1].equity)}`}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const t = t0 + ((e.clientX - r.left) / r.width * W - P) / (W - 2 * P) * (t1 - t0);
          let best = 0;
          pts.forEach((p, i) => { if (Math.abs(p.ts - t) < Math.abs(pts[best].ts - t)) best = i; });
          setHover(best);
        }}>
        <line x1={P} x2={W - P} y1={y(data.account.bankroll)} y2={y(data.account.bankroll)} className="ref" />
        <path d={d} className="line" />
        {h && <><line x1={x(h.ts)} x2={x(h.ts)} y1={P} y2={H - P} className="cross" /><circle cx={x(h.ts)} cy={y(h.equity)} r={4} className="dot-mark" /></>}
      </svg>
      <p className="small muted">Dashed: the starting bankroll.</p>
    </section>
  );
}
