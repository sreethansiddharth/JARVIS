import { useState } from "react";
import { api, type Approval } from "../lib/api";

/** The Approve button is enabled for normal actions, and for dangerous ones only once the exact name is typed. */
export function canApprove(a: Pick<Approval, "requires_confirmation" | "confirm_target">, typed: string): boolean {
  if (!a.requires_confirmation) return true;
  return !!a.confirm_target && typed === a.confirm_target;
}

interface Props {
  approvals: Approval[];
  busy: Set<string>;
  error: string | null;
  onApprove: (id: string, confirmName?: string, confirmContent?: boolean) => void;
  onReject: (id: string) => void;
  onApproveBatch: (ids: string[]) => void;
  /** True while at least one project has auto-approval running: show the always-visible Pause button. */
  autoActive?: boolean;
  onPauseAuto?: () => void;
}

const TIER_STYLE: Record<number, string> = {
  1: "border-ok/40 text-ok",
  2: "border-warn/40 text-warn",
  3: "border-danger/50 text-danger",
};

/** v1.11: what the brain proposed - the EXACT tool call (sensitive values hidden until revealed), its warnings, and its
 *  AI-written note kept clearly apart. */
function BrainBlock({ a, readIt, setReadIt }: { a: Approval; readIt: boolean; setReadIt: (v: boolean) => void }) {
  const b = a.brain!;
  const [shown, setShown] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="mt-3 space-y-2 text-sm">
      {b.dry_run && <p className="rounded border border-accent/50 bg-accent/10 px-2 py-1 text-xs text-accent">Dry run: approving runs nothing.</p>}
      {b.influenced && (
        <p className="rounded border border-warn/60 bg-warn/10 px-2 py-1 text-xs text-warn">
          Influenced by external content: this run read emails/files. Check the exact call below.
        </p>
      )}
      {b.copied_external && <p className="rounded border border-warn/60 bg-warn/10 px-2 py-1 text-xs text-warn">Contains text copied from an email or file.</p>}
      {b.sensitive.length > 0 && (
        <p className="rounded border border-danger/60 bg-danger/10 px-2 py-1 text-xs text-danger">Possibly sensitive: {b.sensitive.join(", ").replace(/_/g, " ")}</p>
      )}
      <div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs uppercase tracking-wider text-muted">Exact call: {a.tool}</span>
          {b.has_hidden && (
            <button
              type="button"
              className="text-xs text-accent underline"
              onClick={() =>
                shown
                  ? setShown(null)
                  : api
                      .brainReveal(a.id)
                      .then((r) => setShown(r.arguments))
                      .catch((e) => setErr(e instanceof Error ? e.message : "Could not reveal."))
              }
            >
              {shown ? "Hide" : "Reveal hidden values"}
            </button>
          )}
        </div>
        <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap break-words rounded bg-bg p-2 font-mono text-xs" aria-label="Exact arguments">
          {JSON.stringify(shown ?? b.args, null, 2)}
        </pre>
        {err && <p className="text-xs text-danger">{err}</p>}
      </div>
      {(b.description || b.reason) && (
        <p className="rounded border border-line p-2 text-xs text-muted">
          <span className="font-semibold">Brain's note (AI-written, not the action):</span> {b.description}
          {b.reason ? ` — ${b.reason}` : ""}
        </p>
      )}
      {b.needs_content_confirm && (
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1 h-5 w-5" checked={readIt} onChange={(e) => setReadIt(e.target.checked)} />
          <span>I've read the exact content above and approve sending/using exactly that.</span>
        </label>
      )}
    </div>
  );
}

