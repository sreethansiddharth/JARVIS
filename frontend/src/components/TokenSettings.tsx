import { useState } from "react";
import { api, setToken } from "../lib/api";

const MIN_LENGTH = 8;

/** Change the access token. The new one works at once; other signed-in devices must sign in again. */
export default function TokenSettings() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setDone(false);
    if (next.length < MIN_LENGTH) return setError(`The new token must be at least ${MIN_LENGTH} characters.`);
    if (/\s/.test(next)) return setError("The new token must not contain spaces.");
    if (next !== confirm) return setError("The two new tokens do not match.");
    setBusy(true);
    try {
      await api.changeToken(current, next);
      setToken(next); // keep this device signed in
      setCurrent("");
      setNext("");
      setConfirm("");
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed.");
    } finally {
      setBusy(false);
    }
  };

  const field = "mt-1 block min-h-12 w-full rounded-lg border border-line bg-bg px-3 text-base outline-none focus:border-accent";
  return (
    <section className="rounded-xl border border-line bg-panel p-4" aria-label="Access token">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Access token</h2>
      <p className="mt-1 text-sm text-muted">
        The token you sign in with. It stays the same until you change it here. Other devices will need the new one.
      </p>
      <form onSubmit={submit} className="mt-3 space-y-2">
        <label className="block text-sm">
          Current token
          <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)}
            className={field} />
        </label>
        <label className="block text-sm">
          New token
          <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)}
            className={field} />
        </label>
        <label className="block text-sm">
          New token again
          <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)}
            className={field} />
        </label>
        {error && (
          <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
            {error}
          </p>
        )}
        {done && (
          <p role="status" className="rounded-lg border border-accent/50 bg-accent/10 p-2 text-sm">
            Token changed. Use the new one from now on.
          </p>
        )}
        <button type="submit" disabled={busy || !current || !next} className="min-h-12 rounded-lg bg-accent px-4 font-bold text-bg disabled:opacity-50">
          {busy ? "Changing..." : "Change token"}
        </button>
      </form>
    </section>
  );
}
