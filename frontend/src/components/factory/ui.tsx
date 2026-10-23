import { useEffect, useRef } from "react";

export const btn = "min-h-11 rounded-lg border border-line px-3 text-sm font-semibold disabled:opacity-50";
export const primary = "min-h-11 rounded-lg bg-accent px-4 text-sm font-bold text-bg disabled:opacity-50";
export const danger = "min-h-11 rounded-lg border border-danger/60 px-3 text-sm font-semibold text-danger disabled:opacity-50";
export const panel = "rounded-xl border border-line bg-panel p-4";
export const input = "mt-1 min-h-11 w-full rounded-lg border border-line bg-bg px-2 text-base text-ink";
export const area = "mt-1 w-full rounded-lg border border-line bg-bg p-2 text-base text-ink";
export const h2 = "text-sm font-semibold uppercase tracking-wider text-muted";

const TONE: Record<string, string> = {
  ready: "border-ok/60 text-ok",
  succeeded: "border-ok/60 text-ok",
  passed: "border-ok/60 text-ok",
  deployed: "border-ok/60 text-ok",
  approved: "border-accent/60 text-accent",
  done: "border-ok/60 text-ok",
  failed: "border-danger/60 text-danger",
  error: "border-danger/60 text-danger",
  needs_review: "border-warn/60 text-warn",
  paused: "border-warn/60 text-warn",
  testing: "border-accent/60 text-accent",
  running: "border-accent/60 text-accent",
  processing: "border-accent/60 text-accent",
  needs_approval: "border-warn/60 text-warn",
  interrupted: "border-warn/60 text-warn",
};
const LABEL: Record<string, string> = { needs_review: "needs review", needs_approval: "needs your approval" };

export function Pill({ status }: { status: string }) {
  return (
    <span className={`inline-block rounded-full border px-2 py-0.5 text-xs font-semibold ${TONE[status] ?? "border-line text-muted"}`}>
      {LABEL[status] ?? status}
    </span>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
      {error}
    </p>
  );
}

export function AiNote({ children }: { children?: React.ReactNode }) {
  return (
    <p className="rounded-lg border border-accent/30 bg-accent/5 p-2 text-xs text-muted">
      <span className="font-semibold text-accent">AI-generated.</span> {children ?? "Review it before relying on it."}
    </p>
  );
}

/** Calls `tick` every `ms` while `active` is true (background jobs, running evaluations and runs). */
export function usePoll(active: boolean, tick: () => void, ms = 2000) {
  const fn = useRef(tick);
  fn.current = tick;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => fn.current(), ms);
    return () => clearInterval(t);
  }, [active, ms]);
}

export function Json({ value }: { value: unknown }) {
  return (
    <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-bg p-2 font-mono text-xs">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : "");
