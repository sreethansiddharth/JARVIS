import { useCallback, useEffect, useState } from "react";
import { btn, danger, ErrorBox, h2, panel, Pill, primary, usePoll, when } from "../components/factory/ui";
import { api, type BrainPattern, type BrainRun, type BrainStatus } from "../lib/api";
import Markdown from "../lib/markdown";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");

function RunCard({ r }: { r: BrainRun }) {
  const [open, setOpen] = useState(false);
  const decided = (r.proposals ?? []).filter((p) => p.decision).length;
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Pill status={r.status} />
        <span className="font-mono text-xs text-muted">{r.id}</span>
        <span className="text-xs text-muted">
          {r.trigger} · {when(r.started_at)}
          {r.dry_run ? " · dry run" : ""}
        </span>
      </div>
      {r.stop_reason && <p className="mt-1 text-warn">Stopped: {r.stop_reason}</p>}
      <p className="mt-1 text-xs text-muted">
        {r.reads.length} read(s) · {(r.proposals ?? []).length} proposal(s), {decided} decided · {r.flags.length} flagged · {r.model_calls} model call(s), ~
        {r.est_tokens} tokens
      </p>
      {r.flags.length > 0 && (
        <ul className="mt-2 space-y-1">
          {r.flags.map((f, i) => (
            <li key={i} className="rounded border border-danger/50 bg-danger/10 p-2 text-xs">
              <b>Flagged:</b> {f.source} — {f.concern}
            </li>
          ))}
        </ul>
      )}
      <button type="button" className="mt-2 text-xs text-accent underline" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide details" : "Report, reads and proposals"}
      </button>
      {open && (
        <div className="mt-2 space-y-2">
          {r.report && (
            <div className="rounded border border-line bg-bg p-2">
              <p className="mb-1 text-xs text-muted">Report (AI-written)</p>
              <Markdown text={r.report} />
            </div>
          )}
          <div>
            <p className="text-xs text-muted">What it read</p>
            <ul className="font-mono text-xs">
              {r.reads.map((x, i) => (
                <li key={i}>
                  {x.tool}({JSON.stringify(x.args)}) {x.ok ? "" : "-> failed"}
                </li>
              ))}
              {r.reads.length === 0 && <li>nothing</li>}
            </ul>
          </div>
          <div>
            <p className="text-xs text-muted">Proposals and your decisions</p>
            <ul className="space-y-1 text-xs">
              {(r.proposals ?? []).map((p) => (
                <li key={p.action_id} className="rounded border border-line p-1">
                  <span className="font-mono">{p.tool}</span> (Tier {p.brain_tier}) — {p.decision ?? "waiting"}
                  {p.influenced ? " · influenced" : ""}
                  {p.sensitive.length ? ` · sensitive: ${p.sensitive.join(", ")}` : ""}
                </li>
              ))}
              {(r.proposals ?? []).length === 0 && <li>none</li>}
            </ul>
          </div>
        </div>
      )}
    </li>
  );
}