function Card({ a, busy, onApprove, onReject }: { a: Approval; busy: boolean } & Pick<Props, "onApprove" | "onReject">) {
  const [typed, setTyped] = useState("");
  const [readIt, setReadIt] = useState(false);
  const needsRead = !!a.brain?.needs_content_confirm || (!!a.influenced && !a.brain);
  const ok = canApprove(a, typed) && (!needsRead || readIt);
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-4" data-testid={`approval-${a.id}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <span className={`rounded-full border px-2 py-0.5 font-semibold ${TIER_STYLE[a.tier]}`}>Tier {a.tier}</span>
        <span className="rounded-full border border-line px-2 py-0.5 text-muted">{a.mode === "safe" ? "Safe mode" : "Batch mode"}</span>
        <span className="font-mono text-muted">{a.tool}</span>
        {a.agent_label && <span className="rounded-full border border-accent/40 px-2 py-0.5 text-accent">Agent: {a.agent_label}</span>}
      </div>
      <p className="break-words text-sm leading-relaxed">{a.summary}</p>
      {a.paths.length > 0 && (
        <ul className="mt-2 space-y-1">
          {a.paths.map((p) => (
            <li key={p} className="break-all rounded bg-bg px-2 py-1 font-mono text-xs text-accent">
              {p}
            </li>
          ))}
        </ul>
      )}
      {a.brain && <BrainBlock a={a} readIt={readIt} setReadIt={setReadIt} />}
      {a.influenced && !a.brain && (
        <div className="mt-3 space-y-2 text-sm">
          <p className="rounded border border-warn/60 bg-warn/10 px-2 py-1 text-xs text-warn">
            Proposed after reading outside content (an email, message, file or web page), and it sends data out. Check every word
            below: outside text can try to steer JARVIS.
          </p>
          <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded bg-bg p-2 font-mono text-xs" aria-label="Exact arguments">
            {JSON.stringify(a.arguments, null, 2)}
          </pre>
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1 h-5 w-5" checked={readIt} onChange={(e) => setReadIt(e.target.checked)} />
            <span>I've read the exact content above and approve sending exactly that.</span>
          </label>
        </div>
      )}
      {a.preview && !a.brain && (
        <pre className="mt-3 max-h-56 overflow-auto rounded bg-bg p-3 font-mono text-xs leading-snug text-ink/90" aria-label="Preview">
          {a.preview}
        </pre>
      )}
      {a.requires_confirmation && (
        <label className="mt-3 block text-sm">
          <span className="text-danger">
            This cannot be undone. Type <b className="font-mono">{a.confirm_target}</b> to enable Approve.
          </span>
          <input
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-label="Type the name to confirm"
            className="mt-1 block min-h-12 w-full rounded-lg border border-danger/50 bg-bg px-3 font-mono text-base text-ink outline-none focus:border-danger"
          />
        </label>
      )}
      <div className="mt-4 grid grid-cols-2 gap-3">
        <button
          type="button"
          onClick={() => onReject(a.id)}
          disabled={busy}
          className="min-h-12 rounded-lg border border-line bg-panel text-base font-semibold text-ink active:bg-line disabled:opacity-50"
        >
          Reject
        </button>
        <button
          type="button"
          onClick={() =>
            needsRead ? onApprove(a.id, a.requires_confirmation ? typed : undefined, readIt) : onApprove(a.id, a.requires_confirmation ? typed : undefined)
          }
          disabled={busy || !ok}
          className="min-h-12 rounded-lg bg-accent text-base font-bold text-bg active:bg-accent-dim disabled:cursor-not-allowed disabled:bg-line disabled:text-muted"
        >
          {busy ? "Working..." : "Approve"}
        </button>
      </div>
    </li>
  );
}

export default function ApprovalPanel({ approvals, busy, error, onApprove, onReject, onApproveBatch, autoActive, onPauseAuto }: Props) {
  // Offer one-click approval for groups of 2+ Batch-mode actions in the same project folder.
  const groups = new Map<string, Approval[]>();
  for (const a of approvals) {
    if (a.mode === "batch" && a.project) groups.set(a.project, [...(groups.get(a.project) ?? []), a]);
  }
  const batches = [...groups.entries()].filter(([, list]) => list.length > 1 && list.length <= 50);

  return (
    <section aria-label="Approvals" className="flex h-full flex-col">
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-muted">Pending approvals</h2>
      {autoActive && (
        <div role="status" className="mb-3 flex items-center justify-between gap-3 rounded-lg border border-warn/60 bg-warn/10 p-3 text-sm">
          <span>Auto-approval is ON for a project (new files only).</span>
          <button type="button" onClick={onPauseAuto} className="min-h-10 shrink-0 rounded-lg bg-warn px-3 font-bold text-bg">
            Pause auto-approval
          </button>
        </div>
      )}
      {error && (
        <p role="alert" className="mb-3 rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
          {error}
        </p>
      )}
      {batches.map(([project, list]) => (
        <button
          key={project}
          type="button"
          onClick={() => onApproveBatch(list.map((a) => a.id))}
          disabled={list.some((a) => busy.has(a.id))}
          className="mb-3 min-h-12 rounded-lg border border-accent/60 bg-accent/10 px-3 text-sm font-semibold text-accent disabled:opacity-50"
        >
          Approve all {list.length} actions in "{project}"
        </button>
      ))}
      {approvals.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">
          Nothing is waiting for approval.
        </p>
      ) : (
        <ul className="space-y-3 overflow-y-auto pb-4">
          {approvals.map((a) => (
            <Card key={a.id} a={a} busy={busy.has(a.id)} onApprove={onApprove} onReject={onReject} />
          ))}
        </ul>
      )}
    </section>
  );
}
