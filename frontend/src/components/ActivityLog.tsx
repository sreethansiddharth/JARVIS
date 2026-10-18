import { useState } from "react";
import type { ActivityEntry } from "../lib/api";

export type Filter = "all" | "proposed" | "approved" | "rejected" | "executed" | "failed" | "auto-approved";
export const FILTERS: Filter[] = ["all", "proposed", "approved", "rejected", "executed", "failed", "auto-approved"];

const TYPE_FOR: Record<Exclude<Filter, "all" | "auto-approved">, string> = {
  proposed: "action_proposed",
  approved: "action_approved",
  rejected: "action_rejected",
  executed: "action_executed",
  failed: "action_failed",
};

export function filterEntries(entries: ActivityEntry[], filter: Filter): ActivityEntry[] {
  if (filter === "all") return entries;
  if (filter === "auto-approved") return entries.filter((e) => e.data?.tag === "auto-approved");
  return entries.filter((e) => e.type === TYPE_FOR[filter]);
}

const COLOR: Record<string, string> = {
  action_proposed: "text-warn",
  action_approved: "text-accent",
  action_executed: "text-ok",
  action_failed: "text-danger",
  action_rejected: "text-muted",
  sandbox_refused: "text-danger",
  auth_failed: "text-danger",
};

function time(ts: string): string {
  const d = new Date(ts);
  return isNaN(d.getTime()) ? ts : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** `entries` must be newest-first (the API order). */
export default function ActivityLog({ entries }: { entries: ActivityEntry[] }) {
  const [filter, setFilter] = useState<Filter>("all");
  const shown = filterEntries(entries, filter);
  return (
    <section aria-label="Activity" className="flex h-full min-h-0 flex-col">
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wider text-muted">Activity</h2>
      <div className="mb-3 flex gap-2 overflow-x-auto pb-1" role="group" aria-label="Filter activity">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            onClick={() => setFilter(f)}
            aria-pressed={filter === f}
            className={`min-h-10 shrink-0 rounded-full border px-4 text-sm capitalize ${
              filter === f ? "border-accent bg-accent/15 text-accent" : "border-line text-muted"
            }`}
          >
            {f}
          </button>
        ))}
      </div>
      {shown.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">No activity yet.</p>
      ) : (
        <ol className="min-h-0 flex-1 space-y-1.5 overflow-y-auto pb-4">
          {shown.map((e, i) => (
            <li key={`${e.ts}-${i}`} className="rounded-lg border border-line/60 bg-panel px-3 py-2 text-sm">
              <div className="flex items-baseline justify-between gap-2">
                <span className={`font-mono text-xs ${COLOR[e.type] ?? "text-muted"}`}>{e.type}</span>
                <time className="shrink-0 font-mono text-[11px] text-muted">{time(e.ts)}</time>
              </div>
              <p className="mt-0.5 break-words text-ink/90">{e.message}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
