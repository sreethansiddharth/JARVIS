import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Memory } from "../lib/api";

const CATEGORY_STYLE: Record<string, string> = {
  preference: "border-accent/40 text-accent",
  project: "border-ok/40 text-ok",
  decision: "border-warn/40 text-warn",
  fact: "border-line text-muted",
};

function day(iso: string): string {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "" : d.toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });
}

interface Props {
  /** Bump to make the panel reload (e.g. when the server reports a memory change). */
  version?: number;
  onChanged?: () => void;
}

export const SEARCH_DEBOUNCE_MS = 250;
export const CONFIRM_WINDOW_MS = 4000;

export default function MemoryPanel({ version = 0, onChanged }: Props) {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Memory[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const confirmTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seq = useRef(0); // ignore responses from out-of-date searches

  const load = useCallback((q: string, keepError = false) => {
    const mine = ++seq.current;
    api
      .memories(q)
      .then((r) => {
        if (mine !== seq.current) return;
        setItems(r.memories ?? []);
        if (!keepError) setError(null);
      })
      .catch((e: Error) => mine === seq.current && setError(e.message))
      .finally(() => mine === seq.current && setLoading(false));
  }, []);

  useEffect(() => {
    const t = setTimeout(() => load(query), query ? SEARCH_DEBOUNCE_MS : 0);
    return () => clearTimeout(t);
  }, [query, version, load]);

  useEffect(() => () => void (confirmTimer.current && clearTimeout(confirmTimer.current)), []);

  const askConfirm = (id: number) => {
    setConfirming(id);
    if (confirmTimer.current) clearTimeout(confirmTimer.current);
    confirmTimer.current = setTimeout(() => setConfirming(null), CONFIRM_WINDOW_MS);
  };

  const forget = async (id: number) => {
    setDeleting(id);
    setError(null);
    try {
      await api.forgetMemory(id);
      setItems((list) => list.filter((m) => m.id !== id)); // reflected immediately
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not forget that memory.");
      load(query, true); // refresh the list but keep the error visible
    } finally {
      setDeleting(null);
      setConfirming(null);
    }
  };

  return (
    <section aria-label="Memory" className="flex h-full min-h-0 flex-col">
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wider text-muted">Memory</h2>
      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Search memories"
        aria-label="Search memories"
        className="mb-3 min-h-12 w-full rounded-xl border border-line bg-panel px-4 text-base text-ink outline-none placeholder:text-muted focus:border-accent"
      />
      {error && (
        <p role="alert" className="mb-3 rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
          {error}
        </p>
      )}
      {loading ? (
        <p className="p-4 text-center text-sm text-muted">Loading...</p>
      ) : items.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">
          {query.trim() ? "No memories match." : "Nothing remembered yet. Ask JARVIS to remember something."}
        </p>
      ) : (
        <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto pb-4">
          {items.map((m) => (
            <li key={m.id} className="rounded-xl border border-line/70 bg-panel p-3" data-testid={`memory-${m.id}`}>
              <div className="mb-1 flex items-center gap-2 text-xs">
                <span className={`rounded-full border px-2 py-0.5 font-semibold ${CATEGORY_STYLE[m.category] ?? ""}`}>
                  {m.category}
                </span>
                <span className="font-mono text-muted">#{m.id}</span>
                <span className="ml-auto text-muted">{day(m.created_at)}</span>
              </div>
              <p className="break-words text-sm leading-relaxed">{m.content}</p>
              <div className="mt-2 flex justify-end">
                {confirming === m.id ? (
                  <button
                    type="button"
                    onClick={() => forget(m.id)}
                    disabled={deleting === m.id}
                    className="min-h-10 rounded-lg bg-danger px-4 text-sm font-bold text-bg disabled:opacity-60"
                  >
                    {deleting === m.id ? "Forgetting..." : "Confirm forget"}
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => askConfirm(m.id)}
                    aria-label={`Forget memory ${m.id}`}
                    className="min-h-10 rounded-lg border border-line px-4 text-sm text-muted active:bg-line"
                  >
                    Forget
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
