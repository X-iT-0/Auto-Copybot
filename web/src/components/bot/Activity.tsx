// What a bot decided so far (counts by kind) and its event timeline (resolutions, pauses, stops).
import { clock, shortAddr } from "../../lib/format";
import type { BotSnapshot } from "../../lib/types";

export function Activity({ data }: { data: BotSnapshot }) {
  const counts = Object.entries(data.counts).sort((x, y) => y[1] - x[1]);
  const max = Math.max(1, ...counts.map(([, v]) => v));
  return (
    <div className="activity-grid">
      <section className="card" aria-labelledby="dec-title">
        <h2 id="dec-title">Decisions so far</h2>
        {counts.length === 0 ? <p className="small muted">None yet: waiting for a fill of a listed wallet.</p> : (
          <ul className="bar-list">
            {counts.map(([k, v]) => (
              <li key={k}>
                <span className="bar-label">{k}</span>
                <span className="bar-track" aria-hidden="true"><span className={k === "buy" ? "buy" : k === "sell" ? "sell" : ""} style={{ width: `${(v / max) * 100}%` }} /></span>
                <span className="mono">{v}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="card" aria-labelledby="ev-title">
        <h2 id="ev-title">Events</h2>
        {data.events.length === 0 ? <p className="small muted">Nothing yet.</p> : (
          <ul className="timeline">
            {data.events.slice(0, 40).map((e, i) => {
              const kind = /won/.test(e.text) ? "good" : /lost|pause|stop|kill/i.test(e.text + e.kind) ? "bad" : "";
              return (
                <li key={i} className={kind}>
                  <span className="tl-dot" aria-hidden="true" />
                  <span className="small mono muted">{clock(e.ts)}{e.wallet && <> · {shortAddr(e.wallet)}</>}</span>
                  <span className="tl-text">{e.text}</span>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
