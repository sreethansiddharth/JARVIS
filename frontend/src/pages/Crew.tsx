import { useCallback, useEffect, useState } from "react";
import { area, btn, danger, ErrorBox, h2, panel, Pill, primary, usePoll, when } from "../components/factory/ui";
import { crew, parseTasks, type CrewList, type CrewSettings, type CrewTask } from "../lib/crew";
import Markdown from "../lib/markdown";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const LIVE = ["queued", "running", "waiting"];

function TaskRow({ t, onAct, onApprovals }: { t: CrewTask; onAct: (fn: () => Promise<unknown>) => void; onApprovals: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3" data-testid={`task-${t.position}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted">#{t.position + 1}</span>
        <span className="min-w-0 flex-1 text-sm font-semibold">{t.title}</span>
        <Pill status={t.status === "waiting" ? "needs_approval" : t.status} />
      </div>
      {t.status === "waiting" && (
        <p className="mt-2 text-sm text-warn">
          Waiting for your decision on its approval card.{" "}
          <button type="button" className="underline" onClick={onApprovals}>
            Open Approvals
          </button>
        </p>
      )}
      {t.result && (
        <div className="mt-2 text-sm">
          <Markdown text={t.result} />
        </div>
      )}
      {t.error && <p className="mt-2 text-sm text-danger">{t.error}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {LIVE.includes(t.status) && (
          <button type="button" className={btn} onClick={() => onAct(() => crew.cancelTask(t.id))}>
            Cancel
          </button>
        )}
        {["failed", "cancelled", "interrupted"].includes(t.status) && (
          <button type="button" className={btn} onClick={() => onAct(() => crew.retryTask(t.id))}>
            Retry
          </button>
        )}
        {t.trace.length > 0 && (
          <button type="button" className="text-xs text-accent underline" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? "Hide steps" : `${t.trace.length} step(s)`}
          </button>
        )}
        <span className="text-xs text-muted">
          {t.model_calls} model call(s){t.finished_at ? ` · finished ${when(t.finished_at)}` : ""}
        </span>
      </div>
      {open && (
        <ol className="mt-2 space-y-1 text-xs">
          {t.trace.map((s, i) => (
            <li key={i} className={`rounded border border-line bg-bg p-1 font-mono ${s.ok ? "" : "text-warn"}`}>
              {s.tool}({JSON.stringify(s.args)}) {s.decision ? `-> ${s.decision}` : s.ok ? "ok" : `-> ${s.error ?? "failed"}`}
              {s.auto_approved ? " [auto-approved]" : ""}
            </li>
          ))}
        </ol>
      )}
    </li>
  );
}

function ListCard({ l, onAct, onApprovals }: { l: CrewList; onAct: (fn: () => Promise<unknown>) => void; onApprovals: () => void }) {
  const done = l.tasks.filter((t) => t.status === "done").length;
  return (
    <section className={`${panel} space-y-2`} aria-label={`Task list from ${when(l.created_at)}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Pill status={l.status === "awaiting_start" ? "needs_approval" : l.status} />
        <span className="text-sm">
          {done}/{l.tasks.length} done
        </span>
        <span className="text-xs text-muted">
          from {l.source} · {when(l.created_at)}
          {l.auto_safe ? " · small safe steps auto-approved" : ""}
        </span>
      </div>
      {l.status === "awaiting_start" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">
          <span className="flex-1">Not started. Approve its card, or start it here.</span>
          <button type="button" className={primary} onClick={() => onAct(() => crew.start(l.id))}>
            Start now
          </button>
        </div>
      )}
      <ul className="space-y-2">
        {l.tasks.map((t) => (
          <TaskRow key={t.id} t={t} onAct={onAct} onApprovals={onApprovals} />
        ))}
      </ul>
      {(l.status === "running" || l.status === "awaiting_start") && (
        <button type="button" className={danger} onClick={() => window.confirm("Cancel every unfinished task in this list?") && onAct(() => crew.cancel(l.id))}>
          Cancel the list
        </button>
      )}
    </section>
  );
}

export default function Crew({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [lists, setLists] = useState<CrewList[]>([]);
  const [settings, setSettings] = useState<CrewSettings | null>(null);
  const [text, setText] = useState("");
  const [autoSafe, setAutoSafe] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    crew
      .lists()
      .then((r) => {
        setLists(r.lists);
        setSettings(r.settings);
      })
      .catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);
  usePoll(lists.some((l) => l.status === "running" || l.status === "awaiting_start"), load, 2000);

  const tasks = parseTasks(text);
  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await act(async () => {
      await crew.create(tasks, autoSafe);
      setText("");
    });
    setBusy(false);
  };
  const toggle = (k: "autostart" | "auto_safe") => (e: React.ChangeEvent<HTMLInputElement>) =>
    act(async () => setSettings((await crew.setSettings({ [k]: e.target.checked })).settings));
  const max = settings?.max_tasks ?? 10;

  return (
    <main className="mx-auto h-full max-w-3xl space-y-4 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Task Crew</h1>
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
      {settings && !settings.llm_configured && (
        <p className="rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">No AI model is configured; set the model keys in .env.</p>
      )}
      <form onSubmit={submit} className={`${panel} space-y-3`} aria-label="New task list">
        <h2 className={h2}>Several things at once</h2>
        <p className="text-sm text-muted">
          One task per line. Each gets its own JARVIS agent with the usual tools, and they work at the same time. Every
          change still shows up as an approval card (tagged with its task), and the agent continues once you decide. You
          can also just list them in chat.
        </p>
        <textarea
          aria-label="Tasks, one per line"
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={5}
          className={area}
          placeholder={"Make a folder 'trip' with a packing list\nSearch the web for the best budget laptops and write a short report\nDraft a WhatsApp to Ravi saying I'll be late"}
        />
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" checked={autoSafe} onChange={(e) => setAutoSafe(e.target.checked)} className="mt-1" />
          <span>
            Auto-approve small safe steps for this list <span className="text-muted">(only creating new files/folders inside a project folder; deletes, moves, edits, messages and git always ask you)</span>
          </span>
        </label>
        <div className="flex items-center gap-3">
          <button type="submit" className={primary} disabled={busy || tasks.length === 0 || tasks.length > max}>
            {busy ? "Starting..." : tasks.length ? `Start ${tasks.length} task${tasks.length === 1 ? "" : "s"}` : "Start"}
          </button>
          {tasks.length > max && <span className="text-sm text-danger">At most {max} at a time.</span>}
        </div>
      </form>

      {settings && (
        <section className={`${panel} space-y-2`} aria-label="Lists from chat">
          <h2 className={h2}>Lists you give in chat</h2>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={settings.autostart} onChange={toggle("autostart")} className="mt-1" />
            <span>
              Start them without asking <span className="text-muted">(otherwise one "Run N tasks" card appears in Approvals first)</span>
            </span>
          </label>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={settings.auto_safe} onChange={toggle("auto_safe")} className="mt-1" />
            <span>Auto-approve their small safe steps (new files/folders only)</span>
          </label>
        </section>
      )}

      {lists.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">No task lists yet.</p>
      ) : (
        lists.map((l) => <ListCard key={l.id} l={l} onAct={act} onApprovals={onBack} />)
      )}
    </main>
  );
}
