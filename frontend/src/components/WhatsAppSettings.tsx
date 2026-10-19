import { useCallback, useEffect, useState } from "react";
import { api, type WhatsAppStatus } from "../lib/api";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");

/** Link WhatsApp once (scan the QR with the phone) so approved messages can be sent from the user's own account. */
export default function WhatsAppSettings() {
  const [s, setS] = useState<WhatsAppStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(() => {
    api.whatsapp().then(setS).catch((e) => setError(msg(e)));
  }, []);
  useEffect(refresh, [refresh]);

  // While linking, follow the QR code (WhatsApp rotates it) until the phone has scanned it.
  useEffect(() => {
    if (!s?.linking) return;
    const t = setInterval(refresh, 1500);
    return () => clearInterval(t);
  }, [s?.linking, refresh]);

  const act = async (fn: () => Promise<WhatsAppStatus | { ok: boolean }>) => {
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
    <section className="rounded-xl border border-line bg-panel p-4" aria-label="WhatsApp settings">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">WhatsApp</h2>
      {!s ? (
        <p className="mt-2 text-sm text-muted">Loading...</p>
      ) : !s.enabled ? (
        <p className="mt-2 text-sm text-muted">
          Sending is off. JARVIS makes drafts you send yourself. To let JARVIS send approved messages from your own
          WhatsApp, set <code className="font-mono text-accent">JARVIS_WHATSAPP_SEND=true</code> in .env and restart.
        </p>
      ) : (
        <div className="mt-2 space-y-3 text-sm">
          <p className="flex items-center gap-2" data-testid="wa-state">
            <span className={`h-2.5 w-2.5 rounded-full ${s.linked ? "bg-ok" : s.linking ? "bg-warn" : "bg-muted"}`} aria-hidden />
            {s.linked
              ? `Linked${s.linked_at ? ` since ${new Date(s.linked_at).toLocaleDateString()}` : ""}. Sent today: ${s.sent_today} of ${s.daily_cap}.`
              : s.linking
                ? "Waiting for you to scan the QR code..."
                : "Not linked."}
          </p>

          {s.linking && (
            <div className="space-y-2">
              {s.qr ? (
                <img src={s.qr} alt="WhatsApp QR code to scan" className="mx-auto w-64 max-w-full rounded-lg bg-white p-2" />
              ) : (
                <p className="text-muted">Opening WhatsApp Web...</p>
              )}
              <ol className="list-decimal space-y-0.5 pl-5 text-xs text-muted">
                <li>On your phone open WhatsApp, then Settings (or the menu) and Linked devices.</li>
                <li>Tap Link a device and scan this code.</li>
              </ol>
              <button type="button" disabled={busy} onClick={() => act(api.whatsappCancelLink)} className="min-h-10 rounded-lg border border-line px-4">
                Cancel
              </button>
            </div>
          )}

          {!s.linked && !s.linking && (
            <button type="button" disabled={busy} onClick={() => act(api.whatsappLink)} className="min-h-11 rounded-lg bg-accent px-4 font-bold text-bg">
              Link WhatsApp
            </button>
          )}
          {s.linked && (
            <button type="button" disabled={busy} onClick={() => act(api.whatsappUnlink)} className="min-h-10 rounded-lg border border-danger/50 px-4 text-danger">
              Unlink
            </button>
          )}
          {s.error && <p className="text-warn">{s.error}</p>}
          <p className="text-xs text-muted">
            Every message waits for your Approve tap and shows the exact number and text first. JARVIS uses WhatsApp Web
            in a hidden window; WhatsApp does not officially support this, so keep it to a few personal messages (daily
            limit {s.daily_cap}). After unlinking, also remove the device under Linked devices on your phone.
          </p>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
