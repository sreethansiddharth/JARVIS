import { useCallback, useEffect, useState } from "react";
import { api, type RadarInfo, type RadarItem } from "../lib/api";
import { ReconnectingSocket, wsUrl } from "../lib/ws";
import { getToken } from "../lib/api";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const FIT = ["Not useful", "Interesting", "Worth building", "Strong upgrade"];
const STATUS: Record<RadarItem["status"], string> = {
  new: "",
  dismissed: "Dismissed",
  proposed: "Waiting for your approval",
  building: "Claude Code is building it...",
  testing: "Running the tests...",
  ready: "Ready: review the diff in Approvals",
  merged: "Merged into JARVIS",
  discarded: "Discarded",
  failed: "Build failed",
};

/** v1.19 AI Radar: new AI papers, lab news and patents, each with a gist and what it would do for JARVIS. Building one
 *  takes two approvals: the exact brief for Claude Code, then the finished diff with test results. */
export default function Radar() {
  const [info, setInfo] = useState<RadarInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);
  const [all, setAll] = useState(false);
  const refresh = useCallback(() => {
    api.radar().then(setInfo).catch((e) => setError(msg(e)));
  }, []);
  useEffect(() => {
    refresh();
    const socket = new ReconnectingSocket({
      url: wsUrl(),
      getToken,
      onStatus: () => {},
      onAuthRejected: () => window.dispatchEvent(new Event("jarvis:unauthorized")),
      onEvent: (e) => {
        if (e.type === "radar" || e.type === "approvals_changed") refresh();
      },
    });
    socket.start();
    return () => socket.stop();
  }, [refresh]);

  const scan = async () => {
    setScanning(true);
    setError(null);
    setNote(null);
    try {
      const r = await api.radarScan();
      setNote(r.added ? `Read ${r.fetched} items: ${r.added} new, ${r.worth_it} worth building.` : `Read ${r.fetched} items: nothing new since the last scan.`);
    } catch (e) {
      setError(msg(e));
    } finally {
      setScanning(false);
      refresh();
    }
  };
  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setError(null);
    try {
      const r = (await fn()) as { ok?: boolean; error?: string } | undefined;
      if (r && r.ok === false) setError(r.error ?? "That didn't work.");
      else if (done) setNote(done);
    } catch (e) {
      setError(msg(e));
    } finally {
      refresh();
    }
  };

  const items = (info?.items ?? []).filter((i) => all || (i.relevant && i.fit >= 2) || i.status !== "new");
  return (
    <div className="h-full overflow-y-auto px-4 py-6 md:px-8">
      <p className="ui-label">Workspace / AI Radar</p>
      <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="ui-heading text-3xl">AI Radar</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted">
            New AI papers (arXiv, Hugging Face), frontier-lab news and patents, checked every morning. Each gets a gist and what it
            would do for JARVIS. Building one takes two approvals: the exact brief, then the finished diff with test results.
          </p>
        </div>
        <button type="button" onClick={scan} disabled={scanning || info?.scanning} className="ui-chip min-h-10 px-4">
          {scanning || info?.scanning ? "Scanning..." : "Scan now"}
        </button>
      </div>
      <p className="ui-label mt-3">
        Last scan: {info?.last_scan ? new Date(info.last_scan).toLocaleString() : "never"}
        {info && !info.can_build && " / building needs the Claude Agent SDK"}
      </p>
      {note && <p className="mt-3 text-sm text-accent">{note}</p>}
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
      <label className="mt-4 flex items-center gap-2 text-sm text-muted">
        <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} className="accent-teal-400" />
        Show everything (not only what's worth building)
      </label>

      <ul className="mt-4 grid gap-4 xl:grid-cols-2" aria-label="Radar items">
        {items.length === 0 && <li className="ui-card p-5 text-sm text-muted">Nothing here yet. Press Scan now.</li>}
        {items.map((i) => (
          <li key={i.id} className="ui-card flex flex-col p-5">
            <div className="flex items-start justify-between gap-3">
              <p className="ui-label">
                {i.source}
                {i.published ? ` / ${i.published}` : ""}
              </p>
              <span className={`ui-label shrink-0 ${i.fit >= 2 ? "text-accent" : ""}`}>{FIT[i.fit] ?? ""}</span>
            </div>
            <a href={i.url} target="_blank" rel="noreferrer noopener" className="ui-heading mt-2 text-lg hover:text-accent">
              {i.title}
            </a>
            {i.suspicious && (
              <p className="mt-2 text-xs text-danger">This text looked like a prompt-injection attempt. Read the brief carefully.</p>
            )}
            <p className="mt-2 text-sm">{i.gist}</p>
            <p className="mt-2 text-sm text-muted">
              <b className="text-ink">For JARVIS: </b>
              {i.for_jarvis}
            </p>
            <p className="ui-label mt-2">
              Effort {i.effort} / Risk: <span className="normal-case tracking-normal">{i.risk}</span>
            </p>
            {i.brief && (
              <details className="mt-2">
                <summary className="ui-label cursor-pointer hover:text-ink">Upgrade brief for Claude Code</summary>
                <p className="mt-2 whitespace-pre-wrap text-sm text-muted">{i.brief}</p>
              </details>
            )}
            {STATUS[i.status] && (
              <p className={`mt-3 text-sm ${i.status === "failed" ? "text-danger" : i.status === "merged" ? "text-ok" : "text-warn"}`}>
                {STATUS[i.status]}
                {i.error ? `: ${i.error}` : ""}
              </p>
            )}
            {i.diffstat && i.status === "ready" && <pre className="mt-2 max-h-40 overflow-auto rounded bg-bg p-2 text-xs">{i.diffstat}</pre>}
            <div className="mt-4 flex flex-wrap gap-2">
              {i.brief && ["new", "failed", "discarded"].includes(i.status) && (
                <button
                  type="button"
                  disabled={!info?.can_build}
                  onClick={() => act(() => api.radarPropose(i.id), "Card added to Approvals: read the brief and approve it to start the build.")}
                  className="ui-chip min-h-10 border-accent/40 px-3 text-accent"
                >
                  Build into JARVIS
                </button>
              )}
              {["new", "failed", "discarded"].includes(i.status) && (
                <button type="button" onClick={() => act(() => api.radarDismiss(i.id))} className="ui-chip min-h-10 px-3">
                  Dismiss
                </button>
              )}
              {i.status === "ready" && (
                <button type="button" onClick={() => act(() => api.radarDiscard(i.id), "Discarded: the branch was thrown away.")} className="ui-chip min-h-10 px-3">
                  Throw away
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
