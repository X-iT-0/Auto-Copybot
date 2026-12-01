// Every wallet the model recommends for a bot, in priority order: the first 10 (the ones the bot watches), the rest behind Show more.
import { useState } from "react";
import { useRecommended } from "../../lib/api";
import { compactUsd, pct, signedPct, tone } from "../../lib/format";
import type { BotName, Recommended } from "../../lib/types";
import { ChevronIcon, WalletLink } from "../ui";

const SHOWN = 10; // recommendations shown before "Show more"

/** Every wallet the model recommends for this bot, highest priority first: 10 shown, the rest behind "Show more". */
export function RecommendedCard({ name, onAdd, busy }: { name: BotName; onAdd: (wallets: string[], on: boolean) => void; busy: boolean }) {
  const { data, error, isLoading } = useRecommended(name);
  const [more, setMore] = useState(false);
  const rows = data?.rows ?? [];
  const shown = more ? rows : rows.slice(0, SHOWN);
  const missing = rows.slice(0, SHOWN).filter((r) => !r.listed).map((r) => r.wallet);
  return (
    <section className="card flush" aria-labelledby="rec-title">
      <div className="results-head">
        <div>
          <h2 id="rec-title" className="results-count">Recommended wallets</h2>
          <p className="small muted">{data ? `${data.total.toLocaleString()} wallets fit this bot, in priority order. The bot watches the first ${SHOWN}; add any to copy it.` : "…"}</p>
        </div>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy || missing.length === 0} onClick={() => onAdd(missing, true)}
          title={`Add every one of the top ${SHOWN} not yet on the copy list`}>
          {missing.length ? `Add top ${SHOWN} (${missing.length})` : `Top ${SHOWN} on the list`}
        </button>
      </div>
      {error && <div className="banner" role="alert" style={{ margin: "0 16px 12px" }}>Couldn't load the recommendations: {(error as Error).message}</div>}
      <div className="table-wrap">
        <table className="rec-table">
          <thead>
            <tr>
              <th className="num">#</th><th>Wallet</th><th>Style</th>
              <th className="num" title="Chance that copying it for the next 14 days ends in profit, judged on its whole history (1¢ slippage)">Chance</th>
              <th className="num" title="Typical copy return per $ over the next 14 days">Typical</th>
              <th className="num" title="The old safe-fortnight model, 0–100 (what bot C ranks by)">Smooth</th>
              <th className="num" title="Share of the wallet's positions won, 90 days">Win 90d</th>
              <th className="num" title="Copy drawdown over 30 days, share of the bankroll">Drawdown</th>
              <th className="num" title="Buys per day, 30 days">Buys/day</th>
              <th className="num" title="The wallet's own cash on the chain (pUSD + USDC.e)">Cash</th>
              <th><span className="sr-only">Copy list</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map((s: Recommended) => (
              <tr key={s.wallet} className={s.priority <= SHOWN ? "watched" : ""}>
                <td className="num mono muted">{s.priority}</td>
                <td><WalletLink wallet={s.wallet} /></td>
                <td className="muted">{s.style ?? "—"}</td>
                <td className="num"><ChanceBar p={s.p_profit} /></td>
                <td className={`num mono ${tone(s.exp_ret)}`}>{signedPct(s.exp_ret)}</td>
                <td className="num mono">{s.p_safe?.toFixed(0) ?? "—"}</td>
                <td className="num mono">{s.win_rate90 == null ? "—" : pct(s.win_rate90, 0)}</td>
                <td className="num mono">{s.mdd == null ? "—" : pct(s.mdd, 1)}</td>
                <td className="num mono">{s.trades_day?.toFixed(1) ?? "—"}</td>
                <td className="num mono">{compactUsd(s.cash)}</td>
                <td className="num">
                  {s.listed ? <span className="badge ok" title="Already on this bot's copy list">On list</span> : (
                    <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => onAdd([s.wallet], true)} aria-label={`Add ${s.wallet} to the copy list`}>Add</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {isLoading && <div className="table-empty">Loading…</div>}
        {!isLoading && rows.length === 0 && <div className="table-empty">No recommendations yet: the model has no scored wallet that fits this bot.</div>}
      </div>
      {rows.length > SHOWN && (
        <button type="button" className="show-more" aria-expanded={more} onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `Show more · ${(rows.length - SHOWN).toLocaleString()} more by priority`} <ChevronIcon open={more} />
        </button>
      )}
    </section>
  );
}

function ChanceBar({ p }: { p: number | null | undefined }) {
  if (p == null) return <span className="mono">—</span>;
  return (
    <span className="chance" title={`${pct(p, 0)} chance of a profitable copy fortnight`}>
      <span className="chance-track" aria-hidden="true"><span className={p >= 0.6 ? "hi" : ""} style={{ width: `${Math.round(p * 100)}%` }} /></span>
      <span className="mono strong">{pct(p, 0)}</span>
    </span>
  );
}
