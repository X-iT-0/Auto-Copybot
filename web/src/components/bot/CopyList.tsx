// A bot's copy list: one row per wallet it copies or still holds, opening to that wallet's positions and every decision.
import { Fragment, useState } from "react";
import { ago, cents, clock, compactUsd, pct, ratioText, signedCents, signedPct, signedUsd, tone } from "../../lib/format";
import type { BotDecision, BotPosition, BotSnapshot, BotWallet } from "../../lib/types";
import { ChevronIcon, WalletLink } from "../ui";

function statusOf(w: BotWallet) {
  if (w.paused) return <span className="badge bad" title={w.paused.reason}>Paused</span>;
  if (!w.listed) return <span className="badge mid" title="Not on the copy list: open copies are held and their sells followed, no new buys">Holding</span>;
  if (w.excluded.length) return <span className="badge bad" title="Fails a hard rule in today's model run: buys are skipped">Fails {w.excluded.join(", ")}</span>;
  return <span className="badge ok">Copying</span>;
}

/** One row per wallet the bot copies (or still holds), expandable to its positions and decisions. */
export function CopyList({ data, onList, onResume, busy }: { data: BotSnapshot; onList: (w: string[], on: boolean) => void; onResume: (w: string) => void; busy: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <section className="card flush" aria-labelledby="list-title">
      <div className="results-head">
        <div>
          <h2 id="list-title" className="results-count">Copy list</h2>
          <p className="small muted">{data.list.length} wallets · {compactUsd(data.settings.per_wallet)} each · ratios 1:1 to 1:{data.settings.max_ratio}. Click a row for its positions and decisions.</p>
        </div>
      </div>
      <div className="table-wrap">
        <table className="copy-table">
          <thead>
            <tr>
              <th><span className="sr-only">Expand</span></th><th>Wallet</th><th>Ratio · share</th>
              <th className="num" title="Chance of profit, from the model">Chance</th>
              <th className="num" title="Realized + unrealized">PnL</th>
              <th className="num">In use</th>
              <th className="num">Open · closed</th>
              <th className="num" title="Share of their buying (in $) the copy bought">Copied</th>
              <th className="num" title="Average fill price minus their price, on buys">Fill vs theirs</th>
              <th className="num">Streak</th>
              <th><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {data.wallets.map((w) => {
              const isOpen = open === w.wallet;
              return (
                <Fragment key={w.wallet}>
                  <tr className={`expandable${isOpen ? " open" : ""}`} onClick={(e) => { if (!(e.target as HTMLElement).closest("a,button:not(.row-toggle)")) setOpen(isOpen ? null : w.wallet); }}>
                    <td className="toggle-cell"><button type="button" className="icon-btn row-toggle" aria-expanded={isOpen} aria-label={`${isOpen ? "Hide" : "Show"} positions of ${w.wallet}`}><ChevronIcon open={isOpen} /></button></td>
                    <td>
                      <span className="stack left">
                        <span className="wallet-line"><WalletLink wallet={w.wallet} /> {statusOf(w)}</span>
                        <span className="sub">{w.style ?? "—"} style · wallet cash {compactUsd(w.cash)}</span>
                      </span>
                    </td>
                    <td className="mono">{w.ratio ? `${ratioText(w.ratio)} · ${compactUsd(w.budget)}` : "—"}</td>
                    <td className="num mono">{w.p_profit == null ? "—" : pct(w.p_profit, 0)}</td>
                    <td className="num"><span className="stack"><span className={`mono strong ${tone(w.pnl)}`}>{signedUsd(w.pnl)}</span><span className="sub">open {signedUsd(w.unrealized)}</span></span></td>
                    <td className="num mono">{compactUsd(w.exposure)}</td>
                    <td className="num mono">{w.open_n} · {w.closed_n}{w.closed_n ? <span className="sub"> ({w.won} won)</span> : null}</td>
                    <td className="num mono">{w.copied_share == null ? "—" : pct(w.copied_share, 0)}</td>
                    <td className="num mono">{signedCents(w.avg_slip)}</td>
                    <td className={`num mono ${w.streak >= 3 ? "loss" : ""}`}>{w.streak}</td>
                    <td className="num">
                      {w.paused ? <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => onResume(w.wallet)}>Resume</button>
                        : w.listed ? <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => onList([w.wallet], false)} title="No new buys; open copies still follow its sells">Remove</button>
                        : <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => onList([w.wallet], true)}>Add</button>}
                    </td>
                  </tr>
                  {isOpen && (
                    <tr className="detail-row">
                      <td colSpan={11}>
                        <WalletDetail w={w} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        {data.wallets.length === 0 && <div className="table-empty">The copy list is empty. Add wallets from the recommendations above.</div>}
      </div>
    </section>
  );
}

function WalletDetail({ w }: { w: BotWallet }) {
  return (
    <div className="wallet-detail-body">
      {w.paused && <p className="small fail-text">{w.paused.reason}</p>}
      <dl className="wallet-stats">
        <div><dt>Buys · sells · skips</dt><dd className="mono">{w.buys} · {w.sells} · {w.skips}</dd></div>
        <div><dt>Spent</dt><dd className="mono">{compactUsd(w.spent)}</dd></div>
        <div><dt>Realized</dt><dd className={`mono ${tone(w.realized)}`}>{signedUsd(w.realized)}</dd></div>
        <div><dt title="Their buys that came out under the minimum order at this ratio">Under $1</dt><dd className="mono">{w.under_min} of {w.their_buys}{w.under_min_share == null ? "" : ` (${pct(w.under_min_share)} of $)`}</dd></div>
        <div><dt>Typical return</dt><dd className={`mono ${tone(w.exp_ret)}`}>{signedPct(w.exp_ret)}</dd></div>
      </dl>
      {w.open.length > 0 && <Positions rows={w.open} open />}
      {w.closed.length > 0 && <Positions rows={w.closed} />}
      {w.decisions.length > 0 && <Decisions rows={w.decisions} />}
      {!w.open.length && !w.closed.length && !w.decisions.length && <p className="small muted">No fills of this wallet since it joined the list.</p>}
    </div>
  );
}

function Positions({ rows, open = false }: { rows: BotPosition[]; open?: boolean }) {
  return (
    <table className="inner">
      <caption>{open ? "Open positions" : "Closed positions"}</caption>
      <thead>
        {open
          ? <tr><th>Market</th><th className="num">Shares</th><th className="num">Cost</th><th className="num">Mark</th><th className="num">Value</th><th className="num">Unrealized</th><th className="num">Opened</th></tr>
          : <tr><th>Market</th><th className="num">Result</th><th className="num">PnL</th><th className="num">Closed</th></tr>}
      </thead>
      <tbody>
        {rows.map((p) => open ? (
          <tr key={p.token}>
            <td><span className="stack left">{p.title ?? "…"}<span className="sub">{p.outcome}</span></span></td>
            <td className="num mono">{p.shares.toFixed(1)}</td>
            <td className="num mono">{compactUsd(p.cost + p.fees)}</td>
            <td className="num mono">{cents(p.mark_now)}</td>
            <td className="num mono">{compactUsd(p.value)}</td>
            <td className={`num mono ${tone(p.unrealized)}`}>{signedUsd(p.unrealized)}</td>
            <td className="num mono muted">{ago(p.opened_at)}</td>
          </tr>
        ) : (
          <tr key={p.token}>
            <td><span className="stack left">{p.title ?? "…"}<span className="sub">{p.outcome}</span></span></td>
            <td className="num">{p.payout == null ? <span className="badge mid">sold</span> : p.payout >= 0.5 ? <span className="badge ok">won</span> : <span className="badge bad">lost</span>}</td>
            <td className={`num mono ${tone(p.pnl)}`}>{signedUsd(p.pnl)}</td>
            <td className="num mono muted">{ago(p.closed_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Decisions({ rows }: { rows: BotDecision[] }) {
  return (
    <table className="inner fills">
      <caption>Recent decisions</caption>
      <thead><tr><th>Time</th><th>Market</th><th>Theirs</th><th>Bot</th><th className="num" title="Seconds from their block to the decision">After</th></tr></thead>
      <tbody>
        {rows.map((d) => (
          <tr key={d.id}>
            <td className="mono muted">{clock(d.their.block_ts ?? d.ts)}</td>
            <td><span className="stack left">{d.title ?? "…"}<span className="sub">{d.outcome}</span></span></td>
            <td className="mono"><span className={d.their.side === "BUY" ? "profit" : "loss"}>{d.their.side === "BUY" ? "Buy" : "Sell"}</span> {compactUsd(d.their.usdc)} @ {cents(d.their.price)}</td>
            <td><DecisionText d={d} /></td>
            <td className="num mono small">{d.their.block_ts ? `${(d.decided_at - d.their.block_ts).toFixed(1)} s` : "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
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
        cap {cents(d.cap)}{d.trimmed_from ? ` · cut from ${compactUsd(d.trimmed_from)} by ${d.trimmed_by ?? "the limits"}` : ""}
        {(d.unfilled ?? 0) > 0.005 && <span className="fail-text"> · {compactUsd(d.unfilled)} unfilled under the cap</span>}
      </span>
    </span>
  );
}
