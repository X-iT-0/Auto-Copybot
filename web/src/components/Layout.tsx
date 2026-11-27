import { Link, NavLink, Outlet } from "react-router-dom";
import { useStatus } from "../lib/api";
import { Logo } from "./ui";

export default function Layout() {
  const { data: status, error } = useStatus();
  const running = !!status?.tracker_running;
  const t = status?.tracker;
  const label = error ? "API unreachable" : !status ? "Connecting…" : !running ? "Tracker stopped" : `Live · ${status.feed_lag_s ?? "—"} s lag`;
  const progress = status
    ? `${status.wallets_with_metrics.toLocaleString()} of ${status.wallets_known.toLocaleString()} wallets loaded` +
      (running && t?.backlog ? ` · ${t.backlog.toLocaleString()} queued · ${t.scored_per_min ?? 0}/min` : "") +
      (running && t?.copy_checked !== undefined ? ` · ${t.copy_per_min ?? 0} copy checks/min` : "")
    : "";

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <Logo />
            Wallet Tracker
          </Link>
          <nav className="nav" aria-label="Pages">
            <NavLink to="/" end className="navlink">Copy targets</NavLink>
            <NavLink to="/m0112" className="navlink">COPY-M0112</NavLink>
            <NavLink to="/live" className="navlink">Live</NavLink>
            <NavLink to="/bot" className="navlink">Paper bot</NavLink>
            <NavLink to="/wallets" className="navlink">All wallets</NavLink>
          </nav>
          <div className="spacer" />
          {progress && <span className="small mono">{progress}</span>}
          <span className="live" role="status">
            <span className={`dot ${running ? "on" : "off"}`} />
            {label}
          </span>
        </div>
      </header>
      <Outlet />
    </>
  );
}
