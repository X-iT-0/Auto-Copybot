// Ratio, minimum order, slippage and bankroll used by every copy number (Copy wallets sidebar and Account page).
import { useEffect, useState } from "react";
import { useCopySettings, useSaveCopySettings } from "../../lib/api";
import type { CopySettings } from "../../lib/types";

const FIELDS: { key: keyof CopySettings; label: string; unit: string; hint: string; toView: (v: number) => number; fromView: (v: number) => number }[] = [
  { key: "ratio", label: "Copy ratio 1 :", unit: "", hint: "You put in 1/ratio of each of the wallet's buys", toView: (v) => v, fromView: (v) => v },
  { key: "min_order", label: "Minimum order", unit: "$", hint: "Copies smaller than this are skipped", toView: (v) => v, fromView: (v) => v },
  { key: "slippage", label: "Slippage", unit: "¢", hint: "How much worse than the wallet you fill, per share", toView: (v) => Math.round(v * 1000) / 10, fromView: (v) => v / 100 },
  { key: "bankroll", label: "Bankroll", unit: "$", hint: "Your copy-trading capital: drawdown and losing-streak checks are against it", toView: (v) => v, fromView: (v) => v },
];

/** Ratio, minimum order, slippage and bankroll used by every copy number; saving re-checks every candidate. */
export function CopySettingsForm({ title = "Your copy settings" }: { title?: string }) {
  const { data } = useCopySettings();
  const save = useSaveCopySettings();
  const [form, setForm] = useState<Record<string, string>>({});
  useEffect(() => {
    if (data) setForm(Object.fromEntries(FIELDS.map((f) => [f.key, String(f.toView(data.settings[f.key]))])));
  }, [data]);
  if (!data) return <section className="filter-box pad muted">Loading settings…</section>;

  const parsed = Object.fromEntries(FIELDS.map((f) => [f.key, f.fromView(Number(form[f.key]))])) as unknown as CopySettings;
  const invalid = FIELDS.filter((f) => {
    const v = parsed[f.key];
    const [lo, hi] = data.limits[f.key];
    return form[f.key] === "" || !Number.isFinite(v) || v < lo || v > hi;
  }).map((f) => f.key);
  const changed = FIELDS.some((f) => parsed[f.key] !== data.settings[f.key]);
  const isDefault = FIELDS.every((f) => data.settings[f.key] === data.defaults[f.key]);

  return (
    <form className="filter-box pad settings" onSubmit={(e) => { e.preventDefault(); if (!invalid.length && changed) save.mutate(parsed); }}>
      <div className="filters-head">
        <h2 className="box-title">{title}</h2>
        {!isDefault && <button type="button" className="link-btn" onClick={() => save.mutate(data.defaults)}>Defaults</button>}
      </div>
      {FIELDS.map((f) => (
        <label key={f.key} className="setting">
          <span className="field-label" title={f.hint}>{f.label}</span>
          <span className={`affix${invalid.includes(f.key) ? " invalid" : ""}`}>
            <input className="input range-input mono" inputMode="decimal" value={form[f.key] ?? ""} aria-invalid={invalid.includes(f.key)}
              onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
            {f.unit && <span className="unit" aria-hidden="true">{f.unit}</span>}
          </span>
        </label>
      ))}
      <button type="submit" className="btn btn-primary btn-sm" disabled={!changed || invalid.length > 0 || save.isPending}>
        {save.isPending ? "Saving…" : "Save and re-check"}
      </button>
      {save.isError && <span className="small loss" role="alert">{(save.error as Error).message}</span>}
      {save.isSuccess && !changed && <span className="small" role="status">Saved. Every candidate is being re-checked with these settings.</span>}
    </form>
  );
}
