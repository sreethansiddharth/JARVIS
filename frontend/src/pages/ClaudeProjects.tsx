import { useCallback, useEffect, useState } from "react";
import ClaudeQuestions from "../components/ClaudeQuestions";
import { area, btn, danger, ErrorBox, h2, input, panel, Pill, primary, usePoll, when } from "../components/factory/ui";
import { claude, type ClaudeInfo, type ClaudeProject } from "../lib/claudeCode";
import Markdown from "../lib/markdown";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const LIVE = ["running", "waiting", "awaiting_start"];
const KIND: Record<string, string> = { claude: "Claude", tool: "Step", jarvis: "JARVIS", you: "You", question: "Asked you" };

function ProjectCard({ p, onAct, onApprovals }: { p: ClaudeProject; onAct: (fn: () => Promise<unknown>) => Promise<void>; onApprovals: () => void }) {
  const [open, setOpen] = useState(p.status === "running" || p.status === "waiting");
  const [text, setText] = useState("");
  const pendingQs = p.questions.filter((q) => q.status === "pending").map((q) => ({ ...q, project: p.name }));
  const log = open ? p.log.slice(-80) : [];
  return (
    <section className={`${panel} space-y-3`} aria-label={`Claude project ${p.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 text-base font-bold">{p.name}</span>
        <Pill status={p.status === "waiting" || p.status === "awaiting_start" ? "needs_approval" : p.status} />
      </div>
      <p className="break-all font-mono text-xs text-accent">{p.folder}</p>
      <p className="text-xs text-muted">
        {p.mode === "vscode" ? "Claude in VS Code" : "background, approvals here"} · from {p.source} · {when(p.created_at)}
        {p.mode === "vscode" ? "" : p.auto_edits ? " · edits in the folder allowed" : " · every edit asks"}
        {p.turns ? ` · ${p.turns} turns` : ""}
      </p>
      {p.status === "awaiting_start" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">
          <span className="flex-1">Not started. Approve its card, or start it here.</span>
          <button type="button" className={primary} onClick={() => onAct(() => claude.start(p.id))}>
            Start now
          </button>
        </div>
      )}
      {p.status === "waiting" && pendingQs.length === 0 && (
        <p className="text-sm text-warn">
          Claude is waiting for your decision on an approval card.{" "}
          <button type="button" className="underline" onClick={onApprovals}>
            Open Approvals
          </button>
        </p>
      )}
      <ClaudeQuestions questions={pendingQs} onAnswer={(id, a) => onAct(() => claude.answer(id, a))} />
      {p.result && (
        <div className="rounded-lg border border-line bg-bg p-3 text-sm">
          <Markdown text={p.result} />
        </div>
      )}
      {p.error && <p className="text-sm text-danger">{p.error}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="text-xs text-accent underline" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide what Claude is doing" : `Show what Claude is doing (${p.log.length})`}
        </button>
        {(p.status === "running" || p.status === "waiting" || p.status === "awaiting_start") && (
          <button type="button" className={danger} onClick={() => window.confirm(`Stop Claude on ${p.name}?`) && onAct(() => claude.cancel(p.id))}>
            Stop
          </button>
        )}
      </div>
      {open && (
        <ol className="max-h-96 space-y-1 overflow-y-auto text-xs" aria-label="Live log">
          {log.map((e, i) => (
            <li key={i} className={`rounded border border-line bg-bg p-2 ${e.kind === "you" ? "border-accent/40" : ""}`}>
              <span className={`mr-2 font-semibold ${e.kind === "claude" ? "text-accent" : "text-muted"}`}>{KIND[e.kind] ?? e.kind}</span>
              <span className="whitespace-pre-wrap break-words">{e.text}</span>
            </li>
          ))}
          {log.length === 0 && <li className="text-muted">Nothing yet.</li>}
        </ol>
      )}
      {["done", "failed", "cancelled", "interrupted"].includes(p.status) && (
        <form
          className="flex flex-col gap-2 sm:flex-row"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) onAct(() => claude.message(p.id, text.trim())).then(() => setText(""));
          }}
        >
          <input
            aria-label={`Message to Claude about ${p.name}`}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={
              p.mode === "vscode" ? "Open Claude in VS Code with this message" : p.status === "done" ? "Ask for a change, e.g. add dark mode" : "Continue where it stopped"
            }
            maxLength={8000}
            className={`${input} mt-0 flex-1`}
          />
          <button type="submit" className={primary} disabled={!text.trim()}>
            Send to Claude
          </button>
        </form>
      )}
    </section>
  );
}

export default function ClaudeProjects({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [projects, setProjects] = useState<ClaudeProject[]>([]);
  const [info, setInfo] = useState<ClaudeInfo | null>(null);
  const [name, setName] = useState("");
  const [idea, setIdea] = useState("");
  const [autoEdits, setAutoEdits] = useState(true);
  const [mode, setMode] = useState<"vscode" | "background">("vscode");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    claude
      .projects()
      .then((r) => {
        setProjects(r.projects);
        setInfo(r.info);
      })
      .catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);
  usePoll(projects.some((p) => LIVE.includes(p.status)), load, 2000);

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
      await claude.create(name.trim(), idea.trim(), autoEdits, mode);
      setName("");
      setIdea("");
    });
    setBusy(false);
  };

  return (
    <main className="mx-auto h-full max-w-3xl space-y-4 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Build with Claude</h1>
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
      {info && !info.available && (
        <p className="rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">
          Claude Code isn't installed for JARVIS. On the PC run <code>.venv\Scripts\python -m pip install -r requirements-claude.txt</code>, then restart JARVIS.
        </p>
      )}
      <form onSubmit={submit} className={`${panel} space-y-3`} aria-label="New Claude project">
        <h2 className={h2}>New project</h2>
        <p className="text-sm text-muted">
          JARVIS creates the folder in your workspace{info ? ` (${info.workspace})` : ""}, opens it in VS Code, and Claude Code asks what it needs, writes
          REQUIREMENTS.md and builds it. Its questions and every command it wants to run show up here and in Approvals, on any device. You can also just
          ask in chat.
        </p>
        <label className="block text-sm">
          Project name
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="habit-tracker" className={input} />
        </label>
        <label className="block text-sm">
          Your idea
          <textarea
            value={idea}
            onChange={(e) => setIdea(e.target.value)}
            rows={6}
            maxLength={20000}
            className={area}
            placeholder="A web app to track daily habits with streaks and a weekly chart. Simple, works on my phone..."
          />
        </label>
        <fieldset className="space-y-2 text-sm">
          <legend className="mb-1">Where should Claude work?</legend>
          <label className="flex items-start gap-2">
            <input type="radio" name="mode" checked={mode === "vscode"} onChange={() => setMode("vscode")} className="mt-1" />
            <span>
              <b>In VS Code</b> <span className="text-muted">(Claude's panel opens in the new folder with the build prompt typed in; press Enter there and work with it at the laptop)</span>
            </span>
          </label>
          <label className="flex items-start gap-2">
            <input type="radio" name="mode" checked={mode === "background"} onChange={() => setMode("background")} className="mt-1" />
            <span>
              <b>In the background</b> <span className="text-muted">(JARVIS runs Claude; its questions and commands come here and to your phone)</span>
            </span>
          </label>
        </fieldset>
        <label className={`flex items-start gap-2 text-sm ${mode === "vscode" ? "hidden" : ""}`}>
          <input type="checkbox" checked={autoEdits} onChange={(e) => setAutoEdits(e.target.checked)} className="mt-1" />
          <span>
            Let Claude edit files inside the project folder without asking <span className="text-muted">(commands, web access and anything outside the folder always ask you)</span>
          </span>
        </label>
        <button type="submit" className={primary} disabled={busy || !name.trim() || idea.trim().length < 10 || (mode === "background" && info !== null && !info.available)}>
          {busy ? "Starting..." : "Create and start"}
        </button>
      </form>

      {projects.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">No Claude projects yet.</p>
      ) : (
        projects.map((p) => <ProjectCard key={p.id} p={p} onAct={act} onApprovals={onBack} />)
      )}
    </main>
  );
}
