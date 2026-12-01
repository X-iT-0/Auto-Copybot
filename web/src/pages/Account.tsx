// Account settings: profile, security (auto-lock, password, sign-out), the linked Polymarket address, copy settings.
import { type ReactNode, useEffect, useState } from "react";
import { PolymarketStats } from "../components/account/AccountCard";
import { Field, PasswordMeter } from "../components/auth/Fields";
import { CopySettingsForm } from "../components/copy-wallets/CopySettingsForm";
import { api, useAccount, useAuthAction, useChangePassword, useSaveAccount } from "../lib/api";
import { initials } from "../lib/format";
import type { MyAccount, User } from "../lib/types";

const LOCKS = [5, 10, 15, 30, 60, 120, 240];

const ADDRESS = /^0x[0-9a-fA-F]{40}$/;

export const tone = (x: number | null | undefined) => ((x ?? 0) > 0 ? "profit" : (x ?? 0) < 0 ? "loss" : "");

/** Profile, linked Polymarket address, security (auto-lock, password, sign-out) and the copy settings. */
export default function Account() {
  const { data, error, isLoading } = useAccount();
  if (isLoading) return <main className="main"><p className="muted">Loading your account…</p></main>;
  if (error || !data) return <main className="main"><div className="banner" role="alert">Couldn't load your account: {(error as Error)?.message}</div></main>;
  const u = data.user;
  return (
    <main className="main account-page">
      <div className="account-hero card">
        <span className="avatar xl" aria-hidden="true">{initials(u.name)}</span>
        <div>
          <span className="eyebrow">Account settings</span>
          <h1>{u.name}</h1>
          <p className="muted">{u.email} · member since {new Date(u.created_at * 1000).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })}</p>
        </div>
        <div className="spacer" />
        <SessionButtons />
      </div>
      <div className="account-grid">
        <Profile u={u} />
        <Security u={u} />
        <Polymarket u={u} mine={data.polymarket} />
        <CopySettingsForm title="Copy settings" />
      </div>
    </main>
  );
}

function SessionButtons() {
  const lock = useAuthAction(() => api.lock());
  const logout = useAuthAction(() => api.logout());
  return (
    <div className="bot-controls">
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => lock.mutate(undefined)}>Lock now</button>
      <button type="button" className="btn btn-danger btn-sm" onClick={() => logout.mutate(undefined)}>Sign out</button>
    </div>
  );
}

function Section({ title, sub, children }: { title: string; sub?: string; children: ReactNode }) {
  return (
    <section className="card account-section">
      <div>
        <h2>{title}</h2>
        {sub && <p className="small muted">{sub}</p>}
      </div>
      {children}
    </section>
  );
}

function Saved({ m }: { m: { isError: boolean; isSuccess: boolean; error: unknown } }) {
  if (m.isError) return <span className="small loss" role="alert">{(m.error as Error).message}</span>;
  if (m.isSuccess) return <span className="small profit" role="status">Saved.</span>;
  return null;
}

function Profile({ u }: { u: User }) {
  const save = useSaveAccount();
  const [name, setName] = useState(u.name);
  const [email, setEmail] = useState(u.email);
  useEffect(() => { setName(u.name); setEmail(u.email); }, [u.name, u.email]);
  const changed = name.trim() !== u.name || email.trim().toLowerCase() !== u.email;
  return (
    <Section title="Profile" sub="How you sign in and how the app greets you.">
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); save.mutate({ name: name.trim(), email: email.trim() }); }}>
        <label className="auth-field"><span className="auth-label">Display name</span><input className="input auth-input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} /></label>
        <label className="auth-field"><span className="auth-label">Email</span><input className="input auth-input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <div className="form-actions"><button type="submit" className="btn btn-primary btn-sm" disabled={!changed || save.isPending}>Save profile</button><Saved m={save} /></div>
      </form>
    </Section>
  );
}

function Security({ u }: { u: User }) {
  const save = useSaveAccount();
  const pw = useChangePassword();
  const [f, setF] = useState({ old: "", next: "", confirm: "" });
  const ok = f.old && f.next.length >= 8 && f.next === f.confirm;
  return (
    <Section title="Security" sub="Auto-lock covers every page; the bots keep running while it's locked.">
      <Field label="Auto-lock after inactivity" hint={<>Clicks, key presses and scrolling count as activity; background refreshes don't. <Saved m={save} /></>}>
        <select className="input auth-input" value={u.settings.lock_minutes} disabled={save.isPending}
          onChange={(e) => save.mutate({ settings: { lock_minutes: Number(e.target.value) } })}>
          {LOCKS.map((m) => <option key={m} value={m}>{m} minutes</option>)}
        </select>
      </Field>
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); pw.mutate({ old: f.old, next: f.next }, { onSuccess: () => setF({ old: "", next: "", confirm: "" }) }); }}>
        <h3 className="box-title">Change password</h3>
        <label className="auth-field"><span className="auth-label">Current password</span><input className="input auth-input" type="password" autoComplete="current-password" value={f.old} onChange={(e) => setF({ ...f, old: e.target.value })} /></label>
        <Field label="New password" hint={<PasswordMeter pw={f.next} />}>
          <input className="input auth-input" type="password" autoComplete="new-password" value={f.next} onChange={(e) => setF({ ...f, next: e.target.value })} />
        </Field>
        <Field label="Confirm new password" hint={f.confirm && f.confirm !== f.next ? <span className="fail-text">The passwords don't match.</span> : undefined}>
          <input className="input auth-input" type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} />
        </Field>
        <div className="form-actions"><button type="submit" className="btn btn-primary btn-sm" disabled={!ok || pw.isPending}>Change password</button>
          {pw.isError && <span className="small loss" role="alert">{(pw.error as Error).message}</span>}
          {pw.isSuccess && <span className="small profit" role="status">Changed. Other browsers are signed out.</span>}</div>
      </form>
    </Section>
  );
}

function Polymarket({ u, mine }: { u: User; mine: MyAccount | null }) {
  const save = useSaveAccount();
  const [addr, setAddr] = useState(u.settings.polymarket_address ?? "");
  useEffect(() => setAddr(u.settings.polymarket_address ?? ""), [u.settings.polymarket_address]);
  const valid = !addr.trim() || ADDRESS.test(addr.trim());
  const changed = (addr.trim().toLowerCase() || null) !== u.settings.polymarket_address;
  return (
    <Section title="Polymarket account" sub="Read-only: cash, open positions and P&L from public data. Never paste a private key here.">
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); save.mutate({ settings: { polymarket_address: addr.trim() || null } }); }}>
        <Field label="Trading address" hint={valid ? undefined : <span className="fail-text">0x followed by 40 hex characters.</span>}>
          <input className="input auth-input mono" placeholder="0x… (empty: POLYMARKET_ADDRESS from .env)" spellCheck={false} value={addr} onChange={(e) => setAddr(e.target.value)} aria-invalid={!valid} />
        </Field>
        <div className="form-actions"><button type="submit" className="btn btn-primary btn-sm" disabled={!valid || !changed || save.isPending}>Save address</button><Saved m={save} /></div>
      </form>
      <PolymarketStats mine={mine} />
    </Section>
  );
}
