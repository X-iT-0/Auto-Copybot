import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { CopyButton, ExternalIcon } from "../components/ui";
import { profileUrl, useLive, useLivePin } from "../lib/api";
import { ago, compactUsd, shortAddr } from "../lib/format";
import type { LiveDelays, LiveFill, LiveTarget, LiveTokenView } from "../lib/types";

const cents = (x: number | null | undefined, d = 1) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(d)}¢`);
const clock = (ts: number | null | undefined) => (ts ? new Date(ts * 1000).toLocaleTimeString([], { hour12: false }) : "—");
const secs = (x: number | null | undefined) => (x === null || x === undefined ? "—" : `${x.toFixed(1)} s`);

/** Live fills and the focused token's book, pushed by /ws/live. Reconnects by itself. */
export function useLiveSocket(token: string | null, initial: LiveFill[] | undefined) {
  const [fills, setFills] = useState<Map<string, LiveFill>>(new Map());
  const [view, setView] = useState<LiveTokenView | null>(null);
  const [delays, setDelays] = useState<LiveDelays | null>(null);
  const [connected, setConnected] = useState(false);
  const ws = useRef<WebSocket | null>(null);
  const tokenRef = useRef(token);
  tokenRef.current = token;

  useEffect(() => {
    if (!initial) return;
    setFills((prev) => {
      const next = new Map(prev);
      for (const f of initial) next.set(f.id, { ...next.get(f.id), ...f });
      return next;
    });
  }, [initial]);

  useEffect(() => {
    let closed = false;
    let retry: number | undefined;
    const open = () => {
      if (typeof WebSocket === "undefined") return;
      const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/live`);
      ws.current = s;
      s.onopen = () => {
        setConnected(true);
        if (tokenRef.current) s.send(JSON.stringify({ token: tokenRef.current }));
      };
      s.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type === "fills") {
          setDelays(m.delays);
          setFills((prev) => {
            const next = new Map(prev);
            for (const f of m.fills as LiveFill[]) next.set(f.id, { ...next.get(f.id), ...f });
            return next;
          });
        } else if (m.type === "token" && m.token === tokenRef.current) {
          setView(m as LiveTokenView);
        }
      };
      s.onclose = () => {
        setConnected(false);
        if (!closed) retry = window.setTimeout(open, 2000);
      };
    };
    open();
    return () => {
      closed = true;
      window.clearTimeout(retry);
      ws.current?.close();
    };
  }, []);

  useEffect(() => {
    setView(null);
    if (ws.current?.readyState === 1) ws.current.send(JSON.stringify({ token }));
  }, [token]);

  const list = useMemo(() => [...fills.values()].sort((a, b) => (b.block_ts ?? 0) - (a.block_ts ?? 0)), [fills]);
  return { fills: list, view, delays, connected };
}