export default function Brain({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [s, setS] = useState<BrainStatus | null>(null);
  const [runs, setRuns] = useState<BrainRun[]>([]);
  const [patterns, setPatterns] = useState<BrainPattern[]>([]);
  const [notes, setNotes] = useState("");
  const [time, setTime] = useState("08:00");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    Promise.all([api.brainStatus(), api.brainRuns(), api.brainPatterns(), api.brainNotes()])
      .then(([st, r, p, n]) => {
        setS(st);
        setTime(st.schedule_time);
        setRuns(r.runs);
        setPatterns(p.patterns);
        setNotes(n.notes);
      })
      .catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);
  usePoll(!!s?.running, load, 2000);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  const set = (patch: Parameters<typeof api.brainSettings>[0]) => act(() => api.brainSettings(patch));

  return (
    <main className="mx-auto h-full max-w-3xl space-y-4 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Brain</h1>
        <div className="flex gap-2">
          <button type="button" onClick={onBack} className={btn}>
            Back
          </button>
          <button type="button" onClick={onLogout} className={btn}>
            Log out
          </button>
        </div>
      </header>
      <ErrorBox error={error} />
      {s && (
        <>
          <section className={`${panel} space-y-3`} aria-label="Kill switch">
            {s.killed ? (
              <div className="flex flex-wrap items-center gap-3 rounded-lg border border-danger bg-danger/15 p-3">
                <span className="flex-1 font-semibold text-danger">Kill switch is ON: the brain is stopped and can't run.</span>
                <button type="button" className={btn} onClick={() => window.confirm("Release the kill switch?") && act(() => api.brainKill(false))}>
                  Release
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => act(() => api.brainKill(true))}
                className="min-h-14 w-full rounded-xl bg-danger text-base font-bold text-white"
              >
                STOP THE BRAIN (kill switch)
              </button>
            )}
            <p className="text-xs text-muted">
              Also: <b>Ctrl+Alt+K</b> anywhere in the dashboard, or run <code>scripts\brain_kill.bat</code> on the PC (works even if the dashboard is
              down). It stops a run at once, withdraws its open proposals and blocks new runs.
            </p>
          </section>

          <section className={`${panel} space-y-3`} aria-label="Brain settings">
            <h2 className={h2}>How it works</h2>
            <p className="text-sm text-muted">
              It reads (Gmail deadlines, workspace files, its notes), ranks what matters and makes <b>proposals</b>: the exact tool call, which you approve
              or reject in Approvals. It never acts by itself. Anything leaving the machine, or with sensitive or copied text, needs an extra "I've
              read it" tick.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className={primary} disabled={s.running || s.killed || !s.enabled} onClick={() => act(api.brainRun)}>
                {s.running ? "Thinking..." : "Run now"}
              </button>
              {s.running && <Pill status="running" />}
            </div>
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-1" checked={s.dry_run} onChange={(e) => set({ dry_run: e.target.checked })} />
              <span>
                <b>Dry run</b> <span className="text-muted">(runs the whole loop, but even approved proposals execute nothing)</span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-1" checked={s.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
              <span>Brain on</span>
            </label>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={s.schedule_on} onChange={(e) => set({ schedule_on: e.target.checked })} />
                Run every day at
              </label>
              <input
                type="time"
                value={time}
                onChange={(e) => setTime(e.target.value)}
                onBlur={() => time !== s.schedule_time && set({ schedule_time: time })}
                aria-label="Daily run time"
                className="min-h-10 rounded border border-line bg-bg px-2"
              />
              <span className="text-xs text-muted">(while JARVIS is running)</span>
            </div>
            <p className="text-xs text-muted">
              Today: {s.usage_today.calls}/{s.caps.calls} model calls, ~{s.usage_today.tokens}/{s.caps.tokens_estimated} tokens (estimated). Per run: at
              most {s.caps.iterations} model calls, {s.caps.tool_calls} tool calls, {s.caps.timeout_seconds}s.
            </p>
          </section>

          <section className={`${panel} space-y-2`} aria-label="Runs">
            <h2 className={h2}>Runs</h2>
            {runs.length === 0 ? (
              <p className="text-sm text-muted">No runs yet.</p>
            ) : (
              <ul className="space-y-2">
                {runs.map((r) => (
                  <RunCard key={r.id} r={r} />
                ))}
              </ul>
            )}
          </section>

          <section className={`${panel} space-y-2`} aria-label="Your decisions">
            <h2 className={h2}>Your decisions (patterns)</h2>
            <p className="text-xs text-muted">For you to review. The brain never changes its own rules from these.</p>
            {patterns.length === 0 ? (
              <p className="text-sm text-muted">No decisions yet.</p>
            ) : (
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    <th>Tool</th>
                    <th>Read outside content?</th>
                    <th>Approved</th>
                    <th>Rejected</th>
                    <th>Expired</th>
                    <th>Waiting</th>
                  </tr>
                </thead>
                <tbody>
                  {patterns.map((p) => (
                    <tr key={`${p.tool}-${p.influenced}`} className="border-t border-line">
                      <td className="font-mono">{p.tool}</td>
                      <td>{p.influenced ? "yes" : "no"}</td>
                      <td>{p.approved}</td>
                      <td>{p.rejected}</td>
                      <td>{p.expired}</td>
                      <td>{p.pending}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section className={`${panel} space-y-2`} aria-label="Brain notes">
            <h2 className={h2}>Its notes</h2>
            <p className="text-xs text-muted">
              Kept in <code>{s.notes_file}</code>. The brain reads them back as untrusted data.
            </p>
            <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-bg p-2 font-mono text-xs">{notes || "Nothing yet."}</pre>
          </section>
          {!s.killed && (
            <button type="button" className={danger} onClick={() => act(() => api.brainKill(true))}>
              Stop the brain
            </button>
          )}
        </>
      )}
    </main>
  );
}
