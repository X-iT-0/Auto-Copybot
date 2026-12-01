// A bot's limits and sizing (collapsible sidebar card), and the two-click reset of its paper account.
import { useEffect, useState } from "react";
import type { BotSettings } from "../../lib/types";

export function ResetButton({ onReset }: { onReset: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(t);
  }, [armed]);
  return armed ? (
    <button type="button" className="btn btn-sm btn-danger" onClick={() => { setArmed(false); onReset(); }}>Click again to wipe this paper account</button>
  ) : (
    <button type="button" className="btn btn-secondary btn-sm" onClick={() => setArmed(true)} title="Start this bot over with a fresh paper account">Reset account</button>
  );
}

const FIELDS: { key: keyof BotSettings; label: string; unit: string; percent: boolean }[] = [
  { key: "max_trade", label: "Max per buy", unit: "% equity", percent: true },
  { key: "max_market", label: "Max in one market", unit: "% equity", percent: true },
  { key: "reserve", label: "Cash always kept", unit: "% equity", percent: true },
  { key: "daily_stop", label: "Daily loss stop", unit: "% bankroll", percent: true },
  { key: "streak_pause", label: "Pause after losses", unit: "0 = off", percent: false },
  { key: "suggest", label: "Watched picks", unit: "wallets", percent: false },
  { key: "per_wallet", label: "Cash per wallet", unit: "$", percent: false },
  { key: "max_ratio", label: "Highest ratio", unit: "1:n", percent: false },
];

export function SettingsCard({ s, onSave }: { s: BotSettings; onSave: (b: Partial<BotSettings>) => void }) {
  const show = (f: (typeof FIELDS)[number]) => String(f.percent ? +(s[f.key] * 100).toFixed(2) : s[f.key]);
  const [vals, setVals] = useState<Record<string, string>>(() => Object.fromEntries(FIELDS.map((f) => [f.key, show(f)])));
  useEffect(() => setVals(Object.fromEntries(FIELDS.map((f) => [f.key, show(f)]))), [s]); // eslint-disable-line react-hooks/exhaustive-deps
  const parsed = Object.fromEntries(FIELDS.map((f) => [f.key, f.percent ? Number(vals[f.key]) / 100 : Number(vals[f.key])])) as Partial<BotSettings>;
  const changed = FIELDS.some((f) => Math.abs((parsed[f.key] ?? 0) - s[f.key]) > 1e-9);
  return (
    <details className="card side-card settings-card">
      <summary><h2>Bot settings</h2><span className="small">limits, cash per wallet, ratio</span></summary>
      <form className="settings" onSubmit={(e) => { e.preventDefault(); onSave(parsed); }}>
        {FIELDS.map((f) => (
          <label key={f.key} className="setting"><span className="field-label">{f.label}</span>
            <span className="affix"><input className="input range-input mono" inputMode="decimal" value={vals[f.key]} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /><span className="unit">{f.unit}</span></span></label>
        ))}
        <button type="submit" className="btn btn-primary btn-sm" disabled={!changed}>Save</button>
        <p className="small muted">Every listed wallet gets its own cash, deposited when it joins the list; its ratio is its peak open money ÷ that cash, and a wallet that needs more than the highest ratio is not copied. Every buy is then cut to the smallest of the wallet's share, the per-buy and per-market caps, and what the cash reserve allows.</p>
      </form>
    </details>
  );
}
