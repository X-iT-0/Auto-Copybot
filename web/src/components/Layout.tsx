// The app shell: top bar (pages, tracker status, user menu) above the current page.
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, useAuth, useAuthAction, useStatus } from "../lib/api";
import { initials } from "../lib/format";
import { Logo } from "./ui";

export default function Layout() {
  const { data: status, error } = useStatus();
  const running = !!status?.tracker_running;
  const t = status?.tracker;
  const label = error ? "API unreachable" : !status ? "Connecting…" : !running ? "Tracker stopped" : `Live · ${status.feed_lag_s ?? "—"} s lag`;
  const progress = status
    ? `${status.wallets_with_metrics.toLocaleString()} of ${status.wallets_known.toLocaleString()} wallets loaded` +
      (running && t?.backlog ? ` · ${t.backlog.toLocaleString()} queued · ${t.scored_per_min ?? 0}/min` : "")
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
            <NavLink to="/" end className="navlink">Copy wallets</NavLink>
            <NavLink to="/bot" className="navlink">Paper bot</NavLink>
            <NavLink to="/wallets" className="navlink">All wallets</NavLink>
            <NavLink to="/brackets" className="navlink">Bet size × price</NavLink>
            <NavLink to="/bands" className="navlink">Copy bands</NavLink>
            <NavLink to="/status" className="navlink">Status</NavLink>
          </nav>
          <div className="spacer" />
          {progress && <span className="small mono topbar-progress" title={progress}>{progress}</span>}
          <span className={`live-pill ${running ? "on" : "off"}`} role="status">
            <span className={`dot ${running ? "on" : "off"}`} />
            {label}
          </span>
          <UserMenu />
        </div>
      </header>
      <Outlet />
    </>
  );
}

function UserMenu() {
  const { data } = useAuth();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const nav = useNavigate();
  const lock = useAuthAction(() => api.lock());
  const logout = useAuthAction(() => api.logout());
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", close);
    };
  }, [open]);
  const u = data?.user;
  if (!u) return null;
  return (
    <div className="user-menu" ref={ref}>
      <button type="button" className="avatar-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)} title={`${u.name} · ${u.email}`}>
        <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
        <span className="avatar-name">{u.name}</span>
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="menu-head">
            <strong>{u.name}</strong>
            <span className="small">{u.email}</span>
          </div>
          <button type="button" role="menuitem" className="menu-item" onClick={() => { setOpen(false); nav("/account"); }}>Account settings</button>
          <button type="button" role="menuitem" className="menu-item" onClick={() => { setOpen(false); lock.mutate(undefined); }}>
            Lock now <span className="small">auto after {u.settings.lock_minutes} min</span>
          </button>
          <button type="button" role="menuitem" className="menu-item danger" onClick={() => { setOpen(false); logout.mutate(undefined); }}>Sign out</button>
        </div>
      )}
    </div>
  );
}
