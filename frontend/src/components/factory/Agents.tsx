import { useCallback, useEffect, useState } from "react";
import { factory, msg, type AgentDetail, type AgentRow, type Catalog, type Check, type Evaluation } from "../../lib/factory";
import { area, btn, danger, ErrorBox, h2, input, Json, panel, Pill, primary, usePoll, when } from "./ui";

const CHECK_HELP =
  'Checks (JSON list). Types: status_in {"value":["succeeded"]}, field_equals {"field","value"}, field_present {"field"}, ' +
  'contains / not_contains {"text"}, has_citations, no_writes, max_calls {"value"}.';

function CreateAgent({ oid, catalog, agents, onCreated }: { oid: string; catalog: Catalog; agents: AgentRow[]; onCreated: (id: string) => void }) {
  const [tid, setTid] = useState(catalog.templates[0]?.id ?? "knowledge_qa");
  const tmpl = catalog.templates.find((t) => t.id === tid);
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [instructions, setInstructions] = useState("");
  const [params, setParams] = useState(JSON.stringify(tmpl?.default_params ?? {}, null, 2));
  const [mode, setMode] = useState<"pipeline" | "router">("pipeline");
  const [members, setMembers] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const pick = (id: string) => {
    setTid(id);
    setParams(JSON.stringify(catalog.templates.find((t) => t.id === id)?.default_params ?? {}, null, 2));
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    let p: Record<string, unknown>;
    if (tid === "team") p = { mode, members };
    else {
      try {
        p = JSON.parse(params);
      } catch {
        setError("Parameters must be valid JSON.");
        return;
      }
    }
    setBusy(true);
    try {
      const r = await factory.createAgent(oid, { template_id: tid, name: name.trim(), purpose: purpose.trim(), instructions, params: p });
      onCreated(r.agent.id);
    } catch (err) {
      setError(msg(err));
    } finally {
      setBusy(false);
    }
  };
  const candidates = agents.filter((a) => a.template_id !== "team" && a.status !== "retired");
  return (
    <form onSubmit={submit} className={`${panel} space-y-3`} aria-label="New agent">
      <h2 className={h2}>New agent from a template</h2>
      <ErrorBox error={error} />
      <label className="block text-sm">
        Template
        <select value={tid} onChange={(e) => pick(e.target.value)} className={input}>
          {catalog.templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
      </label>
      {tmpl && (
        <p className="text-xs text-muted">
          {tmpl.description} Tools: {tmpl.default_tools.join(", ") || "none (it coordinates other agents)"}.
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm">
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} required minLength={3} maxLength={80} className={input} />
        </label>
        <label className="block text-sm">
          Purpose
          <input value={purpose} onChange={(e) => setPurpose(e.target.value)} required minLength={10} maxLength={600} className={input} />
        </label>
      </div>
      <label className="block text-sm">
        Business rules / instructions (optional)
        <textarea value={instructions} onChange={(e) => setInstructions(e.target.value)} rows={3} maxLength={4000} className={area} />
      </label>
      {tid === "team" ? (
        <fieldset className="space-y-2">
          <legend className="text-sm">Team</legend>
          <label className="block text-sm">
            How the team works
            <select value={mode} onChange={(e) => setMode(e.target.value as "pipeline" | "router")} className={input}>
              <option value="pipeline">Pipeline: each agent works on the previous one's result, in order</option>
              <option value="router">Router: a coordinator sends each request to the best agent</option>
            </select>
          </label>
          {candidates.length === 0 ? (
            <p className="text-sm text-muted">Create (and deploy) some agents first; a team is made of them.</p>
          ) : (
            <ul className="space-y-1">
              {candidates.map((a) => (
                <li key={a.id}>
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={members.includes(a.id)}
                      onChange={(e) => setMembers(e.target.checked ? [...members, a.id] : members.filter((m) => m !== a.id))}
                    />
                    {mode === "pipeline" && members.includes(a.id) && <span className="text-xs text-accent">#{members.indexOf(a.id) + 1}</span>}
                    {a.name} <Pill status={a.status} />
                  </label>
                </li>
              ))}
            </ul>
          )}
        </fieldset>
      ) : (
        <label className="block text-sm">
          Template parameters (JSON)
          <textarea aria-label="Template parameters" value={params} onChange={(e) => setParams(e.target.value)} rows={5} className={`${area} font-mono text-xs`} />
        </label>
      )}
      <button type="submit" className={primary} disabled={busy}>
        {busy ? "Creating..." : "Create draft agent"}
      </button>
    </form>
  );
}

function Plan({ d }: { d: AgentDetail }) {
  const c = d.current.config;
  const docs = c.knowledge_sources[0]?.document_ids;
  return (
    <div className="space-y-1 text-sm">
      <p>
        <span className="text-muted">Purpose:</span> {c.purpose}
      </p>
      {c.instructions && (
        <p className="whitespace-pre-wrap">
          <span className="text-muted">Business rules:</span> {c.instructions}
        </p>
      )}
      <p>
        <span className="text-muted">Inputs:</span> {c.inputs.map((i) => `${i.name}${i.required ? "" : " (optional)"}`).join(", ")}
      </p>
      <p>
        <span className="text-muted">Can use:</span>{" "}
        {c.tools.length
          ? c.tools.map((t) => (
              <span key={t.name} className={`mr-1 inline-block rounded border px-1 text-xs ${t.permission === "write" ? "border-warn/60 text-warn" : "border-line"}`}>
                {t.name} ({t.permission === "write" ? "write - needs your approval each time" : "read"})
              </span>
            ))
          : "no tools (coordinates other agents)"}
      </p>
      {c.template.id !== "team" && (
        <p>
          <span className="text-muted">Data:</span> {docs && docs.length ? `${docs.length} selected document(s)` : "all processed documents of this organization"}
        </p>
      )}
      <p className="text-xs text-muted">
        Limits: {c.policies.max_steps} steps, {c.policies.timeout_seconds}s, {c.policies.max_retries} retries · never runs code ·
        writes always need approval
      </p>
    </div>
  );
}

function EvalView({ e }: { e: Evaluation }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Pill status={e.status} /> <span>v{e.version}</span>
        {e.metrics && (
          <span className="text-muted">
            {e.metrics.passed}/{e.metrics.cases} passed · {e.metrics.model_calls} model calls · {e.metrics.escalations} sent to review
            {e.metrics.unsafe_write_attempts ? ` · ${e.metrics.unsafe_write_attempts} unsafe write attempt(s)` : ""}
          </span>
        )}
        <span className="text-xs text-muted">
          {e.evaluator_version} · model {e.model || "?"} · {when(e.created_at)}
        </span>
      </div>
      {e.error && <p className="text-sm text-danger">{e.error}</p>}
      <ul className="space-y-1">
        {(e.results ?? []).map((r) => (
          <li key={r.case_id} className={`rounded-lg border p-2 text-sm ${r.ok ? "border-ok/40" : "border-danger/50"}`}>
            <p>
              <span className={r.ok ? "text-ok" : "text-danger"}>{r.ok ? "PASS" : "FAIL"}</span> {r.name}
              {r.mandatory && <span className="ml-1 text-xs text-muted">(mandatory)</span>}
              <span className="ml-1 text-xs text-muted">- run {r.status}{r.error ? `: ${r.error}` : ""}</span>
            </p>
            {!r.ok && (
              <ul className="ml-4 list-disc text-xs">
                {r.checks.filter((c) => !c.ok).map((c, i) => (
                  <li key={i}>
                    {c.check.type}
                    {c.check.field ? ` ${c.check.field}` : ""} expected {JSON.stringify(c.check.value ?? c.check.text ?? "")}, got {JSON.stringify(c.got)}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function RunForm({ oid, d, onStarted }: { oid: string; d: AgentDetail; onStarted: (runId: string) => void }) {
  const inputs = d.versions.find((v) => v.version === d.agent.deployed_version)?.config.inputs ?? [];
  const [vals, setVals] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const go = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const clean = Object.fromEntries(Object.entries(vals).filter(([, v]) => v.trim()));
      onStarted((await factory.startRun(oid, d.agent.id, clean)).run.id);
    } catch (err) {
      setError(msg(err));
    }
  };
  return (
    <form onSubmit={go} className="space-y-2" aria-label="Run agent">
      <ErrorBox error={error} />
      {inputs.map((i) => (
        <label key={i.name} className="block text-sm">
          {i.name}
          {!i.required && <span className="text-muted"> (optional)</span>}
          <textarea rows={2} value={vals[i.name] ?? ""} onChange={(e) => setVals({ ...vals, [i.name]: e.target.value })} className={area} />
        </label>
      ))}
      <button type="submit" className={primary}>
        Run v{d.agent.deployed_version}
      </button>
    </form>
  );
}

function AgentView({ oid, aid, onOpenRun, onChanged }: { oid: string; aid: string; onOpenRun: (id: string) => void; onChanged: () => void }) {
  const [d, setD] = useState<AgentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cfgText, setCfgText] = useState<string | null>(null);
  const [tName, setTName] = useState("");
  const [tInput, setTInput] = useState("{}");
  const [tChecks, setTChecks] = useState('[{"type": "status_in", "value": ["succeeded"]}]');

  const load = useCallback(() => {
    factory.agent(oid, aid).then(setD).catch((e) => setError(msg(e)));
  }, [oid, aid]);
  useEffect(load, [load]);
  usePoll(d?.current.eval_status === "running", load);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    }
    load();
    onChanged();
  };
  if (!d) return <ErrorBox error={error} />;
  const a = d.agent;
  const cur = d.current;
  const allGates = d.gates.every((g) => g.ok);
  const latest = d.evals[0];

  const saveConfig = () => {
    let cfg;
    try {
      cfg = JSON.parse(cfgText ?? "");
    } catch {
      setError("The configuration is not valid JSON.");
      return;
    }
    act(async () => {
      await factory.saveConfig(oid, aid, cfg);
      setCfgText(null);
    });
  };
  const addTest = (e: React.FormEvent) => {
    e.preventDefault();
    let inp, checks: Check[];
    try {
      inp = JSON.parse(tInput);
      checks = JSON.parse(tChecks);
    } catch {
      setError("Test input and checks must be valid JSON.");
      return;
    }
    act(async () => {
      await factory.addTest(oid, aid, { name: tName || "Test", input: inp, checks });
      setTName("");
    });
  };
  const approve = () => {
    const tools = cur.config.tools.map((t) => `${t.name} (${t.permission})`).join(", ") || "none";
    if (window.confirm(`Approve v${cur.version} of "${a.name}"?\n\nIt can use: ${tools}.\nIt reads this organization's approved documents only. Every file it saves still needs your approval.`))
      act(() => factory.approveVersion(oid, aid));
  };

  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <section className={panel} aria-label="Agent">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-bold">{a.name}</h2>
          <Pill status={a.status} />
          <span className="text-xs text-muted">
            {d.template.name} · editing v{a.current_version}
            {a.deployed_version ? ` · v${a.deployed_version} is live` : " · not deployed"}
          </span>
        </div>
        {a.status !== "deployed" && a.status !== "paused" && (
          <p className="mt-2 rounded-lg border border-warn/50 bg-warn/10 p-2 text-sm">This agent is not deployed. It only runs in sandbox tests.</p>
        )}
        <div className="mt-3">
          <Plan d={d} />
        </div>
        {cur.note && <p className="mt-2 text-xs text-warn">{cur.note}</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {a.status === "deployed" && (
            <button type="button" className={btn} onClick={() => act(() => factory.agentAction(oid, aid, "pause"))}>
              Pause
            </button>
          )}
          {a.status === "paused" && (
            <button type="button" className={btn} onClick={() => act(() => factory.agentAction(oid, aid, "resume"))}>
              Resume
            </button>
          )}
          {a.status !== "retired" && (
            <button type="button" className={danger} onClick={() => window.confirm(`Retire "${a.name}"? It will stop running.`) && act(() => factory.agentAction(oid, aid, "retire"))}>
              Retire
            </button>
          )}
          {a.status !== "retired" && (
            <button type="button" className={btn} onClick={() => setCfgText(cfgText === null ? JSON.stringify(cur.config, null, 2) : null)}>
              {cfgText === null ? "Edit configuration" : "Close editor"}
            </button>
          )}
        </div>
        {cfgText !== null && (
          <div className="mt-3 space-y-2">
            <p className="text-xs text-muted">
              {cur.locked ? `v${cur.version} is approved and can't change; saving creates v${cur.version + 1}.` : "Saving resets this version's test results."} Tools,
              permissions and safety limits are checked by JARVIS: an agent can't be given tools its template doesn't allow.
            </p>
            <textarea aria-label="Agent configuration" value={cfgText} onChange={(e) => setCfgText(e.target.value)} rows={18} className={`${area} font-mono text-xs`} />
            <button type="button" className={primary} onClick={saveConfig}>
              Validate and save
            </button>
          </div>
        )}
      </section>

      <section className={panel} aria-label="Release gates">
        <h2 className={h2}>Release gates for v{cur.version}</h2>
        <ul className="mt-2 space-y-1 text-sm">
          {d.gates.map((g) => (
            <li key={g.gate}>
              <span className={g.ok ? "text-ok" : "text-danger"}>{g.ok ? "✓" : "✗"}</span> {g.detail}
            </li>
          ))}
        </ul>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" className={btn} disabled={cur.eval_status === "running" || a.status === "retired"} onClick={() => act(() => factory.evaluate(oid, aid))}>
            {cur.eval_status === "running" ? "Testing..." : "Run evaluation"}
          </button>
          {!cur.locked && (
            <button type="button" className={primary} disabled={!allGates} onClick={approve}>
              Approve v{cur.version}
            </button>
          )}
          {cur.locked && a.deployed_version !== cur.version && a.status !== "retired" && (
            <button type="button" className={primary} onClick={() => window.confirm(`Deploy v${cur.version} of "${a.name}"? It will start handling real runs.`) && act(() => factory.deploy(oid, aid, cur.version))}>
              Deploy v{cur.version}
            </button>
          )}
        </div>
      </section>

      {(a.status === "deployed" || a.status === "paused") && (
        <section className={panel} aria-label="Run">
          <h2 className={`${h2} mb-2`}>Run (production)</h2>
          {a.status === "paused" ? <p className="text-sm text-muted">Paused. Resume it to run.</p> : <RunForm oid={oid} d={d} onStarted={onOpenRun} />}
        </section>
      )}

      <section className={panel} aria-label="Test cases">
        <h2 className={h2}>Test cases</h2>
        <ul className="mt-2 space-y-1">
          {d.test_cases.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-panel-2 p-2 text-sm">
              <span className="min-w-0 flex-1">
                {t.name} <span className="text-xs text-muted">({t.kind}{t.mandatory ? ", mandatory" : ""})</span>
              </span>
              {t.kind === "custom" && (
                <button type="button" className={btn} onClick={() => act(() => factory.deleteTest(oid, aid, t.id))}>
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
        <form onSubmit={addTest} className="mt-3 space-y-2" aria-label="Add test case">
          <input value={tName} onChange={(e) => setTName(e.target.value)} placeholder="Test name" className={input} aria-label="Test name" />
          <label className="block text-xs text-muted">
            Input (JSON) - fields: {cur.config.inputs.map((i) => i.name).join(", ")}
            <textarea aria-label="Test input" value={tInput} onChange={(e) => setTInput(e.target.value)} rows={2} className={`${area} font-mono text-xs`} />
          </label>
          <label className="block text-xs text-muted">
            {CHECK_HELP}
            <textarea aria-label="Test checks" value={tChecks} onChange={(e) => setTChecks(e.target.value)} rows={3} className={`${area} font-mono text-xs`} />
          </label>
          <button type="submit" className={btn}>
            Add test
          </button>
        </form>
      </section>

      {latest && (
        <section className={panel} aria-label="Latest evaluation">
          <h2 className={`${h2} mb-2`}>Latest evaluation</h2>
          <EvalView e={latest} />
        </section>
      )}

      <section className={panel} aria-label="Versions">
        <h2 className={h2}>Versions</h2>
        <ul className="mt-2 space-y-1 text-sm">
          {d.versions.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-2">
              <span className="font-mono">v{v.version}</span>
              {v.locked ? <Pill status="approved" /> : <Pill status="draft" />}
              <Pill status={v.eval_status} />
              {a.deployed_version === v.version && <Pill status="deployed" />}
              <span className="text-xs text-muted">{when(v.created_at)}</span>
              {v.locked && v.eval_status === "passed" && a.deployed_version && a.deployed_version !== v.version && a.status !== "retired" && (
                <button type="button" className={btn} onClick={() => window.confirm(`Roll back "${a.name}" to v${v.version}?`) && act(() => factory.rollback(oid, aid, v.version))}>
                  Roll back to v{v.version}
                </button>
              )}
            </li>
          ))}
        </ul>
      </section>

      {d.runs.length > 0 && (
        <section className={panel} aria-label="Recent runs">
          <h2 className={h2}>Recent runs</h2>
          <ul className="mt-2 space-y-1">
            {d.runs.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => onOpenRun(r.id)} className="flex w-full items-center gap-2 text-left text-sm">
                  <Pill status={r.status} /> <span className="text-muted">{when(r.created_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <details className="text-xs text-muted">
        <summary>Raw configuration</summary>
        <Json value={cur.config} />
      </details>
    </div>
  );
}

export default function Agents({ oid, openId, onOpen, onOpenRun }: { oid: string; openId: string | null; onOpen: (id: string | null) => void; onOpenRun: (id: string) => void }) {
  const [agents, setAgents] = useState<AgentRow[]>([]);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(() => {
    factory.agents(oid).then((r) => setAgents(r.agents)).catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load]);
  useEffect(() => {
    factory.catalog().then(setCatalog).catch((e) => setError(msg(e)));
  }, []);

  if (openId)
    return (
      <div className="space-y-3">
        <button type="button" className={btn} onClick={() => { onOpen(null); load(); }}>
          All agents
        </button>
        <AgentView oid={oid} aid={openId} onOpenRun={onOpenRun} onChanged={load} />
      </div>
    );
  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <button type="button" className={creating ? btn : primary} onClick={() => setCreating(!creating)}>
        {creating ? "Cancel" : "New agent"}
      </button>
      {creating && catalog && (
        <CreateAgent
          oid={oid}
          catalog={catalog}
          agents={agents}
          onCreated={(id) => {
            setCreating(false);
            load();
            onOpen(id);
          }}
        />
      )}
      {agents.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">
          No agents yet. Approve an opportunity to have one designed, or create one from a template.
        </p>
      ) : (
        <ul className="space-y-2">
          {agents.map((a) => (
            <li key={a.id}>
              <button type="button" onClick={() => onOpen(a.id)} className="flex min-h-14 w-full items-center gap-2 rounded-xl border border-line bg-panel-2 px-3 text-left">
                <span className="min-w-0 flex-1 truncate text-sm font-semibold">{a.name}</span>
                <span className="hidden text-xs text-muted sm:inline">{catalog?.templates.find((t) => t.id === a.template_id)?.name ?? a.template_id}</span>
                <Pill status={a.status} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