export default function Live() {
  const [params, setParams] = useSearchParams();
  const set = useCallback((k: string, v: string | null) => setParams((p) => {
    const n = new URLSearchParams(p);
    if (v) n.set(k, v); else n.delete(k);
    return n;
  }, { replace: true }), [setParams]);
  const { data, error } = useLive();
  const wallet = params.get("w") ?? data?.targets[0]?.wallet ?? null;
  const target = data?.targets.find((t) => t.wallet === wallet) ?? null;
  const token = params.get("t") ?? target?.positions[0]?.token ?? null;
  const { fills, view, delays, connected } = useLiveSocket(token, data?.fills);
  const [onlySelected, setOnlySelected] = useState(false);
  const shown = onlySelected && wallet ? fills.filter((f) => f.wallet === wallet) : fills;
  const d = delays ?? data?.delays;
  const lastBuy = fills.find((f) => f.token === token && f.side === "BUY");

  return (
    <main className="main wide live-page">
      <div className="page-head">
        <div>
          <h1>Live</h1>
          <p>
            The COPY-M0112 target wallets as they trade: each fill seen on-chain, the order book of the market, and what a copy would have paid at that moment.
            Read-only: no orders are placed until stage 3.
          </p>
        </div>
      </div>
      {error && <div className="banner" role="alert">Couldn't load the live view: {(error as Error).message}</div>}

      <div className="live-status" role="status">
        <Chip ok={!!data?.chain.polled_at && !data.chain.error} label="Chain"
          text={data?.chain.block ? `block ${data.chain.block.toLocaleString()} · polled ${ago(data.chain.polled_at)}` : "starting"} title={data?.chain.error ?? "Fill events read from the Polygon node every 1.5 s"} />
        <Chip ok={connected} label="Page" text={connected ? "streaming" : "reconnecting"} title="This page's connection to the live view" />
        <Chip ok={!!data?.ws.connected} label="Order books" text={data?.ws.connected ? `${data.ws.tokens} markets` : "connecting"} title={data?.ws.error ?? "Polymarket market websocket"} />
        <Chip ok label="Seen on-chain" text={d?.chain_median_s != null ? `median ${secs(d.chain_median_s)} after the block (${d.chain_n})` : "no fills yet"}
          title="How long after a fill's block the live view knew about it" />
        <Chip ok label="Data API" text={d?.api_median_s != null ? `median ${secs(d.api_median_s)} (${d.api_n})` : "no fills yet"} title="How long after the block Polymarket's Data API showed the same fill" />
      </div>

      <div className="live-grid">
        <aside className="card flush" aria-label="Target wallets">
          <div className="results-head"><h2 className="results-count">Targets <span className="small">{data ? data.targets.length : "…"}</span></h2></div>
          <ul className="live-targets">
            {data?.targets.map((t) => (
              <TargetItem key={t.wallet} t={t} selected={t.wallet === wallet} pinned={data.pins.includes(t.wallet)}
                onSelect={() => { set("w", t.wallet); set("t", null); }} />
            ))}
            {data && data.targets.length === 0 && <li className="muted small pad">No target right now. Pin a wallet below to watch it.</li>}
          </ul>
          <PinForm />
          {data && <p className="small muted pad">Watching the "Copy" wallets under threshold 30 and the top {data.top}% by rank (safety ≥ {data.cutoff?.toFixed(1) ?? "—"}), plus pinned ones.</p>}
        </aside>

        <section className="live-middle">
          <section className="card flush">
            <div className="results-head">
              <h2 className="results-count">
                {target ? <>Open positions · <span className="mono">{shortAddr(target.wallet)}</span></> : "Open positions"}
                {target && <span className="small"> · copy at 1:{fmtN(target.n)}</span>}
              </h2>
            </div>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Market</th><th className="num">Shares</th><th className="num">Avg</th><th className="num">Now</th><th className="num">Value</th><th className="num">PnL</th></tr></thead>
                <tbody>
                  {target?.positions.map((p) => (
                    <tr key={p.token} className={`expandable${p.token === token ? " open" : ""}`} onClick={() => set("t", p.token)} aria-selected={p.token === token}>
                      <td><span className="stack left">{p.title}<span className="sub">{p.outcome}</span></span></td>
                      <td className="num mono">{p.size?.toLocaleString(undefined, { maximumFractionDigits: 0 }) ?? "—"}</td>
                      <td className="num mono">{cents(p.avg_price)}</td>
                      <td className="num mono">{cents(p.cur_price)}</td>
                      <td className="num mono">{compactUsd(p.value)}</td>
                      <td className={`num mono ${(p.pnl ?? 0) >= 0 ? "profit" : "loss"}`}>{compactUsd(p.pnl, { signed: true })}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {target && target.positions.length === 0 && <div className="table-empty">No open positions right now. Their next buy will show up below the moment it is on-chain.</div>}
            </div>
          </section>

          <section className="card flush">
            <div className="results-head">
              <h2 className="results-count">Target fills <span className="small">{shown.length}</span></h2>
              <label className="check small"><input type="checkbox" checked={onlySelected} onChange={(e) => setOnlySelected(e.target.checked)} /><span className="box" aria-hidden="true" />Selected wallet only</label>
            </div>
            <div className="table-wrap">
              <table className="fills">
                <thead>
                  <tr>
                    <th>Time</th><th>Wallet</th><th>Market</th><th>Side</th><th className="num">Price</th><th className="num">Their $</th>
                    <th className="num" title="What a copy at this wallet's ratio would have paid against the order book when the fill was seen">Your copy</th>
                    <th className="num" title="Seen on-chain / in the Data API, seconds after the block">Seen after</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.slice(0, 100).map((f) => (
                    <tr key={f.id} className={`expandable${f.token === token ? " open" : ""}`} onClick={() => { set("w", f.wallet); set("t", f.token); }}>
                      <td className="mono muted">{clock(f.block_ts)}</td>
                      <td className="mono">{shortAddr(f.wallet)}</td>
                      <td><span className="stack left">{f.title ?? "…"}<span className="sub">{f.outcome}</span></span></td>
                      <td className={f.side === "BUY" ? "profit" : "loss"}>{f.side === "BUY" ? "Buy" : "Sell"}</td>
                      <td className="num mono">{cents(f.price)}</td>
                      <td className="num mono">{compactUsd(f.usdc)}</td>
                      <td className="num"><CopyCell f={f} /></td>
                      <td className="num mono small">
                        {f.chain_at && f.block_ts ? secs(f.chain_at - f.block_ts) : "—"} / {f.api_at && f.block_ts ? secs(f.api_at - f.block_ts) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {shown.length === 0 && <div className="table-empty">No fills yet. Fills of the target wallets appear here within a few seconds of their block.</div>}
            </div>
          </section>
        </section>

        <section className="card flush live-book" aria-label="Order book">
          <div className="results-head">
            <h2 className="results-count">
              <span className="stack left">{view?.title ?? (token ? "Order book" : "Pick a position or a fill")}<span className="sub">{view?.outcome}</span></span>
            </h2>
          </div>
          {token && <Ladder view={view} cap={lastBuy?.copy?.cap ?? null} entry={target?.positions.find((p) => p.token === token)?.avg_price ?? null} />}
          {view && <Tape view={view} />}
        </section>
      </div>
    </main>
  );
}

function fmtN(n: number) {
  return n >= 100 ? Math.round(n).toLocaleString() : n >= 10 ? n.toFixed(0) : String(Math.round(n * 10) / 10);
}

function Chip({ ok, label, text, title }: { ok: boolean; label: string; text: string; title?: string }) {
  return (
    <span className="chip" title={title}>
      <span className={`dot ${ok ? "on" : "off"}`} aria-hidden="true" />
      <span className="chip-label">{label}</span> {text}
    </span>
  );
}

function TargetItem({ t, selected, pinned, onSelect }: { t: LiveTarget; selected: boolean; pinned: boolean; onSelect: () => void }) {
  const pin = useLivePin();
  return (
    <li className={`live-target${selected ? " selected" : ""}`}>
      <button type="button" className="live-target-main" onClick={onSelect} aria-pressed={selected} aria-label={`Show ${t.wallet}`}>
        <span className="mono">{shortAddr(t.wallet)}</span>
        <span className="small muted">
          {t.safety != null ? `safety ${t.safety.toFixed(0)} · ` : ""}1:{fmtN(t.n)} · {t.positions.length} open{t.last_fill ? ` · last fill ${ago(t.last_fill)}` : ""}
        </span>
        <span className="why">{t.why.map((w) => <span key={w} className="badge mid">{w}</span>)}</span>
      </button>
      <span className="live-target-tools">
        <a href={profileUrl(t.wallet)} target="_blank" rel="noopener noreferrer" className="icon-btn" title={`Open ${t.wallet} on future.news`} aria-label={`Open ${t.wallet} on future.news`}><ExternalIcon /></a>
        <CopyButton text={t.wallet} />
        {pinned && <button type="button" className="link-btn small" onClick={() => pin.mutate({ wallet: t.wallet, pinned: false })}>Unpin</button>}
      </span>
    </li>
  );
}

function PinForm() {
  const pin = useLivePin();
  const [w, setW] = useState("");
  const valid = /^0x[0-9a-fA-F]{40}$/.test(w.trim());
  return (
    <form className="pad pin-form" onSubmit={(e) => { e.preventDefault(); if (valid) pin.mutate({ wallet: w.trim(), pinned: true }, { onSuccess: () => setW("") }); }}>
      <label className="field-label" htmlFor="pin">Watch another wallet</label>
      <span className="pin-row">
        <input id="pin" className="input mono" placeholder="0x…" value={w} onChange={(e) => setW(e.target.value)} aria-invalid={w !== "" && !valid} />
        <button type="submit" className="btn btn-secondary btn-sm" disabled={!valid || pin.isPending}>Pin</button>
      </span>
      {pin.isError && <span className="small loss" role="alert">{(pin.error as Error).message}</span>}
    </form>
  );
}

function CopyCell({ f }: { f: LiveFill }) {
  const c = f.copy;
  if (!c) return <span className="muted">—</span>;
  if (c.follow) return <span className="small muted" title={c.follow}>follow sell</span>;
  if (c.skip) return <span className="small muted" title={c.skip}>skip</span>;
  const title = `Wanted ${compactUsd(c.want_usd)} (their $ ÷ ${fmtN(c.n ?? 1)}), cap ${cents(c.cap)}; filled ${compactUsd(c.filled_usd)}` +
    (c.avg_price != null ? ` at ${cents(c.avg_price)} avg` : "") + ((c.unfilled_usd ?? 0) > 0.005 ? `, ${compactUsd(c.unfilled_usd)} left under the cap` : "");
  return (
    <span className="stack" title={title}>
      <span className="mono">{compactUsd(c.filled_usd)}{c.avg_price != null && <> @ {cents(c.avg_price)}</>}</span>
      <span className="sub">
        {c.vs_theirs != null ? `${c.vs_theirs >= 0 ? "+" : "−"}${Math.abs(c.vs_theirs * 100).toFixed(1)}¢ vs theirs` : ""}
        {(c.unfilled_usd ?? 0) > 0.005 && <span className="fail-text"> · {compactUsd(c.unfilled_usd)} unfilled</span>}
      </span>
    </span>
  );
}

/** Asks above (best nearest the middle), bids below; bar = size at that price relative to the largest level shown. */
function Ladder({ view, cap, entry }: { view: LiveTokenView | null; cap: number | null; entry: number | null }) {
  if (!view?.book) return <div className="table-empty">Loading the order book…</div>;
  const { bids, asks, best_bid, best_ask } = view.book;
  const max = Math.max(1, ...bids.map((b) => b[1]), ...asks.map((a) => a[1]));
  const row = (side: "ask" | "bid", [p, s]: [number, number]) => (
    <tr key={`${side}${p}`} className={`lvl ${side}${cap != null && Math.abs(p - cap) < 0.0005 ? " cap" : ""}${entry != null && Math.abs(p - entry) < 0.005 ? " entry" : ""}`}
      title={`${side === "ask" ? "Sell" : "Buy"} orders: ${s.toLocaleString()} shares at ${cents(p)} (${compactUsd(p * s)})`}>
      <td className="num mono">{cents(p)}</td>
      <td className="num mono">{s.toLocaleString(undefined, { maximumFractionDigits: 0 })}</td>
      <td className="num mono muted">{compactUsd(p * s)}</td>
      <td className="bar-cell"><span className={`depth ${side}`} style={{ width: `${(s / max) * 100}%` }} /></td>
    </tr>
  );
  return (
    <div className="ladder">
      <table>
        <thead><tr><th className="num">Price</th><th className="num">Shares</th><th className="num">Value</th><th><span className="sr-only">Depth</span></th></tr></thead>
        <tbody>
          {[...asks].reverse().map((a) => row("ask", a))}
          <tr className="spread"><td colSpan={4} className="small muted">
            {best_bid != null && best_ask != null ? `spread ${cents(best_ask - best_bid)} · mid ${cents((best_ask + best_bid) / 2)}` : "one-sided book"}
            {cap != null && <> · copy cap {cents(cap)}</>}
            {entry != null && <> · their avg {cents(entry)}</>}
          </td></tr>
          {bids.map((b) => row("bid", b))}
        </tbody>
      </table>
      <p className="small muted">Updated {view.book.ts ? ago(view.book.ts) : "—"}. Outlined row: the copy price cap of the latest target buy; dotted: their average entry.</p>
    </div>
  );
}

function Tape({ view }: { view: LiveTokenView }) {
  return (
    <div className="tape">
      <h3 className="box-title">Trades</h3>
      <table>
        <tbody>
          {view.tape.map((t, i) => (
            <tr key={`${t.tx}${i}`} className={t.target ? "target" : ""} title={t.target ? "A target wallet's trade" : undefined}>
              <td className="mono muted">{clock(t.ts)}</td>
              <td className={t.side === "BUY" ? "profit" : "loss"}>{t.side === "BUY" ? "Buy" : "Sell"}</td>
              <td className="num mono">{cents(t.price)}</td>
              <td className="num mono">{t.size.toLocaleString(undefined, { maximumFractionDigits: 0 })}</td>
              <td className="small">{t.target ? "target" : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {view.tape.length === 0 && <p className="small muted">No trades since this market was opened here.</p>}
    </div>
  );
}
