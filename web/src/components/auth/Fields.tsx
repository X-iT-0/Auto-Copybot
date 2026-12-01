// Form pieces of the sign-in screens and the Account page: a labelled input with its hint, and the password strength meter.
import { cloneElement, type ReactElement, type ReactNode, useId } from "react";

/** A labelled input; the hint is linked as its description, so the input's accessible name stays just the label. */
export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactElement<{ id?: string; "aria-describedby"?: string }> }) {
  const id = useId();
  return (
    <div className="auth-field">
      <label className="auth-label" htmlFor={id}>{label}</label>
      {cloneElement(children, { id, "aria-describedby": hint ? `${id}-hint` : undefined })}
      {hint && <span className="auth-hint" id={`${id}-hint`}>{hint}</span>}
    </div>
  );
}

/** 0–4 from length and variety: shown as a bar, never blocks (only the 8-character minimum does). */
export function strength(pw: string): number {
  if (!pw) return 0;
  let s = pw.length >= 8 ? 1 : 0;
  if (pw.length >= 12) s++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
  if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) s++;
  return Math.min(4, s);
}

const STRENGTH = ["Too short", "Weak", "Fair", "Good", "Strong"];

export function PasswordMeter({ pw }: { pw: string }) {
  const s = strength(pw);
  return (
    <span className="pw-meter" aria-live="polite">
      <span className="pw-bars" aria-hidden="true">{[1, 2, 3, 4].map((i) => <span key={i} className={i <= s ? `on s${s}` : ""} />)}</span>
      <span className="small">{pw ? STRENGTH[s] : "At least 8 characters"}</span>
    </span>
  );
}
