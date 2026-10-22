import { useCallback, useEffect, useState } from "react";
import Agents from "../components/factory/Agents";
import Discovery from "../components/factory/Discovery";
import Documents from "../components/factory/Documents";
import Opportunities from "../components/factory/Opportunities";
import Runs from "../components/factory/Runs";
import { area, btn, danger, ErrorBox, h2, input, panel, Pill, primary, usePoll, when } from "../components/factory/ui";

import { factory, msg, type Org, type Overview as OverviewData } from "../lib/factory";

type Tab = "overview" | "documents" | "discovery" | "opportunities" | "agents" | "runs";
const TABS: Tab[] = ["overview", "documents", "discovery", "opportunities", "agents", "runs"];

function NewOrg({ onCreated }: { onCreated: (o: Org) => void }) {
  const [f, setF] = useState({ name: "", industry: "", size_range: "", goals: "", constraints: "" });
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onCreated((await factory.createOrg({ ...f, consent })).org);
    } catch (err) {
      setError(msg(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className={`${panel} space-y-3`} aria-label="New organization">
      <h2 className={h2}>Add a business</h2>
      <ErrorBox error={error} />
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block text-sm">
          Name
          <input value={f.name} onChange={set("name")} required minLength={2} maxLength={80} className={input} />
        </label>
        <label className="block text-sm">
          Industry
          <input value={f.industry} onChange={set("industry")} maxLength={120} className={input} />
        </label>
        <label className="block text-sm">
          Size
          <input value={f.size_range} onChange={set("size_range")} maxLength={40} placeholder="e.g. 1-10 people" className={input} />
        </label>
      </div>
      <label className="block text-sm">
        Goals
        <textarea value={f.goals} onChange={set("goals")} rows={2} maxLength={2000} className={area} placeholder="What should improve?" />
      </label>
      <label className="block text-sm">
        Constraints
        <textarea value={f.constraints} onChange={set("constraints")} rows={2} maxLength={2000} className={area} placeholder="Sensitive data, rules, budget..." />
      </label>
      <div className="rounded-lg border border-line bg-panel-2 p-3 text-sm">
        <p className="font-semibold">How the data is handled</p>
        <ul className="ml-4 mt-1 list-disc text-muted">
          <li>Documents and answers are stored on this JARVIS server, separately for each business.</li>
          <li>Passages you or its agents use are sent to the AI provider set in JARVIS (Gemini or Groq) to be processed. Check that provider's terms before adding sensitive data.</li>
          <li>Agents only read this business's processed documents. Every file they save needs your approval.</li>
          <li>You can delete any document, or the whole business with all its data, at any time.</li>
        </ul>
        <label className="mt-2 flex items-center gap-2">
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> I understand and want to continue
        </label>
      </div>
      <button type="submit" className={primary} disabled={busy || !consent || f.name.trim().length < 2}>
        {busy ? "Creating..." : "Create"}
      </button>
    </form>
  );
}

function Overview({ oid, onTab, onOpenRun, onDeleted }: { oid: string; onTab: (t: Tab) => void; onOpenRun: (id: string) => void; onDeleted: () => void }) {
  const [o, setO] = useState<OverviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [edit, setEdit] = useState(false);
  const [budget, setBudget] = useState(0);
  const load = useCallback(() => {
    factory
      .overview(oid)
      .then((x) => {
        setO(x);
        setBudget(x.org.monthly_call_budget);
      })
      .catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load]);
  usePoll(!!o && o.recent_runs.some((r) => r.status === "queued" || r.status === "running"), load, 3000);
  if (!o) return <ErrorBox error={error} />;
  const u = o.usage;
  const pct = Math.min(100, Math.round((u.calls / Math.max(1, u.budget)) * 100));
  const del = async () => {
    const name = window.prompt(`This permanently deletes "${o.org.name}" with all its documents, agents, runs and usage. Type its name to confirm:`);
    if (name === null) return;
    try {
      await factory.deleteOrg(oid, name);
      onDeleted();
    } catch (e) {
      setError(msg(e));
    }
  };
  const save = async () => {
    try {
      await factory.updateOrg(oid, { monthly_call_budget: budget });
      setEdit(false);
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  const stat = (label: string, value: React.ReactNode, tab?: Tab) => (
    <button type="button" onClick={() => tab && onTab(tab)} className="rounded-xl border border-line bg-panel-2 p-3 text-left">
      <p className="text-xs uppercase tracking-wider text-muted">{label}</p>
      <p className="text-xl font-bold">{value}</p>
    </button>
  );
  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      {o.warnings.map((w) => (
        <p key={w} className="rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">
          {w}
        </p>
      ))}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {stat("Deployed agents", o.agents.deployed ?? 0, "agents")}
        {stat("Drafts / testing", (o.agents.draft ?? 0) + (o.agents.testing ?? 0) + (o.agents.approved ?? 0), "agents")}
        {stat("Needs review", o.review_queue, "runs")}
        {stat("Files waiting approval", o.pending_approvals)}
        {stat("Documents ready", o.documents.ready ?? 0, "documents")}
        {stat("Profile", o.profile_status ?? "none", "discovery")}
      </div>
      <section className={panel} aria-label="Usage">
        <h2 className={h2}>Usage this month</h2>
        <div className="mt-2 flex justify-between text-xs text-muted">
          <span>Model calls</span>
          <span>
            {u.calls} / {u.budget}
          </span>
        </div>
        <div className="h-2 overflow-hidden rounded bg-line" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div className={`h-full ${pct >= 90 ? "bg-warn" : "bg-accent"}`} style={{ width: `${pct}%` }} />
        </div>
        <p className="mt-2 text-xs text-muted">
          ~{u.tokens_est.toLocaleString()} tokens
          {u.estimated_cost !== null ? ` · estimated cost ${u.estimated_cost}` : ""}
          {Object.keys(u.by_purpose).length > 0 && ` · ${Object.entries(u.by_purpose).map(([k, v]) => `${k}: ${v.calls}`).join(", ")}`}. {u.note}
        </p>
        {edit ? (
          <div className="mt-2 flex items-center gap-2">
            <input type="number" min={1} max={100000} value={budget} onChange={(e) => setBudget(Number(e.target.value))} className={`${input} mt-0 w-32`} aria-label="Monthly call budget" />
            <button type="button" className={primary} onClick={save}>
              Save
            </button>
          </div>
        ) : (
          <button type="button" className={`${btn} mt-2`} onClick={() => setEdit(true)}>
            Change budget
          </button>
        )}
      </section>
      <section className={panel} aria-label="Recent runs">
        <h2 className={h2}>Recent runs</h2>
        {o.recent_runs.length === 0 ? (
          <p className="mt-2 text-sm text-muted">No runs yet.</p>
        ) : (
          <ul className="mt-2 space-y-1">
            {o.recent_runs.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => onOpenRun(r.id)} className="flex w-full items-center gap-2 text-left text-sm">
                  <span className="min-w-0 flex-1 truncate">{r.agent_name}</span>
                  <span className="text-xs text-muted">{when(r.created_at)}</span>
                  <Pill status={r.status} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className={panel} aria-label="How it works">
        <h2 className={h2}>How it works</h2>
        <ol className="ml-4 mt-1 list-decimal text-sm text-muted">
          <li>Upload documents and answer the discovery interview.</li>
          <li>Build and approve the company profile (facts, assumptions and unknowns kept apart).</li>
          <li>Find opportunities, then approve one: JARVIS designs an agent from a template.</li>
          <li>Add tests, run the evaluation (security tests included), approve and deploy.</li>
          <li>Run it here or from chat. Uncertain cases go to the review queue; saves need your approval.</li>
        </ol>
      </section>
      <button type="button" className={danger} onClick={del}>
        Delete this business and all its data
      </button>
    </div>
  );
}

export default function Factory({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [orgs, setOrgs] = useState<Org[]>([]);
  const [oid, setOid] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [agentId, setAgentId] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [killed, setKilled] = useState(false);
  const [llm, setLlm] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => {
    factory.orgs().then((r) => setOrgs(r.orgs)).catch((e) => setError(msg(e)));
    factory
      .status()
      .then((s) => {
        setKilled(s.killed);
        setLlm(s.llm_configured);
      })
      .catch(() => undefined);
  }, []);
  useEffect(load, [load]);

  const org = orgs.find((o) => o.id === oid);
  const openRun = (id: string | null) => {
    setRunId(id);
    setTab("runs");
  };
  const openAgent = (id: string | null) => {
    setAgentId(id);
    setTab("agents");
  };
  const toggleKill = async () => {
    if (!killed && !window.confirm("Pause ALL Agent Factory production runs for every business?")) return;
    try {
      setKilled((await factory.killSwitch(!killed)).killed);
    } catch (e) {
      setError(msg(e));
    }
  };

  return (
    <main className="mx-auto h-full max-w-4xl space-y-4 overflow-y-auto p-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-bold">Agent Factory</h1>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={toggleKill} className={killed ? primary : danger} aria-pressed={killed}>
            {killed ? "Resume all runs" : "Stop all runs"}
          </button>
          <button type="button" onClick={onBack} className={btn}>
            Back
          </button>
          <button type="button" onClick={onLogout} className={btn}>
            Log out
          </button>
        </div>
      </header>
      <ErrorBox error={error} />
      {killed && <p className="rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm">All production runs are paused (kill switch is on).</p>}
      {!llm && <p className="rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">No AI model is configured, so discovery, tests and runs are unavailable. Set the model keys in .env.</p>}

      {!org ? (
        <>
          <p className="text-sm text-muted">
            Build AI agents for a business: JARVIS interviews you, reads the documents you approve, finds what is worth
            automating, designs agents from tested templates, checks them, and runs them under your control.
          </p>
          {adding ? (
            <NewOrg
              onCreated={(o) => {
                setAdding(false);
                setOrgs((list) => [o, ...list.filter((x) => x.id !== o.id)]);
                setOid(o.id);
                setTab("documents");
              }}
            />
          ) : (
            <button type="button" className={primary} onClick={() => setAdding(true)}>
              Add a business
            </button>
          )}
          <section aria-label="Businesses">
            <h2 className={`${h2} mb-2`}>Businesses</h2>
            {orgs.length === 0 ? (
              <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">None yet.</p>
            ) : (
              <ul className="space-y-2">
                {orgs.map((o) => (
                  <li key={o.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setOid(o.id);
                        setTab("overview");
                        setAgentId(null);
                        setRunId(null);
                      }}
                      className="flex min-h-14 w-full items-center justify-between rounded-xl border border-line bg-panel-2 px-3 text-left"
                    >
                      <span className="text-sm font-semibold">{o.name}</span>
                      <span className="text-xs text-muted">{o.industry || "—"}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className={btn} onClick={() => { setOid(null); load(); }}>
              All businesses
            </button>
            <h2 className="text-base font-bold">{org.name}</h2>
          </div>
          <nav className="flex gap-1 overflow-x-auto border-b border-line" aria-label="Agent Factory sections">
            {TABS.map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => {
                  setTab(t);
                  if (t === "agents") setAgentId(null);
                  if (t === "runs") setRunId(null);
                }}
                aria-current={tab === t ? "page" : undefined}
                className={`min-h-11 shrink-0 px-3 text-sm capitalize ${tab === t ? "border-b-2 border-accent font-semibold text-accent" : "text-muted"}`}
              >
                {t}
              </button>
            ))}
          </nav>
          {tab === "overview" && <Overview key={oid} oid={org.id} onTab={setTab} onOpenRun={openRun} onDeleted={() => { setOid(null); load(); }} />}
          {tab === "documents" && <Documents oid={org.id} />}
          {tab === "discovery" && <Discovery oid={org.id} />}
          {tab === "opportunities" && <Opportunities oid={org.id} onOpenAgent={openAgent} />}
          {tab === "agents" && <Agents oid={org.id} openId={agentId} onOpen={setAgentId} onOpenRun={openRun} />}
          {tab === "runs" && <Runs oid={org.id} openId={runId} onOpen={setRunId} />}
        </>
      )}
    </main>
  );
}
