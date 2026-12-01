// The Paper bot page: pick one of three bots; its numbers, equity, recommendations, copy list, and a sidebar with open positions.
import { useSearchParams } from "react-router-dom";
import { AccountCard } from "../components/account/AccountCard";
import { Activity } from "../components/bot/Activity";
import { ResetButton, SettingsCard } from "../components/bot/BotSettings";
import { CopyList } from "../components/bot/CopyList";
import { EquityChart } from "../components/bot/EquityChart";
import { OpenPositions } from "../components/bot/OpenPositions";
import { RecommendedCard } from "../components/bot/RecommendedCard";
import { Tile } from "../components/ui";
import { useAuth, useBot, useBotAction, useBots } from "../lib/api";
import { ago, compactUsd, pct, signedCents, signedPct, signedUsd, tone, usd } from "../lib/format";
import type { BotName, MyAccount } from "../lib/types";

const NAMES: BotName[] = ["a", "b", "c"];

/** Three paper bots, one selected at a time: a = max return, b = return with guards, c = smooth. */
export default function Bot() {
  const [params, setParams] = useSearchParams();
  const name = (NAMES.includes(params.get("bot") as BotName) ? params.get("bot") : "a") as BotName;
  const bots = useBots();
  const act = useBotAction(name);
  const killed = bots.data?.killed ?? false;

  return (
    <main className="main wide bot-page">
      <div className="page-head">
        <div>
          <span className="eyebrow">Paper trading · no real orders</span>
          <h1>Paper bots</h1>
          <p>
            Three bots copy the same live fills, each from its own copy list with its own simulated account, so the three ways of choosing wallets can be compared on real
            fills. No bet is ever all-in: every buy is capped by the wallet's share, the per-buy and per-market limits, and a cash reserve.
          </p>
        </div>
        <button type="button" className={`btn btn-sm ${killed ? "btn-danger-on" : "btn-danger"}`} aria-pressed={killed} disabled={act.isPending || !bots.data}
          onClick={() => act.mutate({ path: "kill", body: { on: !killed } })}
          title={killed ? "Orders are stopped for every bot. Click to allow them again." : "Stop all new orders of every bot now (also: python -m wallet_tracker bot --kill)"}>
          <span className={`dot ${killed ? "off" : "on"}`} aria-hidden="true" />
          {killed ? "Kill switch ON · release" : "Kill switch (all bots)"}
        </button>
      </div>

      {bots.error && <div className="banner" role="alert">Couldn't load the bots: {(bots.error as Error).message}</div>}

      <div className="bot-switch" role="tablist" aria-label="Paper bots">
        {NAMES.map((n) => {
          const b = bots.data?.bots.find((x) => x.name === n);
          return (
            <button key={n} type="button" role="tab" className="bot-card" aria-selected={n === name} onClick={() => setParams({ bot: n })} title={b?.description}>
              <span className="bot-letter mono" aria-hidden="true">{n.toUpperCase()}</span>
              <span className="bot-card-main">
                <span className="bot-card-label">{b?.label ?? "…"}</span>
                <span className="small">{b ? `${b.listed} wallets on the list` : "—"}</span>
              </span>
              <span className="bot-card-num">
                <span className="mono strong">{b ? usd(b.equity) : "…"}</span>
                <span className={`small mono ${tone(b?.pnl)}`}>{b ? signedUsd(b.pnl) : ""}</span>
              </span>
            </button>
          );
        })}
      </div>

      <BotView key={name} name={name} myAccount={bots.data?.my_account} />
    </main>
  );
}

function BotView({ name, myAccount }: { name: BotName; myAccount: MyAccount | undefined }) {
  const { data, error, isLoading } = useBot(name);
  const auth = useAuth();
  const act = useBotAction(name);
  if (isLoading) return <p className="muted">Loading bot {name.toUpperCase()}…</p>;
  if (error || !data) return <div className="banner" role="alert">Couldn't load bot {name.toUpperCase()}: {(error as Error)?.message}</div>;
  const a = data.account;
  const list = (wallets: string[], on: boolean) => act.mutate({ path: "list", body: { wallets, on } });
  const opens = data.wallets.reduce((s, w) => s + w.open_n, 0);
  const closed = data.wallets.reduce((s, w) => s + w.closed_n, 0);
  const won = data.wallets.reduce((s, w) => s + w.won, 0);
  const today = data.equity - a.day_start_equity;

  return (
    <>
      <div className="bot-head">
        <p className="small muted"><strong>{data.label}.</strong> {data.description} Started {ago(a.started_at)} with {compactUsd(a.bankroll)}.</p>
        <ResetButton onReset={() => act.mutate({ path: "reset", body: { confirm: "reset" } })} />
      </div>

      {(data.killed || a.day_stopped) && (
        <div className="banner" role="alert">
          {data.killed ? "Kill switch is on: no orders are placed, sells are not followed." : "Daily loss stop hit: no new buys until 00:00 UTC."}
        </div>
      )}
      {act.isError && <div className="banner" role="alert">{(act.error as Error).message}</div>}

      <section className="tiles kpis" aria-label="Account">
        <Tile label="Equity" value={usd(data.equity)} sub={`${signedUsd(data.pnl)} since start (${signedPct(data.pnl / a.bankroll)})`} cls={tone(data.pnl)} big />
        <Tile label="Cash" value={usd(a.cash)} sub={`${compactUsd(data.exposure)} in ${opens} open`} />
        <Tile label="Realized" value={signedUsd(data.realized)} sub={closed ? `${won} of ${closed} won` : "nothing closed yet"} cls={tone(data.realized)} />
        <Tile label="Unrealized" value={signedUsd(data.unrealized)} sub="marked at the best bid" cls={tone(data.unrealized)} />
        <Tile label="Today" value={signedUsd(today)} sub={`stop at −${compactUsd(data.settings.daily_stop * a.bankroll)}`} cls={tone(today)} />
        <Tile label="Fills vs theirs" value={signedCents(data.slippage.avg_vs_theirs)}
          sub={data.slippage.fill_rate == null ? "no copies yet" : `${pct(data.slippage.fill_rate, 0)} of wanted $ filled · ${data.slippage.n} buys`} />
      </section>

      <div className="bot-grid">
        <div className="bot-main">
          <EquityChart data={data} />
          <RecommendedCard name={name} onAdd={list} busy={act.isPending} />
          <CopyList data={data} onList={list} onResume={(w) => act.mutate({ path: "resume", body: { wallet: w } })} busy={act.isPending} />
          <Activity data={data} />
        </div>

        <aside className="bot-side" aria-label="Account and open positions">
          <AccountCard user={auth.data?.user} mine={myAccount} />
          <OpenPositions data={data} />
          <SettingsCard s={data.settings} onSave={(body) => act.mutate({ path: "settings", body, method: "PUT" })} />
        </aside>
      </div>
    </>
  );
}
