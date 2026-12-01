// The All wallets filter panel: categories and min/max ranges, kept in the page URL so a view can be bookmarked.
import { useEffect, useId, useRef, useState } from "react";
import { CATEGORIES, parseAmount, RANGES, selectedCategories, type RangeDef } from "../lib/filters";
import { ChevronIcon } from "./ui";

type Update = (changes: Record<string, string | null>) => void;

/** Text box that commits a parsed number to the URL 400 ms after typing stops, or on Enter / blur. */
function AmountInput({ name, value, unit, label, update }: { name: string; value: string | null; unit: string; label: string; update: Update }) {
  const [text, setText] = useState(value ?? "");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => setText(value ?? ""), [value]); // reset, back/forward
  const parsed = parseAmount(text);
  const invalid = Number.isNaN(parsed);
  const commit = (t: string) => {
    window.clearTimeout(timer.current);
    const n = parseAmount(t);
    if (Number.isNaN(n)) return;
    const next = n === null ? null : String(n);
    if (next !== value) update({ [name]: next });
  };
  return (
    <span className={`affix${invalid ? " invalid" : ""}`}>
      <input
        className="input range-input mono"
        inputMode="decimal"
        placeholder={name.endsWith("_min") ? "Min" : "Max"}
        aria-label={label}
        aria-invalid={invalid}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          window.clearTimeout(timer.current);
          const t = e.target.value;
          timer.current = window.setTimeout(() => commit(t), 400);
        }}
        onBlur={() => commit(text)}
        onKeyDown={(e) => e.key === "Enter" && commit(text)}
        autoComplete="off"
        spellCheck={false}
      />
      {unit && <span className="unit" aria-hidden="true">{unit}</span>}
    </span>
  );
}

function RangeField({ def, params, update }: { def: RangeDef; params: URLSearchParams; update: Update }) {
  const id = useId();
  return (
    <div className="field" role="group" aria-labelledby={id}>
      <span id={id} className="field-label" title={def.hint}>{def.label}</span>
      <div className="range-row">
        <AmountInput name={`${def.key}_min`} value={params.get(`${def.key}_min`)} unit={def.unit} label={`${def.label} minimum`} update={update} />
        <span className="range-sep" aria-hidden="true">-</span>
        <AmountInput name={`${def.key}_max`} value={params.get(`${def.key}_max`)} unit={def.unit} label={`${def.label} maximum`} update={update} />
      </div>
    </div>
  );
}

export default function FilterPanel({ params, update, onReset, active }: { params: URLSearchParams; update: Update; onReset: () => void; active: number }) {
  const [catOpen, setCatOpen] = useState(true);
  const chosen = selectedCategories(params);
  const toggle = (slug: string) => {
    const next = chosen.includes(slug) ? chosen.filter((c) => c !== slug) : [...chosen, slug];
    update({ category: next.length ? CATEGORIES.map((c) => c.slug).filter((s) => next.includes(s)).join(",") : null });
  };

  return (
    <aside className="filters" aria-label="Filters">
      <div className="filters-head">
        <h2>Filters{active > 0 && <span className="count-pill">{active}</span>}</h2>
        <button type="button" className="link-btn" onClick={onReset} disabled={active === 0}>Reset</button>
      </div>

      <section className="filter-box">
        <button type="button" className="filter-box-head" aria-expanded={catOpen} aria-controls="cat-list" onClick={() => setCatOpen((o) => !o)}>
          <span>Category{chosen.length > 0 && <span className="muted"> · {chosen.length}</span>}</span>
          <ChevronIcon open={catOpen} />
        </button>
        {catOpen && (
          <div id="cat-list" className="cat-grid">
            {CATEGORIES.map((c) => (
              <label key={c.slug} className="check">
                <input type="checkbox" checked={chosen.includes(c.slug)} onChange={() => toggle(c.slug)} />
                <span className="box" aria-hidden="true" />
                {c.label}
              </label>
            ))}
          </div>
        )}
      </section>

      {RANGES.map((r) => (
        <RangeField key={r.key} def={r} params={params} update={update} />
      ))}
      <p className="small filters-note">Amounts accept 2.5k or 1m. Category shows wallets with a market in any ticked category.</p>
    </aside>
  );
}
