// The user's account at a glance: name, linked Polymarket address and its balances (read-only). Used on the Account and Paper bot pages.
import { Link } from "react-router-dom";
import { profileUrl } from "../../lib/api";
import { ago, compactUsd, initials, shortAddr } from "../../lib/format";
import type { MyAccount, User } from "../../lib/types";
import { tone } from "../../pages/Account";
import { CopyButton, ExternalIcon } from "../ui";

/** Cash, open value and all-time realized P&L of the linked address; shared with the account card on the Paper bot page. */
export function PolymarketStats({ mine }: { mine: MyAccount | null | undefined }) {
  if (mine === null) return <p className="small muted">Balances load in the bots' process: open the Paper bot page on port 8781.</p>;
  if (!mine) return null;
  if (!mine.address) return <p className="small muted">No address linked: add one above, or set POLYMARKET_ADDRESS in .env.</p>;
  return (
    <div className="pm-stats">
      <div className="pm-addr">
        <a className="addr mono" href={profileUrl(mine.address)} target="_blank" rel="noreferrer">{shortAddr(mine.address)} <ExternalIcon /></a>
        <CopyButton text={mine.address} />
        {mine.at && <span className="small">updated {ago(mine.at)}</span>}
      </div>
      <dl className="pm-grid">
        <div><dt>Cash</dt><dd className="mono">{mine.cash == null ? "…" : compactUsd(mine.cash)}</dd></div>
        <div><dt>Open positions</dt><dd className="mono">{mine.open_value == null ? "…" : compactUsd(mine.open_value)}{mine.open_n ? <span className="small"> · {mine.open_n}</span> : null}</dd></div>
        <div><dt>All-time realized</dt><dd className={`mono ${tone(mine.pnl)}`}>{mine.pnl == null ? "…" : compactUsd(mine.pnl, { signed: true })}</dd></div>
        <div><dt>Volume</dt><dd className="mono">{mine.volume == null ? "—" : compactUsd(mine.volume)}</dd></div>
      </dl>
    </div>
  );
}

/** The compact account card for the Paper bot sidebar. */
export function AccountCard({ user, mine }: { user: User | null | undefined; mine: MyAccount | undefined }) {
  if (!user) return null;
  const total = (mine?.cash ?? 0) + (mine?.open_value ?? 0);
  return (
    <section className="card account-card" aria-label="Your account">
      <div className="account-card-head">
        <span className="avatar lg" aria-hidden="true">{initials(user.name)}</span>
        <div className="stack left">
          <strong>{user.name}</strong>
          <span className="small">{user.email}</span>
        </div>
        <span className="badge mid" title="This page reads your account's public data; it never sends orders">read-only</span>
      </div>
      <PolymarketStats mine={mine} />
      {mine?.cash != null && total < 10 && <p className="small warn-text">Too little to copy live: each paper bot simulates its own bankroll.</p>}
      <Link to="/account" className="btn btn-secondary btn-sm btn-block">Account settings</Link>
    </section>
  );
}
