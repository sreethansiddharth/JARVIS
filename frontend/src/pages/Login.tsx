import { useState } from "react";
import { setToken, verifyToken } from "../lib/api";

export default function Login({ onLoggedIn }: { onLoggedIn: () => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const t = value.trim();
    if (!t || checking) return;
    setChecking(true);
    setError(null);
    try {
      if (await verifyToken(t)) {
        setToken(t);
        onLoggedIn();
      } else {
        setError("That token was not accepted.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <main className="flex min-h-full items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-2xl border border-line bg-panel p-6">
        <div className="text-center">
          <div className="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-full border-2 border-accent text-xl font-bold text-accent">
            J
          </div>
          <h1 className="text-xl font-bold tracking-[0.3em] text-accent">JARVIS</h1>
          <p className="mt-1 text-sm text-muted">Enter your access token</p>
        </div>
        <input
          type="password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          aria-label="Access token"
          placeholder="Access token"
          autoComplete="current-password"
          autoCapitalize="off"
          spellCheck={false}
          className="block min-h-12 w-full rounded-xl border border-line bg-bg px-4 text-base text-ink outline-none focus:border-accent"
        />
        {error && (
          <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-2 text-center text-sm text-danger">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={checking || !value.trim()}
          className="min-h-12 w-full rounded-xl bg-accent text-base font-bold text-bg disabled:bg-line disabled:text-muted"
        >
          {checking ? "Checking..." : "Sign in"}
        </button>
      </form>
    </main>
  );
}
