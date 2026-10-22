import { useCallback, useEffect, useState } from "react";
import { factory, msg, type Discovery as DiscoveryData, type ProfileData } from "../../lib/factory";
import { AiNote, area, btn, ErrorBox, h2, panel, Pill, primary, usePoll } from "./ui";

function QuestionRow({ oid, q, onSaved }: { oid: string; q: DiscoveryData["questions"][number]; onSaved: () => void }) {
  const [text, setText] = useState(q.answer ?? "");
  const [saved, setSaved] = useState(true);
  const save = async () => {
    if (saved) return;
    await factory.answer(oid, q.id, text);
    setSaved(true);
    onSaved();
  };
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3">
      <label className="block text-sm">
        <span className="mr-2 text-xs uppercase text-muted">{q.origin === "followup" ? "follow-up" : q.topic}</span>
        {q.question}
        <textarea
          value={text}
          rows={2}
          onChange={(e) => {
            setText(e.target.value);
            setSaved(false);
          }}
          onBlur={() => save().catch(() => setSaved(false))}
          className={area}
          placeholder="Leave empty if you don't know - it will stay an unknown."
        />
      </label>
      {!saved && <p className="text-xs text-warn">Not saved yet (saves when you leave the box).</p>}
    </li>
  );
}

function List({ title, items, tone = "" }: { title: string; items: string[]; tone?: string }) {
  if (!items.length) return null;
  return (
    <div>
      <h3 className={`text-xs font-semibold uppercase tracking-wider ${tone || "text-muted"}`}>{title}</h3>
      <ul className="ml-4 list-disc text-sm">
        {items.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
    </div>
  );
}

function ProfileView({ p, labels }: { p: ProfileData; labels: Record<string, string> }) {
  const ev = (e: string[]) => (e.length ? ` [${e.map((x) => labels[x] ?? x).join("; ")}]` : "");
  return (
    <div className="space-y-3">
      <p className="text-sm">{p.summary}</p>
      <List title="Facts (with evidence)" tone="text-ok" items={p.facts.map((f) => f.statement + ev(f.evidence))} />
      <List title="Assumptions" tone="text-warn" items={p.assumptions.map((a) => a.statement + (a.basis ? ` - ${a.basis}` : ""))} />
      <List title="Unknowns" tone="text-danger" items={p.unknowns.map((u) => u.question + (u.why_it_matters ? ` - ${u.why_it_matters}` : ""))} />
      {p.workflows.length > 0 && (
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">Workflows</h3>
          <ul className="space-y-2">
            {p.workflows.map((w, i) => (
              <li key={i} className="rounded-lg border border-line bg-bg p-2 text-sm">
                <p className="font-semibold">{w.name}</p>
                <p>{w.description}</p>
                {w.steps && w.steps.length > 0 && <p className="text-xs text-muted">Steps: {w.steps.join(" → ")}</p>}
                {w.actors && w.actors.length > 0 && <p className="text-xs text-muted">Who: {w.actors.join(", ")}</p>}
                {w.systems && w.systems.length > 0 && <p className="text-xs text-muted">Systems: {w.systems.join(", ")}</p>}
                {w.volume && <p className="text-xs text-muted">Volume: {w.volume}</p>}
                {w.pain_points && w.pain_points.length > 0 && <p className="text-xs text-warn">Pain points: {w.pain_points.join("; ")}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <List title="Systems" items={p.systems ?? []} />
      <List title="Constraints" items={p.constraints ?? []} />
      <List title="Risks" items={p.risks ?? []} />
    </div>
  );
}

export default function Discovery({ oid }: { oid: string }) {
  const [d, setD] = useState<DiscoveryData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(() => {
    factory.discovery(oid).then(setD).catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load]);
  const running = !!d && Object.values(d.jobs).some((j) => j && (j.status === "queued" || j.status === "running"));
  usePoll(running, load);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  if (!d) return <ErrorBox error={error} />;
  const answered = d.questions.filter((q) => q.answer).length;
  const prof = d.profile;

  const saveEdit = async () => {
    let parsed: ProfileData;
    try {
      parsed = JSON.parse(editing ?? "");
    } catch {
      setError("The profile is not valid JSON.");
      return;
    }
    await act(() => factory.editProfile(oid, parsed));
    setEditing(null);
  };

  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <section className={panel} aria-label="Interview">
        <h2 className={h2}>Discovery interview</h2>
        <p className="mt-1 text-sm text-muted">
          {answered} of {d.questions.length} answered. Answers are saved as you go. JARVIS can suggest follow-up questions from
          your answers.
        </p>
        <ul className="mt-3 space-y-2">
          {d.questions.map((q) => (
            <QuestionRow key={q.id} oid={oid} q={q} onSaved={load} />
          ))}
        </ul>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" className={btn} disabled={running || answered === 0} onClick={() => act(() => factory.followups(oid))}>
            {d.jobs.followups ? "Thinking..." : "Suggest follow-up questions"}
          </button>
          <button type="button" className={primary} disabled={running || answered < 3} onClick={() => act(() => factory.generateProfile(oid))}>
            {d.jobs.profile ? "Building profile..." : "Build company profile"}
          </button>
        </div>
      </section>

      <section className={panel} aria-label="Company profile">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className={h2}>Company profile</h2>
          {prof && (
            <>
              <span className="text-xs text-muted">v{prof.version}</span>
              <Pill status={prof.status} />
            </>
          )}
        </div>
        {!prof ? (
          <p className="mt-2 text-sm text-muted">No profile yet. Answer at least 3 questions, then build it.</p>
        ) : editing !== null ? (
          <div className="mt-2 space-y-2">
            <textarea aria-label="Profile JSON" value={editing} onChange={(e) => setEditing(e.target.value)} rows={18} className={`${area} font-mono text-xs`} />
            <div className="flex gap-2">
              <button type="button" className={primary} onClick={saveEdit}>
                Save as new version
              </button>
              <button type="button" className={btn} onClick={() => setEditing(null)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="mt-2 space-y-3">
            {prof.profile.generated?.ai_generated && (
              <AiNote>
                Facts must cite an answer or a document; {prof.profile.generated.facts_moved_to_assumptions ?? 0} unsupported
                statement(s) were moved to assumptions. Correct anything wrong before approving.
              </AiNote>
            )}
            <ProfileView p={prof.profile} labels={prof.profile.evidence_labels ?? {}} />
            <div className="flex flex-wrap gap-2">
              <button type="button" className={btn} onClick={() => setEditing(JSON.stringify(prof.profile, null, 2))}>
                Edit
              </button>
              {prof.status === "draft" && (
                <button type="button" className={primary} onClick={() => act(() => factory.approveProfile(oid, prof.version))}>
                  Approve profile
                </button>
              )}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
