import { useCallback, useEffect, useState } from "react";
import { api, type Reminder } from "../lib/api";

/** Upcoming reminders (v1.13). JARVIS proposes them as approval cards; here you can see and cancel them. */
export default function RemindersPanel({ version = 0 }: { version?: number }) {
  const [items, setItems] = useState<Reminder[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api
      .reminders()
      .then((r) => setItems(r.reminders))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load reminders."));
  }, []);
  useEffect(load, [load, version]);

  if (items === null && !error) return null;
  return (
    <section aria-label="Reminders" className="mb-3 rounded-lg border border-line bg-panel-2 p-3">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">Reminders</h3>
      {error && <p className="text-xs text-danger">{error}</p>}
      {items && items.length === 0 && <p className="text-xs text-muted">None set. Ask JARVIS to check your WhatsApp or mail for dates.</p>}
      <ul className="space-y-1">
        {(items ?? []).map((r) => (
          <li key={r.id} className="flex items-center gap-2 text-sm">
            <span className="min-w-0 flex-1">
              <span className="block truncate">{r.text}</span>
              <span className="text-xs text-muted">{r.due_label}</span>
            </span>
            <button
              type="button"
              className="min-h-9 shrink-0 rounded border border-line px-2 text-xs"
              onClick={() =>
                api
                  .cancelReminder(r.id)
                  .then(load)
                  .catch(() => load())
              }
            >
              Cancel
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
