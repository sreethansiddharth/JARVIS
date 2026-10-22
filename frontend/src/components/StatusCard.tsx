import type { StatusInfo } from "../lib/api";

function Dot({ on }: { on: boolean | null }) {
  const color = on === null ? "bg-muted" : on ? "bg-ok" : "bg-danger";
  return <span className={`inline-block h-2.5 w-2.5 rounded-full ${color}`} aria-hidden />;
}

function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}

export default function StatusCard({ status, connected }: { status: StatusInfo | null; connected: boolean }) {
  const server = status?.status === "ok";
  const g = status?.gemini;
  return (
    <section aria-label="Status" className="rounded-xl border border-line bg-panel p-4">
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-muted">Status</h2>
      <dl className="space-y-2 text-sm">
        <div className="flex items-center justify-between">
          <dt>Server</dt>
          <dd className="flex items-center gap-2">
            <Dot on={status ? server : null} /> {status ? (server ? `Online - v${status.version}` : "Problem") : "Unknown"}
          </dd>
        </div>
        <div className="flex items-center justify-between">
          <dt>Live updates</dt>
          <dd className="flex items-center gap-2">
            <Dot on={connected} /> {connected ? "Connected" : "Offline"}
          </dd>
        </div>
        <div className="flex items-center justify-between">
          <dt>{g?.provider ?? "AI model"}</dt>
          <dd className="flex items-center gap-2">
            <Dot on={g ? (g.configured ? g.reachable : false) : null} />
            {!g ? "Unknown" : !g.configured ? "Not configured" : g.reachable === null ? "Not checked yet" : g.reachable ? "Reachable" : "Unreachable"}
            {g?.configured && g.last_check && <span className="text-xs text-muted">({ago(g.last_check)})</span>}
          </dd>
        </div>
        {status?.laptop && (
          <div>
            <div className="flex items-center justify-between">
              <dt>Laptop</dt>
              <dd className="flex items-center gap-2">
                <Dot on={status.laptop.connected} />
                {status.laptop.connected ? "Online" : "Offline"}
                {!status.laptop.connected && status.laptop.last_seen && (
                  <span className="text-xs text-muted">(seen {ago(status.laptop.last_seen)})</span>
                )}
              </dd>
            </div>
            {status.laptop.queued > 0 && (
              <div className="mt-1 text-xs text-warn">
                {status.laptop.queued} waiting for the laptop: {status.laptop.queued_jobs.join(", ")}
              </div>
            )}
          </div>
        )}
        {status?.cloud_link && (
          <div className="flex items-center justify-between">
            <dt>Cloud link</dt>
            <dd className="flex items-center gap-2" title={status.cloud_link.last_error ?? status.cloud_link.url}>
              <Dot on={status.cloud_link.connected} /> {status.cloud_link.connected ? "Linked" : "Not linked"}
            </dd>
          </div>
        )}
        <div className="flex items-center justify-between">
          <dt>Pending approvals</dt>
          <dd className={`font-mono font-bold ${status && status.pending_approvals > 0 ? "text-warn" : "text-muted"}`}>
            {status?.pending_approvals ?? 0}
          </dd>
        </div>
      </dl>
    </section>
  );
}
