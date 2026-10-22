import { useCallback, useEffect, useState } from "react";
import { factory, msg, type Run, type RunBrief } from "../../lib/factory";
import { area, btn, ErrorBox, h2, Json, panel, Pill, primary, usePoll, when } from "./ui";

const LIVE = ["queued", "running"];

function RunView({ oid, rid, onOpen }: { oid: string; rid: string; onOpen: (id: string) => void }) {
  const [r, setR] = useState<Run | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const load = useCallback(() => {
    factory.run(oid, rid).then((x) => setR(x.run)).catch((e) => setError(msg(e)));
  }, [oid, rid]);
  useEffect(load, [load]);
  usePoll(!!r && LIVE.includes(r.status), load, 1500);
  const act = async (fn: () => Promise<{ run: Run }>, open = false) => {
    setError(null);
    try {
      const x = await fn();
      if (open) onOpen(x.run.id);
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  if (!r) return <ErrorBox error={error} />;
  return (
    <section className={`${panel} space-y-3`} aria-label="Run detail">
      <ErrorBox error={error} />
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-bold">{r.agent_name}</h2>
        <Pill status={r.status} />
        <span className="text-xs text-muted">
          v{r.version} · {r.mode} · {r.calls} model calls · ~{r.tokens_est} tokens · {when(r.created_at)}
        </span>
      </div>
      {r.error && <p className="text-sm text-danger">{r.error}</p>}
      {r.review && (
        <div className="rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">
          <p>
            <span className="font-semibold">Human review:</span> {r.review.reason}
          </p>
          {r.review.status === "resolved" ? (
            <p className="text-xs text-muted">
              Resolved: {r.review.decision}
              {r.review.note ? ` - ${r.review.note}` : ""}
            </p>
          ) : (
            <div className="mt-2 space-y-2">
              <textarea aria-label="Review note" value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={area} placeholder="Note (optional)" />
              <div className="flex gap-2">
                <button type="button" className={primary} onClick={() => act(() => factory.resolveReview(oid, r.id, "accepted", note))}>
                  Accept result
                </button>
                <button type="button" className={btn} onClick={() => act(() => factory.resolveReview(oid, r.id, "rejected", note))}>
                  Reject result
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {LIVE.includes(r.status) && (
          <button type="button" className={btn} onClick={() => act(() => factory.cancelRun(oid, r.id))}>
            Cancel
          </button>
        )}
        {(r.status === "failed" || r.status === "cancelled") && !r.parent_run_id && r.mode === "production" && (
          <button type="button" className={btn} onClick={() => act(() => factory.retryRun(oid, r.id), true)}>
            Retry
          </button>
        )}
        {r.parent_run_id && (
          <button type="button" className={btn} onClick={() => onOpen(r.parent_run_id!)}>
            Open the team run
          </button>
        )}
      </div>
      {r.approvals && r.approvals.length > 0 && (
        <div className="text-sm">
          <h3 className={h2}>Files it proposed to save</h3>
          <ul className="ml-4 list-disc">
            {r.approvals.map((a) => (
              <li key={a.id}>
                {a.summary} - <Pill status={a.status} /> {a.status === "pending" && <span className="text-xs text-muted">(approve it in Approvals on the dashboard)</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <h3 className={h2}>Input</h3>
        <Json value={r.input} />
      </div>
      {r.output !== null && r.output !== undefined && (
        <div>
          <h3 className={h2}>Output (AI-generated)</h3>
          <Json value={r.output} />
        </div>
      )}
      {r.children.length > 0 && (
        <div>
          <h3 className={h2}>Team members</h3>
          <ul className="space-y-1">
            {r.children.map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => onOpen(c.id)} className="flex items-center gap-2 text-sm underline-offset-2 hover:underline">
                  {c.agent_name} <Pill status={c.status} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <h3 className={h2}>Trace</h3>
        <ol className="mt-1 space-y-1 text-xs">
          {r.trace.map((t, i) => (
            <li key={i} className="rounded border border-line bg-bg p-1 font-mono">
              {t.type === "model" && `model call ${t.step}${t.tool_calls?.length ? ` -> ${t.tool_calls.join(", ")}` : " (text only)"}${t.ms !== undefined ? ` · ${t.ms} ms` : ""}`}
              {t.type === "tool" && (
                <span className={t.ok ? "" : "text-danger"}>
                  {t.tool}({JSON.stringify(t.args)}) {t.ok ? "ok" : `refused: ${t.error ?? ""}`}
                  {t.simulated ? " [sandbox: simulated]" : ""}
                </span>
              )}
              {t.type === "member" && `member ${t.agent}: ${t.status}`}
              {t.type === "route" && `routed to ${t.to}: ${t.reason}`}
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

export default function Runs({ oid, openId, onOpen }: { oid: string; openId: string | null; onOpen: (id: string | null) => void }) {
  const [runs, setRuns] = useState<RunBrief[]>([]);
  const [review, setReview] = useState<RunBrief[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    Promise.all([factory.runs(oid), factory.review(oid)])
      .then(([a, b]) => {
        setRuns(a.runs);
        setReview(b.runs);
      })
      .catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load, openId]);
  usePoll(runs.some((r) => LIVE.includes(r.status)), load, 3000);

  const row = (r: RunBrief) => (
    <li key={r.id}>
      <button type="button" onClick={() => onOpen(r.id)} className="flex min-h-12 w-full flex-wrap items-center gap-2 rounded-xl border border-line bg-panel-2 px-3 text-left text-sm">
        <span className="min-w-0 flex-1 truncate font-semibold">{r.agent_name}</span>
        {r.parent_run_id && <span className="text-xs text-muted">(team member)</span>}
        <span className="text-xs text-muted">{when(r.created_at)}</span>
        <Pill status={r.status} />
      </button>
    </li>
  );
  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      {openId && (
        <>
          <button type="button" className={btn} onClick={() => onOpen(null)}>
            All runs
          </button>
          <RunView key={openId} oid={oid} rid={openId} onOpen={onOpen} />
        </>
      )}
      <section aria-label="Review queue">
        <h2 className={`${h2} mb-2`}>Human review queue ({review.length})</h2>
        {review.length === 0 ? <p className="text-sm text-muted">Nothing waiting for review.</p> : <ul className="space-y-2">{review.map(row)}</ul>}
      </section>
      <section aria-label="Run history">
        <h2 className={`${h2} mb-2`}>Run history</h2>
        {runs.length === 0 ? <p className="text-sm text-muted">No production runs yet.</p> : <ul className="space-y-2">{runs.map(row)}</ul>}
      </section>
    </div>
  );
}
