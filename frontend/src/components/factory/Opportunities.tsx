import { useCallback, useEffect, useState } from "react";
import { factory, msg, type Opportunity } from "../../lib/factory";
import { AiNote, btn, ErrorBox, h2, panel, Pill, primary, usePoll } from "./ui";

function Card({ oid, o, onChange, onError, onOpenAgent }: { oid: string; o: Opportunity; onChange: () => void; onError: (e: string) => void; onOpenAgent: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
    } catch (e) {
      onError(msg(e));
    }
    onChange();
  };
  const d = o.data;
  return (
    <li className={`rounded-xl border border-line bg-panel-2 p-3 ${o.status === "dismissed" ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-lg bg-accent/15 px-2 py-1 font-mono text-sm font-bold text-accent" aria-label={`Score ${o.score}`}>
          {Math.round(o.score)}
        </span>
        <span className="min-w-0 flex-1 text-sm font-semibold">{d.title}</span>
        <Pill status={o.status} />
      </div>
      <p className="mt-1 text-sm">{d.problem}</p>
      <p className="mt-1 text-xs text-muted">
        Suggested agent: <code>{d.suggested_template}</code>
      </p>
      <p className="text-xs text-muted">
        Evidence: {d.evidence.length ? d.evidence.map((e) => o.evidence_labels?.[e] ?? e).join(" · ") : "none verified"}
      </p>
      <button type="button" className="mt-1 text-xs text-accent underline" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? "Hide details" : "Why this score? Edit ratings"}
      </button>
      {open && (
        <div className="mt-2 space-y-2 text-sm">
          {d.benefits && <p>Benefits: {d.benefits}</p>}
          {(d.assumptions ?? []).length > 0 && <p className="text-warn">Assumptions: {d.assumptions!.join("; ")}</p>}
          {(d.unknowns ?? []).length > 0 && <p className="text-danger">Unknowns: {d.unknowns!.join("; ")}</p>}
          {(d.risks ?? []).length > 0 && <p>Risks: {d.risks!.join("; ")}</p>}
          {(d.dependencies ?? []).length > 0 && <p>Depends on: {d.dependencies!.join("; ")}</p>}
          {(d.success_metrics ?? []).length > 0 && <p>Measure success by: {d.success_metrics!.join("; ")}</p>}
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-muted">
                <th className="py-1">Criterion</th>
                <th>Rating 1-5</th>
                <th>Weight</th>
                <th className="hidden sm:table-cell">Reason</th>
              </tr>
            </thead>
            <tbody>
              {o.explanation.map((x) => (
                <tr key={x.criterion} className="border-t border-line">
                  <td className="py-1">
                    {x.label} <span className="text-muted">({x.direction})</span>
                  </td>
                  <td>
                    <select
                      aria-label={`${x.label} rating`}
                      value={x.rating}
                      disabled={o.status === "approved"}
                      onChange={(e) => act(() => factory.updateOpportunity(oid, o.id, { ratings: { [x.criterion]: Number(e.target.value) } }))}
                      className="rounded border border-line bg-bg px-1"
                    >
                      {[1, 2, 3, 4, 5].map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </select>
                  </td>
                  <td>{x.weight}</td>
                  <td className="hidden text-muted sm:table-cell">{d.rating_reasons?.[x.criterion] ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        {o.status === "proposed" && (
          <>
            <button type="button" className={primary} onClick={() => act(() => factory.approveOpportunity(oid, o.id))}>
              Approve and design agent
            </button>
            <button type="button" className={btn} onClick={() => act(() => factory.updateOpportunity(oid, o.id, { status: "dismissed" }))}>
              Dismiss
            </button>
          </>
        )}
        {o.status === "dismissed" && (
          <button type="button" className={btn} onClick={() => act(() => factory.updateOpportunity(oid, o.id, { status: "proposed" }))}>
            Restore
          </button>
        )}
        {o.status === "approved" &&
          (o.agent_id ? (
            <button type="button" className={btn} onClick={() => onOpenAgent(o.agent_id!)}>
              Open the draft agent
            </button>
          ) : (
            <span className="text-xs text-muted">Designing the agent...</span>
          ))}
      </div>
    </li>
  );
}

export default function Opportunities({ oid, onOpenAgent }: { oid: string; onOpenAgent: (id: string) => void }) {
  const [opps, setOpps] = useState<Opportunity[]>([]);
  const [weights, setWeights] = useState<Record<string, number>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showWeights, setShowWeights] = useState(false);

  const load = useCallback(() => {
    factory
      .opportunities(oid)
      .then((r) => {
        setOpps(r.opportunities);
        setWeights(r.weights);
        setBusy(!!r.job);
      })
      .catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load]);
  usePoll(busy || opps.some((o) => o.status === "approved" && !o.agent_id), load);

  const generate = async () => {
    setError(null);
    try {
      await factory.generateOpportunities(oid);
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  const setWeight = async (k: string, v: number) => {
    try {
      setWeights((await factory.setWeights(oid, { [k]: v })).weights);
    } catch (e) {
      setError(msg(e));
    }
    load();
  };

  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <section className={panel} aria-label="Find opportunities">
        <h2 className={h2}>Automation opportunities</h2>
        <p className="mt-1 text-sm text-muted">
          Drawn only from the approved company profile. Scores are decision support computed from your weights, not
          guaranteed savings.
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" className={primary} disabled={busy} onClick={generate}>
            {busy ? "Analysing..." : opps.length ? "Find again" : "Find opportunities"}
          </button>
          <button type="button" className={btn} onClick={() => setShowWeights(!showWeights)} aria-expanded={showWeights}>
            Scoring weights
          </button>
        </div>
        {showWeights && (
          <ul className="mt-3 grid gap-2 sm:grid-cols-3">
            {Object.entries(weights).map(([k, v]) => (
              <li key={k}>
                <label className="block text-xs text-muted">
                  {k.replace("_", " ")}
                  <select aria-label={`Weight of ${k}`} value={v} onChange={(e) => setWeight(k, Number(e.target.value))} className="ml-2 rounded border border-line bg-bg px-1 text-ink">
                    {[0, 1, 2, 3, 4, 5].map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                </label>
              </li>
            ))}
          </ul>
        )}
      </section>
      {opps.length > 0 && <AiNote>Ratings, reasons and evidence come from the model. Unverifiable sources were removed.</AiNote>}
      <ul className="space-y-2">
        {opps.map((o) => (
          <Card key={o.id} oid={oid} o={o} onChange={load} onError={setError} onOpenAgent={onOpenAgent} />
        ))}
      </ul>
    </div>
  );
}
