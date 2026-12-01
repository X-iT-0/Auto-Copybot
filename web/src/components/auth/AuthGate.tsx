// Everything behind the local account: sign-up (3 steps), sign-in, the lock screen, and the 30-minute inactivity lock.
import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { api, AUTH_EVENT, useAuth, useAuthAction } from "../../lib/api";
import { initials } from "../../lib/format";
import type { AuthState } from "../../lib/types";
import { Logo } from "../ui";
import { Field, PasswordMeter } from "./Fields";

/** Everything behind a local account: sign-up the first time, sign-in, and a lock screen after inactivity. */
export default function AuthGate({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const { data, error, isLoading, refetch } = useAuth();

  // any API call answered "signed out" or "locked": re-read the state, which switches the screen
  useEffect(() => {
    const on = () => qc.invalidateQueries({ queryKey: ["auth"] });
    window.addEventListener(AUTH_EVENT, on);
    return () => window.removeEventListener(AUTH_EVENT, on);
  }, [qc]);

  if (isLoading) return <AuthShell><p className="muted center">Connecting…</p></AuthShell>;
  if (error || !data) {
    return (
      <AuthShell>
        <h1 className="auth-title">Can't reach the tracker</h1>
        <p className="auth-sub">{(error as Error)?.message ?? "No answer from the API."} Start it with <code>python -m wallet_tracker up</code>.</p>
        <button type="button" className="btn btn-primary btn-block" onClick={() => refetch()}>Try again</button>
      </AuthShell>
    );
  }
  if (data.state === "none") return <SignUp />;
  if (data.state === "signed_out") return <SignIn />;
  if (data.state === "locked") return <LockScreen st={data} />;
  return (
    <>
      <IdleWatcher lockSeconds={data.lock_s ?? 1800} />
      {children}
    </>
  );
}

function AuthShell({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <main className="auth-page">
      <div className="auth-glow" aria-hidden="true" />
      <section className={`auth-card${wide ? " wide" : ""}`}>
        <div className="auth-brand"><Logo /> Wallet Tracker</div>
        {children}
      </section>
      <p className="auth-foot small">Local account: stored on this machine only (data/auth.db). Paper trading; no real orders are sent.</p>
    </main>
  );
}

function ErrorLine({ e }: { e: unknown }) {
  if (!e) return null;
  return <p className="auth-error" role="alert">{(e as Error).message}</p>;
}

const LOCKS = [15, 30, 60, 120];

const ADDRESS = /^0x[0-9a-fA-F]{40}$/;

/** Three steps, as on Polymarket: sign-in details, profile, then security; the account is created at the end. */
function SignUp() {
  const [step, setStep] = useState(0);
  const [f, setF] = useState({ email: "", password: "", confirm: "", name: "", address: "", lock: 30 });
  const signup = useAuthAction(api.signup);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: k === "lock" ? Number(e.target.value) : e.target.value });
  const emailOk = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email.trim());
  const pwOk = f.password.length >= 8 && f.password === f.confirm;
  const addrOk = !f.address.trim() || ADDRESS.test(f.address.trim());
  const nameOk = f.name.trim().length >= 1 && f.name.trim().length <= 40;
  const steps = ["Sign-in details", "Profile", "Security"];
  const next = (e: FormEvent) => {
    e.preventDefault();
    if (step < 2) setStep(step + 1);
    else signup.mutate({ email: f.email.trim(), name: f.name.trim(), password: f.password, settings: { lock_minutes: f.lock, polymarket_address: f.address.trim() || null } });
  };
  const canNext = step === 0 ? emailOk && pwOk : step === 1 ? nameOk && addrOk : true;
  return (
    <AuthShell wide>
      <h1 className="auth-title">Create your account</h1>
      <p className="auth-sub">One account protects this tracker: the copy lists, the paper bots and their settings.</p>
      <ol className="stepper" aria-label="Sign-up steps">
        {steps.map((s, i) => (
          <li key={s} className={i < step ? "done" : i === step ? "current" : ""} aria-current={i === step ? "step" : undefined}>
            <span className="step-dot">{i < step ? "✓" : i + 1}</span>{s}
          </li>
        ))}
      </ol>
      <form className="auth-form" onSubmit={next}>
        {step === 0 && (
          <>
            <Field label="Email"><input className="input auth-input" type="email" autoComplete="email" value={f.email} onChange={set("email")} autoFocus required /></Field>
            <Field label="Password" hint={<PasswordMeter pw={f.password} />}>
              <input className="input auth-input" type="password" autoComplete="new-password" value={f.password} onChange={set("password")} required minLength={8} />
            </Field>
            <Field label="Confirm password" hint={f.confirm && f.confirm !== f.password ? <span className="fail-text">The passwords don't match.</span> : undefined}>
              <input className="input auth-input" type="password" autoComplete="new-password" value={f.confirm} onChange={set("confirm")} required />
            </Field>
          </>
        )}
        {step === 1 && (
          <>
            <Field label="Display name" hint="Shown in the top bar and on your account card.">
              <input className="input auth-input" autoComplete="nickname" value={f.name} onChange={set("name")} maxLength={40} autoFocus required />
            </Field>
            <Field label="Polymarket address (optional)" hint={addrOk ? "Your public trading address, shown read-only with its cash and P&L. Leave empty to use POLYMARKET_ADDRESS from .env." : <span className="fail-text">0x followed by 40 hex characters.</span>}>
              <input className="input auth-input mono" placeholder="0x…" spellCheck={false} value={f.address} onChange={set("address")} />
            </Field>
            <p className="auth-note small">Never paste a private key here. This app reads public data only.</p>
          </>
        )}
        {step === 2 && (
          <>
            <Field label="Auto-lock after" hint="After this long without a click, key press or scroll, every page locks until you enter your password.">
              <select className="input auth-input" value={f.lock} onChange={set("lock")}>
                {LOCKS.map((m) => <option key={m} value={m}>{m} minutes of inactivity{m === 30 ? " (recommended)" : ""}</option>)}
              </select>
            </Field>
            <dl className="auth-summary">
              <dt>Email</dt><dd>{f.email.trim()}</dd>
              <dt>Name</dt><dd>{f.name.trim()}</dd>
              <dt>Polymarket</dt><dd className="mono">{f.address.trim() || "from .env"}</dd>
            </dl>
          </>
        )}
        <ErrorLine e={signup.error} />
        <div className="auth-actions">
          {step > 0 && <button type="button" className="btn btn-secondary" onClick={() => setStep(step - 1)}>Back</button>}
          <button type="submit" className="btn btn-primary grow" disabled={!canNext || signup.isPending}>
            {step < 2 ? "Continue" : signup.isPending ? "Creating…" : "Create account"}
          </button>
        </div>
      </form>
    </AuthShell>
  );
}

