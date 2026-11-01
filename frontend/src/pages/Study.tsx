import { useCallback, useEffect, useRef, useState } from "react";
import { btn, ErrorBox, h2, panel, primary, when } from "../components/factory/ui";
import { api, type StudyAnswer, type StudyDocument, type StudySection } from "../lib/api";
import Markdown from "../lib/markdown";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
const SOURCE: Record<string, [string, string]> = {
  pdf: ["PDF table of contents", "border-ok/60 text-ok"],
  headings: ["Detected headings", "border-accent/60 text-accent"],
  generated: ["Generated ToC", "border-warn/60 text-warn"],
  pages: ["Page by page", "border-line text-muted"],
};

function DocCard({ d, onDelete }: { d: StudyDocument; onDelete: () => void }) {
  const [toc, setToc] = useState<StudySection[] | null>(null);
  const [badge, tone] = SOURCE[d.toc_source] ?? [d.toc_source, "border-line text-muted"];
  return (
    <li className="rounded-xl border border-line bg-panel-2 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 truncate font-semibold">{d.name}</span>
        <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${tone}`} title="Where its sections came from">
          {badge}
        </span>
      </div>
      <p className="mt-1 text-xs text-muted">
        {d.pages} pages · {d.leaves} sections · added {when(d.added_at)}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <button
          type="button"
          className="text-xs text-accent underline"
          onClick={() =>
            toc
              ? setToc(null)
              : api
                  .studyToc(d.id)
                  .then((r) => setToc(r.sections))
                  .catch(() => setToc([]))
          }
        >
          {toc ? "Hide contents" : "Show contents"}
        </button>
        <button type="button" className="ml-auto text-xs text-danger underline" onClick={onDelete}>
          Remove…
        </button>
      </div>
      {toc && (
        <ol className="mt-2 max-h-64 space-y-0.5 overflow-y-auto text-xs" aria-label={`Contents of ${d.name}`}>
          {toc.map((s) => (
            <li key={s.id} style={{ paddingLeft: `${(s.level - 1) * 0.9}rem` }} className={s.is_leaf ? "" : "font-semibold"}>
              {s.title} <span className="text-muted">p.{s.page_start === s.page_end ? s.page_start : `${s.page_start}-${s.page_end}`}</span>
            </li>
          ))}
        </ol>
      )}
    </li>
  );
}

export default function Study({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [docs, setDocs] = useState<StudyDocument[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<"explain" | "quick">("explain");
  const [ans, setAns] = useState<StudyAnswer | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api
      .studyDocuments()
      .then((r) => setDocs(r.documents))
      .catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    setNote(null);
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusy(false);
      load();
    }
  };

  return (
    <main className="mx-auto h-full max-w-3xl space-y-4 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Study documents</h1>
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
      {note && <p className="rounded-lg border border-accent/40 bg-accent/10 p-2 text-sm">{note}</p>}

      <section className={`${panel} space-y-3`} aria-label="Add a document">
        <h2 className={h2}>Add a textbook or slides</h2>
        <p className="text-sm text-muted">
          Upload a PDF. JARVIS reads its table of contents into sections; that step waits for your approval like any change. Then ask about it here, in
          chat, or by voice ("explain 4.2.3", "quiz me on electoral systems").
        </p>
        <input
          ref={fileRef}
          type="file"
          accept="application/pdf,.pdf"
          aria-label="PDF file"
          className="block w-full text-sm"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (!f) return;
            act(async () => {
              const r = await api.studyUpload(f);
              setNote(`Uploaded. Approve "${r.summary}" in Approvals to read it in.`);
              if (fileRef.current) fileRef.current.value = "";
            });
          }}
          disabled={busy}
        />
      </section>

      <section className={`${panel} space-y-2`} aria-label="Your documents">
        <h2 className={h2}>Your documents</h2>
        {docs.length === 0 ? (
          <p className="text-sm text-muted">None yet.</p>
        ) : (
          <ul className="space-y-2">
            {docs.map((d) => (
              <DocCard
                key={d.id}
                d={d}
                onDelete={() =>
                  window.confirm(`Remove "${d.name}" from your study documents? (The PDF file itself stays.)`) &&
                  act(async () => {
                    await api.studyDelete(d.id);
                    setNote("Removal is waiting for your approval in Approvals.");
                  })
                }
              />
            ))}
          </ul>
        )}
      </section>

      <form
        className={`${panel} space-y-3`}
        aria-label="Ask your documents"
        onSubmit={(e) => {
          e.preventDefault();
          if (question.trim().length < 2) return;
          act(async () => setAns(await api.studyAsk(question.trim(), mode)));
        }}
      >
        <h2 className={h2}>Ask your documents</h2>
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="e.g. Why do proportional systems lead to more parties?"
          aria-label="Question"
          maxLength={1000}
          className="min-h-11 w-full rounded-lg border border-line bg-bg px-3 text-base text-ink"
        />
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-1">
            <input type="radio" name="mode" checked={mode === "explain"} onChange={() => setMode("explain")} /> Explain
          </label>
          <label className="flex items-center gap-1">
            <input type="radio" name="mode" checked={mode === "quick"} onChange={() => setMode("quick")} /> Quick answer
          </label>
          <button type="submit" className={`${primary} ml-auto`} disabled={busy || docs.length === 0}>
            {busy ? "Looking…" : "Ask"}
          </button>
        </div>
        {ans && (
          <div className="space-y-2 rounded-lg border border-line bg-bg p-3 text-sm">
            <Markdown text={ans.answer} />
            {ans.sections.length > 0 && (
              <div className="border-t border-line pt-2 text-xs text-muted">
                <p className="mb-1 font-semibold">Cited section{ans.sections.length > 1 ? "s" : ""}</p>
                <ul>
                  {ans.sections.map((s) => (
                    <li key={s.section_id}>
                      {s.path} · <b>{s.pages}</b>
                      {docs.length > 1 ? ` · ${s.doc_name}` : ""}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </form>
    </main>
  );
}
