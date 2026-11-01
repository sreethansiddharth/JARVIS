import { useCallback, useEffect, useState } from "react";
import { api, type GmailStatus } from "../lib/api";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const btn = "min-h-11 rounded-lg border border-line px-3 text-sm font-semibold disabled:opacity-50";
const field = "mt-1 min-h-11 w-full rounded-lg border border-line bg-bg px-2 font-mono text-sm text-ink";

/** Gmail, READ-ONLY: add the Google OAuth client once, then sign in with Google (on the laptop). */
export default function GmailSettings() {
  const [s, setS] = useState<GmailStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [cid, setCid] = useState("");
  const [secret, setSecret] = useState("");
  const [url, setUrl] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api.gmail().then(setS).catch((e) => setError(msg(e)));
  }, []);
  useEffect(refresh, [refresh]);
  useEffect(() => {
    if (!s?.connecting) return;
    const t = setInterval(refresh, 2000);
    return () => clearInterval(t);
  }, [s?.connecting, refresh]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusy(false);
      refresh();
    }
  };

  return (
    <section className="rounded-xl border border-line bg-panel p-4" aria-label="Gmail settings">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Gmail (read-only)</h2>
      {!s ? (
        <p className="mt-2 text-sm text-muted">Loading...</p>
      ) : !s.available ? (
        <p className="mt-2 text-sm text-muted">
          Off. To use it, on the laptop install <code>requirements-gmail.txt</code>, set <code>JARVIS_GMAIL=true</code> in <code>.env</code> and restart
          JARVIS.
        </p>
      ) : (
        <div className="mt-2 space-y-3 text-sm">
          <p className="text-muted">
            JARVIS can only <b>read</b> mail: it can't send, delete or change anything. Your Google sign-in is kept in Windows Credential Manager. Only
            short, masked bits of email go to the AI, and security or banking emails are never shown to it.
          </p>
          {s.connected ? (
            <>
              <p>
                <span className="font-semibold text-ok">Connected</span>
                {s.email ? ` as ${s.email}` : ""} · read-only
              </p>
              <button type="button" className={btn} disabled={busy} onClick={() => act(api.gmailDisconnect)}>
                Disconnect (revoke access)
              </button>
            </>
          ) : s.configured ? (
            <>
              <p>Google OAuth client saved. Now sign in with Google.</p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="min-h-11 rounded-lg bg-accent px-4 text-sm font-bold text-bg disabled:opacity-50"
                  disabled={busy}
                  onClick={() => act(async () => setUrl((await api.gmailConnect()).url))}
                >
                  {s.connecting ? "Waiting for Google..." : "Connect Gmail"}
                </button>
                <button type="button" className={btn} disabled={busy} onClick={() => window.confirm("Remove the saved Google OAuth client?") && act(api.gmailForget)}>
                  Remove client
                </button>
              </div>
              {s.connecting && (
                <p className="text-warn">
                  Finish signing in in the browser <b>on the laptop</b> (it opened there). If it didn't open, open{" "}
                  {url ? (
                    <a className="break-all underline" href={url} target="_blank" rel="noreferrer">
                      this link
                    </a>
                  ) : (
                    "the link"
                  )}{" "}
                  on the laptop.
                </p>
              )}
              {s.error && <p className="text-danger">{s.error}</p>}
            </>
          ) : (
            <form
              className="space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                act(async () => {
                  await api.gmailClient(cid.trim(), secret.trim());
                  setCid("");
                  setSecret("");
                });
              }}
            >
              <p className="text-muted">Step 1: paste the OAuth client (Desktop app) from your Google Cloud project. See the README for how to make one.</p>
              <label className="block">
                Client ID
                <input value={cid} onChange={(e) => setCid(e.target.value)} autoComplete="off" spellCheck={false} className={field} placeholder="....apps.googleusercontent.com" />
              </label>
              <label className="block">
                Client secret
                <input value={secret} onChange={(e) => setSecret(e.target.value)} type="password" autoComplete="off" spellCheck={false} className={field} />
              </label>
              <button type="submit" className={btn} disabled={busy || !cid.trim() || !secret.trim()}>
                Save in Credential Manager
              </button>
            </form>
          )}
          {error && (
            <p role="alert" className="text-danger">
              {error}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
