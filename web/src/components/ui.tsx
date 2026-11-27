import { useState } from "react";

export function Logo() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 17l5-5 4 4 8-9" />
      <path d="M15 7h5v5" />
    </svg>
  );
}

const icon = { width: 14, height: 14, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true } as const;

export const CheckIcon = () => (
  <svg {...icon} strokeWidth={3}>
    <path d="M5 12l5 5L20 7" />
  </svg>
);
export const CopyIcon = () => (
  <svg {...icon}>
    <rect x="9" y="9" width="12" height="12" rx="2" />
    <path d="M5 15V5a2 2 0 0 1 2-2h10" />
  </svg>
);
export const ExternalIcon = () => (
  <svg {...icon} width={12} height={12}>
    <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
  </svg>
);
export const ChevronIcon = ({ open }: { open: boolean }) => (
  <svg {...icon} style={{ transform: open ? "rotate(180deg)" : undefined, transition: "transform .15s" }}>
    <path d="M6 9l6 6 6-6" />
  </svg>
);

/** Clipboard API where available (localhost, https); a hidden textarea otherwise (plain http on a LAN address). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through */
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

export function CopyButton({ text, label = "Copy wallet address" }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  const click = async () => {
    setState((await copyText(text)) ? "done" : "failed");
    window.setTimeout(() => setState("idle"), 1500);
  };
  return (
    <button type="button" className={`icon-btn ${state}`} onClick={click} aria-label={label} title={state === "done" ? "Copied" : state === "failed" ? "Couldn't copy" : label}>
      {state === "done" ? <CheckIcon /> : <CopyIcon />}
      <span className="sr-only" aria-live="polite">{state === "done" ? "Copied" : state === "failed" ? "Couldn't copy" : ""}</span>
    </button>
  );
}
