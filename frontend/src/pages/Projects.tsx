import { useCallback, useEffect, useRef, useState } from "react";
import { api, getToken, type Plan, type PlanVersion, type Project, type ProjectAgent, type ProjectLog } from "../lib/api";
import { lines, moveVersion, removeVersion, STATUS_LABEL, updateVersion } from "../lib/plan";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const ACTIVE = ["planning", "building", "integrating"];
const btn = "min-h-11 rounded-lg border border-line px-3 text-sm font-semibold disabled:opacity-50";
const primary = "min-h-11 rounded-lg bg-accent px-4 text-sm font-bold text-bg disabled:opacity-50";

function Budget({ p }: { p: Project }) {
  const pct = Math.min(100, Math.round((p.calls_used / Math.max(1, p.call_budget)) * 100));
  return (
    <div aria-label="Call budget">
      <div className="mb-1 flex justify-between text-xs text-muted">
        <span>Model calls</span>
        <span>
          {p.calls_used} / {p.call_budget}
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded bg-line" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className={`h-full ${pct >= 90 ? "bg-warn" : "bg-accent"}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function VersionEditor({
  v,
  index,
  count,
  onChange,
  onRemove,
  onMove,
}: {
  v: PlanVersion;
  index: number;
  count: number;
  onChange: (patch: Partial<PlanVersion>) => void;
  onRemove: () => void;
  onMove: (d: -1 | 1) => void;
}) {
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3" data-testid={`version-${v.folder}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted">#{index + 1}</span>
        <input
          aria-label={`Name of ${v.folder}`}
          value={v.name}
          onChange={(e) => onChange({ name: e.target.value })}
          className="min-h-10 min-w-0 flex-1 rounded-lg border border-line bg-bg px-2 text-sm font-semibold"
        />
        <button type="button" className={btn} aria-label={`Move ${v.folder} up`} disabled={index === 0} onClick={() => onMove(-1)}>
          Up
        </button>
        <button type="button" className={btn} aria-label={`Move ${v.folder} down`} disabled={index === count - 1} onClick={() => onMove(1)}>
          Down
        </button>
        <button type="button" className={`${btn} text-danger`} aria-label={`Remove ${v.folder}`} onClick={onRemove} disabled={count <= 1}>
          Remove
        </button>
      </div>
      <p className="mb-1 font-mono text-xs text-accent">
        {v.folder}/ {v.depends_on.length > 0 && <span className="text-muted">needs {v.depends_on.join(", ")}</span>}
      </p>
      <label className="block text-xs text-muted">
        Scope
        <textarea
          aria-label={`Scope of ${v.folder}`}
          value={v.scope}
          onChange={(e) => onChange({ scope: e.target.value })}
          rows={2}
          className="mt-1 w-full rounded-lg border border-line bg-bg p-2 text-sm text-ink"
        />
      </label>
      <label className="mt-2 block text-xs text-muted">
        Deliverables (one per line)
        <textarea
          aria-label={`Deliverables of ${v.folder}`}
          value={v.deliverables.join("\n")}
          onChange={(e) => onChange({ deliverables: lines(e.target.value) })}
          rows={2}
          className="mt-1 w-full rounded-lg border border-line bg-bg p-2 text-sm text-ink"
        />
      </label>
      <p className="mt-2 text-xs text-muted">
        Checks: {v.checks.length ? v.checks.map((c) => <code key={c} className="mr-2 rounded bg-bg px-1">{c}</code>) : "none (render only)"}
      </p>
    </li>
  );
}

