import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";

export default function Settings({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [folders, setFolders] = useState<string[]>([]);
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api.sensitiveFolders().then((r) => setFolders(r.folders)).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!path.trim()) return;
    setError(null);
    try {
      await api.addSensitiveFolder(path.trim());
      setPath("");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed.");
    }
  };
  const remove = async (p: string) => {
    setError(null);
    try {
      await api.removeSensitiveFolder(p);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed.");
    }
  };

  return (
    <main className="mx-auto h-full max-w-2xl space-y-6 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Settings</h1>
        <button type="button" onClick={onBack} className="min-h-12 rounded-lg border border-line px-4 text-sm">
          Back
        </button>
      </header>

      <section className="rounded-xl border border-line bg-panel p-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Sensitive folders</h2>
        <p className="mt-1 text-sm text-muted">
          Everything inside a sensitive folder always needs a separate approval, whatever the speed setting.
        </p>
        <form onSubmit={add} className="mt-3 flex gap-2">
          <input
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="Folder inside the workspace, e.g. taxes"
            aria-label="Folder path"
            className="min-h-12 min-w-0 flex-1 rounded-lg border border-line bg-bg px-3 text-base outline-none focus:border-accent"
          />
          <button type="submit" className="min-h-12 rounded-lg bg-accent px-4 font-bold text-bg">
            Mark
          </button>
        </form>
        {error && (
          <p role="alert" className="mt-3 rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
            {error}
          </p>
        )}
        <ul className="mt-3 space-y-2">
          {folders.length === 0 && <li className="text-sm text-muted">None marked.</li>}
          {folders.map((f) => (
            <li key={f} className="flex items-center justify-between gap-2 rounded-lg bg-bg px-3 py-2">
              <span className="break-all font-mono text-xs">{f}</span>
              <button type="button" onClick={() => remove(f)} className="min-h-10 shrink-0 rounded border border-line px-3 text-sm">
                Unmark
              </button>
            </li>
          ))}
        </ul>
      </section>

      <button type="button" onClick={onLogout} className="min-h-12 w-full rounded-xl border border-danger/50 text-danger">
        Log out
      </button>
    </main>
  );
}
