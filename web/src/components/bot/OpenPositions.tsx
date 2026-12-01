// Sidebar: every open copy position of a bot, entry vs current price on a 0-100¢ scale, biggest first.
import { profileUrl } from "../../lib/api";
import { ago, cents, compactUsd, pct, shortAddr, signedPct, signedUsd, tone } from "../../lib/format";
import type { BotSnapshot } from "../../lib/types";

/** Every open copy position of this bot, with entry vs mark on a 0–100¢ scale, biggest first. */
export function OpenPositions({ data }: { data: BotSnapshot }) {
  const rows = data.wallets.flatMap((w) => w.open.map((p) => ({ ...p, wallet: w.wallet }))).sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
  const cost = rows.reduce((s, p) => s + p.cost + p.fees, 0);
  const value = rows.reduce((s, p) => s + (p.value ?? 0), 0);
  const unreal = rows.reduce((s, p) => s + (p.unrealized ?? 0), 0);
  return (
    <section className="card side-card" aria-labelledby="open-title">
      <div className="side-card-head">
        <h2 id="open-title">Open positions <span className="count-pill">{rows.length}</span></h2>
      </div>
      <dl className="side-sum">
        <div><dt>Cost</dt><dd className="mono">{compactUsd(cost)}</dd></div>
        <div><dt>Value</dt><dd className="mono">{compactUsd(value)}</dd></div>
        <div><dt>Unrealized</dt><dd className={`mono ${tone(unreal)}`}>{signedUsd(unreal)}</dd></div>
        <div><dt>Of equity</dt><dd className="mono">{pct(data.equity ? value / data.equity : 0, 0)}</dd></div>
      </dl>
      {rows.length === 0 && <p className="small muted">No open positions. New copies appear here the moment a listed wallet buys.</p>}
      <ul className="pos-list">
        {rows.map((p) => {
          const entry = p.shares ? (p.cost + p.fees) / p.shares : 0;
          const mark = p.mark_now ?? 0;
          const ret = p.cost + p.fees ? (p.unrealized ?? 0) / (p.cost + p.fees) : 0;
          return (
            <li key={p.token} className="pos-item">
              <div className="pos-top">
                <span className="pos-title" title={p.title ?? ""}>{p.title ?? "…"}</span>
                <span className={`mono strong ${tone(p.unrealized)}`}>{signedUsd(p.unrealized)}</span>
              </div>
              <div className="pos-meta">
                <span className={`chip outcome ${/^(yes|up|over)/i.test(p.outcome ?? "") ? "yes" : /^(no|down|under)/i.test(p.outcome ?? "") ? "no" : ""}`}>{p.outcome ?? "—"}</span>
                <span className="small mono">{p.shares.toFixed(1)} sh</span>
                <span className={`small mono ${tone(ret)}`}>{signedPct(ret)}</span>
                <span className="small">{ago(p.opened_at)}</span>
              </div>
              <div className="price-scale" title={`Entry ${cents(entry)} · now ${cents(mark)}`} aria-label={`Entry ${cents(entry)}, now ${cents(mark)}`}>
                <span className={`price-span ${mark >= entry ? "up" : "down"}`} style={{ left: `${Math.min(entry, mark) * 100}%`, width: `${Math.abs(mark - entry) * 100}%` }} />
                <span className="price-tick entry" style={{ left: `${entry * 100}%` }} />
                <span className="price-tick mark" style={{ left: `${mark * 100}%` }} />
              </div>
              <div className="pos-foot small">
                <span>entry <span className="mono">{cents(entry)}</span> → now <span className="mono">{cents(mark)}</span></span>
                <span>cost <span className="mono">{compactUsd(p.cost + p.fees)}</span> · value <span className="mono">{compactUsd(p.value)}</span></span>
              </div>
              <div className="pos-foot small"><span>copying <a className="mono" href={profileUrl(p.wallet)} target="_blank" rel="noreferrer">{shortAddr(p.wallet)}</a></span></div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
