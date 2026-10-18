import type { Approval } from "../lib/api";

const STYLE: Record<string, string> = {
  executed: "text-ok border-ok/40",
  failed: "text-danger border-danger/40",
  rejected: "text-muted border-line",
  expired: "text-muted border-line",
  approved: "text-accent border-accent/40",
};

/** Recently decided actions: what JARVIS was asked to do and how it turned out. */
export default function TasksPanel({ tasks }: { tasks: Approval[] }) {
  return (
    <section aria-label="Recent tasks" className="min-h-0">
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wider text-muted">Recent tasks</h2>
      {tasks.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-4 text-center text-sm text-muted">No completed tasks yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {tasks.slice(0, 8).map((t) => (
            <li key={t.id} className="flex items-start gap-2 rounded-lg border border-line/60 bg-panel px-3 py-2 text-sm">
              <span className={`mt-0.5 shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${STYLE[t.status] ?? "border-line text-muted"}`}>
                {t.status}
              </span>
              <span className="min-w-0 break-words text-ink/90">{t.summary}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
