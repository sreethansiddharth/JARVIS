import { useState } from "react";
import { ReactorMark } from "../components/Hud";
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
      <form onSubmit={submit} className="hud-module w-full max-w-sm space-y-5 p-7">
        <div className="relative flex items-center justify-between">
          <span className="hud-label text-accent/80">Secure link</span>
          <span className="hud-label flex items-center gap-1.5 text-warn">
            <span className="hud-pulse inline-block h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
            Locked
          </span>
        </div>
        <div className="relative text-center">
          <div className="mx-auto mb-4 flex justify-center drop-shadow-[0_0_16px_rgb(79_227_255/0.55)]">
            <ReactorMark size={84} />
          </div>
          <h1 className="hud-title text-3xl tracking-[0.4em] text-accent">JARVIS</h1>
          <p className="hud-label mt-3">Enter your access token</p>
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
          className="relative block min-h-12 w-full rounded-md border border-line bg-bg/70 px-4 font-mono text-base text-ink outline-none focus:border-accent focus:shadow-[0_0_16px_rgb(79_227_255/0.25)]"
        />
        {error && (
          <p role="alert" className="relative rounded-lg border border-danger/50 bg-danger/10 p-2 text-center text-sm text-danger">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={checking || !value.trim()}
          className="relative min-h-12 w-full rounded-md bg-accent font-mono text-sm font-bold uppercase tracking-[0.25em] text-bg shadow-[0_0_20px_rgb(79_227_255/0.35)] disabled:bg-line disabled:text-muted disabled:shadow-none"
        >
          {checking ? "Checking..." : "Sign in"}
        </button>
      </form>
    </main>
  );
}