function PlanReview({ p, onChanged }: { p: Project; onChanged: (p: Project) => void }) {
  const [plan, setPlan] = useState<Plan>(p.plan as Plan);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const edit = (next: Plan) => {
    setPlan(next);
    setDirty(true);
  };
  const run = async (fn: () => Promise<Project>) => {
    setBusy(true);
    setError(null);
    try {
      if (dirty) await api.savePlan(p.id, plan); // approve what is on screen, never an older saved plan
      setDirty(false);
      onChanged(await fn());
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.savePlan(p.id, plan);
      setPlan(r.project.plan as Plan);
      setDirty(false);
      onChanged(r.project);
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section aria-label="Plan review" className="space-y-3">
      <p className="rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm">
        Nothing has been created yet. Review the plan, change what you like, then approve it. Approving creates the project
        folder; every file, commit and merge after that still needs your approval.
      </p>
      <label className="block text-xs text-muted">
        Project folder name
        <input
          aria-label="Project name"
          value={plan.name}
          onChange={(e) => edit({ ...plan, name: e.target.value })}
          className="mt-1 min-h-10 w-full rounded-lg border border-line bg-bg px-2 text-sm text-ink"
        />
      </label>
      {plan.summary && <p className="text-sm text-muted">{plan.summary}</p>}
      <ol className="space-y-3">
        {plan.versions.map((v, i) => (
          <VersionEditor
            key={v.folder}
            v={v}
            index={i}
            count={plan.versions.length}
            onChange={(patch) => edit(updateVersion(plan, v.folder, patch))}
            onRemove={() => edit(removeVersion(plan, v.folder))}
            onMove={(d) => edit(moveVersion(plan, v.folder, d))}
          />
        ))}
      </ol>
      {plan.integration_checks.length > 0 && (
        <p className="text-xs text-muted">Integration checks: {plan.integration_checks.join(", ")}</p>
      )}
      {error && (
        <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={btn} onClick={save} disabled={busy || !dirty}>
          Save changes
        </button>
        <button
          type="button"
          className={primary}
          disabled={busy}
          onClick={() => run(async () => (await api.projectAction(p.id, "approve-plan")).project)}
        >
          Approve plan and start
        </button>
        <button type="button" className={`${btn} text-danger`} disabled={busy} onClick={() => run(async () => (await api.projectAction(p.id, "cancel")).project)}>
          Discard
        </button>
      </div>
    </section>
  );
}

const AGENT_STYLE: Record<string, string> = {
  planned: "text-muted",
  building: "text-accent",
  checking: "text-accent",
  fixing: "text-warn",
  done: "text-ok",
  failed: "text-danger",
  cancelled: "text-muted",
};

function AgentRow({ a, logs }: { a: ProjectAgent; logs: ProjectLog[] }) {
  const [open, setOpen] = useState(false);
  const mine = logs.filter((l) => l.agent_id === a.id);
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3" data-testid={`agent-${a.version_id ?? "integration"}`}>
      <button type="button" className="flex w-full items-center justify-between text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="text-sm font-semibold">{a.name}</span>
        <span className={`text-xs font-semibold ${AGENT_STYLE[a.status]}`}>
          {a.status}
          {a.fix_attempts > 0 ? ` (fix ${a.fix_attempts}/3)` : ""}
        </span>
      </button>
      {a.error && <p className="mt-1 text-xs text-danger">{a.error}</p>}
      {a.checks.length > 0 && (
        <ul className="mt-2 space-y-0.5 text-xs">
          {a.checks.map((c) => (
            <li key={c.command} className={c.ok ? "text-ok" : "text-danger"}>
              {c.ok ? "pass" : "FAIL"} - <code>{c.command}</code>
            </li>
          ))}
        </ul>
      )}
      {open && (
        <ol className="mt-2 max-h-48 space-y-0.5 overflow-y-auto rounded bg-bg p-2 font-mono text-xs" aria-label={`Log of ${a.name}`}>
          {mine.length === 0 && <li className="text-muted">No log yet.</li>}
          {mine.map((l) => (
            <li key={l.id} className={l.level === "error" ? "text-danger" : l.level === "warning" ? "text-warn" : ""}>
              {l.message}
            </li>
          ))}
        </ol>
      )}
    </li>
  );
}

function AutoApproval({ p, onChanged }: { p: Project; onChanged: (p: Project) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const call = async (fn: () => Promise<{ project: Project }>) => {
    setError(null);
    try {
      onChanged((await fn()).project);
      setConfirming(false);
    } catch (e) {
      setError(msg(e));
    }
  };
  const live = p.auto_approve && !p.auto_paused && !p.auto_paused_everywhere;
  return (
    <section aria-label="Auto-approval" className="rounded-xl border border-line p-3">
      <h3 className="text-sm font-semibold">Auto-approval {live ? "(ON)" : p.auto_approve ? "(paused)" : "(off)"}</h3>
      <p className="mt-1 text-xs text-muted">
        When on, only creating NEW files and folders inside this project is approved for you. Changing or deleting files,
        installs, git commits, merges, anything outside the project, and anything sensitive always asks you. It is logged as
        auto-approved. {p.auto_approve && `Used today: ${p.auto_count_today}.`}
      </p>
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        {!p.auto_approve && !confirming && (
          <button type="button" className={btn} onClick={() => setConfirming(true)}>
            Turn on...
          </button>
        )}
        {!p.auto_approve && confirming && (
          <>
            <button type="button" className={primary} onClick={() => call(() => api.setAutoApprove(p.id, true, true))}>
              Yes, auto-approve new files in this project
            </button>
            <button type="button" className={btn} onClick={() => setConfirming(false)}>
              Keep asking
            </button>
          </>
        )}
        {p.auto_paused_everywhere && (
          <button type="button" className={btn} onClick={() => api.pauseAllAuto(false).then(() => api.project(p.id)).then((r) => onChanged(r.project)).catch((e) => setError(msg(e)))}>
            Resume auto-approval for all projects
          </button>
        )}
        {p.auto_approve && (
          <>
            <button type="button" className={`${btn} border-warn text-warn`} onClick={() => call(() => api.pauseAutoApprove(p.id, !p.auto_paused))}>
              {p.auto_paused ? "Resume auto-approval" : "Pause auto-approval"}
            </button>
            <button type="button" className={btn} onClick={() => call(() => api.setAutoApprove(p.id, false))}>
              Turn off
            </button>
          </>
        )}
      </div>
    </section>
  );
}

function ProjectView({ id, onChanged }: { id: string; onChanged: () => void }) {
  const [p, setP] = useState<Project | null>(null);
  const [logs, setLogs] = useState<ProjectLog[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [addCalls, setAddCalls] = useState(100);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const [pr, lg] = await Promise.all([api.project(id), api.projectLogs(id)]);
      if (!alive.current) return;
      setP(pr.project);
      setLogs(lg.logs);
    } catch (e) {
      if (alive.current) setError(msg(e));
    }
  }, [id]);

  useEffect(() => {
    alive.current = true;
    refresh();
    const t = setInterval(refresh, 2000);
    return () => {
      alive.current = false;
      clearInterval(t);
    };
  }, [refresh]);

  const changed = (np: Project) => {
    setP(np);
    onChanged();
  };
  const act = async (a: "pause" | "resume" | "cancel") => {
    setError(null);
    try {
      changed((await api.projectAction(id, a)).project);
      refresh();
    } catch (e) {
      setError(msg(e));
    }
  };

  if (!p) return <p className="text-sm text-muted">{error ?? "Loading..."}</p>;
  const running = ACTIVE.includes(p.status);
  return (
    <div className="space-y-4" data-testid="project-view">
      <header>
        <h2 className="text-lg font-bold">{p.name}</h2>
        <p className="text-sm text-muted">{STATUS_LABEL[p.status] ?? p.status}</p>
        {p.root && <p className="break-all font-mono text-xs text-muted">{p.root}</p>}
      </header>
      {error && (
        <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
          {error}
        </p>
      )}
      {p.status === "failed" && p.error && (
        <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
          Stopped: {p.error}
        </p>
      )}
      {p.status === "failed" && p.root && (
        <button type="button" className={primary} onClick={() => act("resume")}>
          Retry from where it stopped
        </button>
      )}
      {p.status === "planning" && <p className="text-sm">The planner is working on a plan...</p>}
      {p.status === "plan_review" && p.plan && <PlanReview key={JSON.stringify(p.plan).length} p={p} onChanged={changed} />}
      {p.status !== "plan_review" && p.status !== "planning" && (
        <>
          <Budget p={p} />
          {p.waiting === "budget" && (
            <div role="status" className="rounded-lg border border-warn/60 bg-warn/10 p-3 text-sm">
              <p>The call budget is used up, so the build is paused.</p>
              <div className="mt-2 flex items-center gap-2">
                <input
                  type="number"
                  aria-label="Calls to add"
                  min={1}
                  value={addCalls}
                  onChange={(e) => setAddCalls(Number(e.target.value))}
                  className="min-h-11 w-24 rounded-lg border border-line bg-bg px-2"
                />
                <button
                  type="button"
                  className={primary}
                  onClick={async () => {
                    try {
                      changed((await api.continueProject(id, addCalls)).project);
                    } catch (e) {
                      setError(msg(e));
                    }
                  }}
                >
                  Continue
                </button>
              </div>
            </div>
          )}
          {p.waiting === "approval" && <p className="text-sm text-warn">Waiting for your approval in the Approvals tab.</p>}
          {p.paused && <p className="text-sm text-warn">Paused.</p>}
          {running && (
            <div className="flex flex-wrap gap-2">
              {p.paused ? (
                <button type="button" className={primary} onClick={() => act("resume")}>
                  Resume
                </button>
              ) : (
                <button type="button" className={btn} onClick={() => act("pause")}>
                  Pause
                </button>
              )}
              <button type="button" className={`${btn} text-danger`} onClick={() => act("cancel")}>
                Cancel build
              </button>
            </div>
          )}
          <ul className="space-y-2" aria-label="Agents">
            {(p.agents ?? []).map((a) => (
              <AgentRow key={a.id} a={a} logs={logs} />
            ))}
          </ul>
          {(running || p.auto_approve) && <AutoApproval p={p} onChanged={changed} />}
          {p.screenshots && p.screenshots.length > 0 && (
            <section aria-label="Screenshots" className="space-y-2">
              <h3 className="text-sm font-semibold">Screenshots</h3>
              {p.screenshots.map((s) => (
                <ScreenshotImg key={s} projectId={p.id} name={s} />
              ))}
            </section>
          )}
          {(p.status === "cancelled" || p.status === "failed") && (p.files ?? []).length > 0 && (
            <section aria-label="Files created" className="rounded-xl border border-line p-3">
              <h3 className="text-sm font-semibold">Files created or changed (kept on disk)</h3>
              <ul className="mt-2 space-y-0.5 font-mono text-xs">
                {(p.files ?? []).map((f) => (
                  <li key={f.path}>
                    {f.action}: {f.path}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {p.status === "done" && (
            <p className="rounded-lg border border-ok/40 bg-ok/10 p-3 text-sm">
              Done. Read <b>PROJECT_REPORT.md</b> in the project folder for what was built, the check results, known issues and
              how to run it. Nothing was pushed anywhere.
            </p>
          )}
        </>
      )}
    </div>
  );
}

/** Screenshots need the bearer token, so they are fetched with fetch() and shown from a blob URL. */
function ScreenshotImg({ projectId, name }: { projectId: string; name: string }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null;
    let dead = false;
    (async () => {
      try {
        const res = await fetch(`/api/projects/${projectId}/screenshots/${encodeURIComponent(name)}`, {
          headers: { Authorization: `Bearer ${getToken() ?? ""}` },
        });
        if (!res.ok || dead) return;
        url = URL.createObjectURL(await res.blob());
        setSrc(url);
      } catch {
        /* no preview */
      }
    })();
    return () => {
      dead = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [projectId, name]);
  return src ? <img src={src} alt={`Screenshot of ${name.replace(".png", "")}`} className="max-h-72 rounded border border-line" /> : null;
}

export default function Projects({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [desc, setDesc] = useState("");
  const [name, setName] = useState("");
  const [speed, setSpeed] = useState<"standard" | "careful">("standard");
  const [budget, setBudget] = useState(300);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.projects().then((r) => setProjects(r.projects)).catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api.createProject({ description: desc.trim(), name: name.trim() || undefined, speed, call_budget: budget });
      setDesc("");
      setName("");
      load();
      setSelected(r.project.id);
    } catch (err) {
      setError(msg(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto h-full max-w-3xl space-y-6 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Projects</h1>
        <div className="flex gap-2">
          <button type="button" onClick={onBack} className={btn}>
            Back
          </button>
          <button type="button" onClick={onLogout} className={btn}>
            Log out
          </button>
        </div>
      </header>
      {error && (
        <p role="alert" className="rounded-lg border border-danger/50 bg-danger/10 p-3 text-sm text-danger">
          {error}
        </p>
      )}
      {selected ? (
        <>
          <button type="button" className={btn} onClick={() => { setSelected(null); load(); }}>
            All projects
          </button>
          <ProjectView id={selected} onChanged={load} />
        </>
      ) : (
        <>
          <form onSubmit={create} className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-label="New project">
            <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Build a project</h2>
            <label className="block text-sm">
              What should it build?
              <textarea
                value={desc}
                onChange={(e) => setDesc(e.target.value)}
                rows={4}
                required
                minLength={10}
                maxLength={4000}
                className="mt-1 w-full rounded-lg border border-line bg-bg p-2 text-base"
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="block text-sm">
                Folder name (optional)
                <input value={name} onChange={(e) => setName(e.target.value)} className="mt-1 min-h-11 w-full rounded-lg border border-line bg-bg px-2" />
              </label>
              <label className="block text-sm">
                Speed
                <select
                  value={speed}
                  onChange={(e) => setSpeed(e.target.value as "standard" | "careful")}
                  className="mt-1 min-h-11 w-full rounded-lg border border-line bg-bg px-2"
                >
                  <option value="standard">Standard (batch where allowed)</option>
                  <option value="careful">Careful (approve each action)</option>
                </select>
              </label>
              <label className="block text-sm">
                Model-call budget
                <input
                  type="number"
                  min={10}
                  max={5000}
                  value={budget}
                  onChange={(e) => setBudget(Number(e.target.value))}
                  className="mt-1 min-h-11 w-full rounded-lg border border-line bg-bg px-2"
                />
              </label>
            </div>
            <button type="submit" className={primary} disabled={busy || desc.trim().length < 10}>
              {busy ? "Planning..." : "Create plan"}
            </button>
          </form>
          <section aria-label="Your projects">
            <h2 className="mb-2 text-sm font-semibold uppercase tracking-wider text-muted">Your projects</h2>
            {projects.length === 0 ? (
              <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">No projects yet.</p>
            ) : (
              <ul className="space-y-2">
                {projects.map((p) => (
                  <li key={p.id}>
                    <button type="button" onClick={() => setSelected(p.id)} className="flex min-h-14 w-full items-center justify-between rounded-xl border border-line bg-panel-2 px-3 text-left">
                      <span className="text-sm font-semibold">{p.name}</span>
                      <span className="text-xs text-muted">{STATUS_LABEL[p.status] ?? p.status}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </main>
  );
}