function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useAuthAction(api.login);
  return (
    <AuthShell>
      <h1 className="auth-title">Welcome back</h1>
      <p className="auth-sub">Sign in to open the tracker.</p>
      <form className="auth-form" onSubmit={(e) => { e.preventDefault(); login.mutate({ email, password }); }}>
        <Field label="Email"><input className="input auth-input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus required /></Field>
        <Field label="Password"><input className="input auth-input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></Field>
        <ErrorLine e={login.error} />
        <button type="submit" className="btn btn-primary btn-block" disabled={login.isPending || !email || !password}>{login.isPending ? "Signing in…" : "Sign in"}</button>
      </form>
      <p className="small muted center">Forgot it? Run <code>python -m wallet_tracker account --reset</code> and create the account again.</p>
    </AuthShell>
  );
}

function LockScreen({ st }: { st: AuthState }) {
  const [password, setPassword] = useState("");
  const unlock = useAuthAction(api.unlock);
  const logout = useAuthAction(() => api.logout());
  const u = st.user!;
  return (
    <AuthShell>
      <div className="lock-avatar" aria-hidden="true">{initials(u.name)}</div>
      <h1 className="auth-title center">Locked</h1>
      <p className="auth-sub center">
        {u.name} · {u.email}<br />
        Locked after {Math.round((st.lock_s ?? 1800) / 60)} minutes without activity. The bots keep running.
      </p>
      <form className="auth-form" onSubmit={(e) => { e.preventDefault(); unlock.mutate(password); }}>
        <Field label="Password"><input className="input auth-input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus required /></Field>
        <ErrorLine e={unlock.error} />
        <button type="submit" className="btn btn-primary btn-block" disabled={unlock.isPending || !password}>{unlock.isPending ? "Unlocking…" : "Unlock"}</button>
      </form>
      <button type="button" className="link-btn center-self" onClick={() => logout.mutate(undefined)}>Sign in as someone else</button>
    </AuthShell>
  );
}

const ACTIVITY = ["pointerdown", "pointermove", "keydown", "wheel", "scroll", "touchstart"] as const;

const PING_EVERY = 30_000;

const WARN_BEFORE = 60_000;

/** Locks the app after `lockSeconds` without user activity, and tells the server about activity (at most every 30 s),
 *  so the server-side lock agrees. The last minute shows a countdown. */
function IdleWatcher({ lockSeconds }: { lockSeconds: number }) {
  const last = useRef(Date.now());
  const pinged = useRef(Date.now());
  const [left, setLeft] = useState<number | null>(null);
  const lock = useAuthAction(() => api.lock());
  const lockRef = useRef(lock.mutate);
  lockRef.current = lock.mutate;

  useEffect(() => {
    const seen = () => {
      const now = Date.now();
      last.current = now;
      if (now - pinged.current > PING_EVERY) {
        pinged.current = now;
        api.ping().catch(() => undefined);
      }
    };
    ACTIVITY.forEach((e) => window.addEventListener(e, seen, { passive: true }));
    const t = window.setInterval(() => {
      const remaining = lockSeconds * 1000 - (Date.now() - last.current);
      if (remaining <= 0) {
        window.clearInterval(t);
        lockRef.current(undefined);
      } else setLeft(remaining <= WARN_BEFORE ? remaining : null);
    }, 1000);
    return () => {
      ACTIVITY.forEach((e) => window.removeEventListener(e, seen));
      window.clearInterval(t);
    };
  }, [lockSeconds]);

  if (left == null) return null;
  return (
    <div className="idle-toast" role="status">
      <strong>Locking in {Math.ceil(left / 1000)} s</strong>
      <span className="small">Move the mouse or press a key to stay signed in.</span>
    </div>
  );
}
