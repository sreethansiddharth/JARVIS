import { useCallback, useEffect, useState } from "react";
import { factory, msg, type Doc, type SearchHit } from "../../lib/factory";
import { btn, danger, ErrorBox, h2, input, panel, Pill, usePoll, when } from "./ui";

const ACCEPT = ".pdf,.docx,.xlsx,.csv,.txt,.md,.json";

export default function Documents({ oid }: { oid: string }) {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [open, setOpen] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);

  const load = useCallback(() => {
    factory.documents(oid).then((r) => setDocs(r.documents)).catch((e) => setError(msg(e)));
  }, [oid]);
  useEffect(load, [load]);
  usePoll(docs.some((d) => d.status === "queued" || d.status === "processing"), load);

  const upload = async (files: FileList | null) => {
    if (!files) return;
    setBusy(true);
    setError(null);
    try {
      for (const f of Array.from(files)) await factory.upload(oid, f);
    } catch (e) {
      setError(msg(e));
    } finally {
      setBusy(false);
      load();
    }
  };
  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(msg(e));
    }
    load();
  };
  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    try {
      setHits((await factory.search(oid, q.trim())).results);
    } catch (err) {
      setError(msg(err));
    }
  };

  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <section className={panel} aria-label="Upload documents">
        <h2 className={h2}>Upload documents</h2>
        <p className="mt-1 text-sm text-muted">
          PDF (with text), Word, Excel, CSV, text, Markdown and JSON. Files stay on this JARVIS server, private to this
          organization. Scanned PDFs, images, audio and video are not supported yet.
        </p>
        <label className={`${btn} mt-3 inline-flex cursor-pointer items-center`}>
          {busy ? "Uploading..." : "Choose files"}
          <input type="file" multiple accept={ACCEPT} className="sr-only" disabled={busy} onChange={(e) => upload(e.target.files)} aria-label="Choose files to upload" />
        </label>
      </section>

      <section aria-label="Documents">
        <h2 className={`${h2} mb-2`}>Documents</h2>
        {docs.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">No documents yet.</p>
        ) : (
          <ul className="space-y-2">
            {docs.map((d) => (
              <li key={d.id} className="rounded-xl border border-line bg-panel-2 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" className="min-w-0 flex-1 truncate text-left text-sm font-semibold underline-offset-2 hover:underline" onClick={() => factory.document(oid, d.id).then((r) => setOpen(r.document)).catch((e) => setError(msg(e)))}>
                    {d.filename} <span className="text-xs font-normal text-muted">v{d.version}</span>
                  </button>
                  <Pill status={d.status} />
                </div>
                <p className="mt-1 text-xs text-muted">
                  {(d.size / 1024).toFixed(1)} KB · {d.status === "ready" ? `${d.chunk_count} passages, ${d.chars.toLocaleString()} characters · ` : ""}
                  uploaded {when(d.created_at)}
                </p>
                {d.error && <p className="mt-1 text-sm text-danger">{d.error}</p>}
                <div className="mt-2 flex gap-2">
                  <button type="button" className={btn} onClick={() => act(() => factory.reprocess(oid, d.id))}>
                    Reprocess
                  </button>
                  <button
                    type="button"
                    className={danger}
                    onClick={() => window.confirm(`Delete ${d.filename} and its extracted text?`) && act(() => factory.deleteDocument(oid, d.id))}
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {open && (
        <section className={panel} aria-label="Extracted text">
          <div className="flex items-center justify-between">
            <h2 className={h2}>Extracted from {open.filename}</h2>
            <button type="button" className={btn} onClick={() => setOpen(null)}>
              Close
            </button>
          </div>
          <ul className="mt-2 space-y-2">
            {(open.preview ?? []).map((c) => (
              <li key={c.chunk} className="rounded-lg border border-line bg-bg p-2">
                <p className="text-xs text-accent">
                  #{c.chunk} {c.location}
                </p>
                <p className="whitespace-pre-wrap text-sm">{c.text}</p>
              </li>
            ))}
          </ul>
        </section>
      )}

      <form onSubmit={search} className={panel} aria-label="Search documents">
        <h2 className={h2}>Search</h2>
        <div className="mt-2 flex gap-2">
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. refund policy" className={`${input} mt-0`} aria-label="Search query" />
          <button type="submit" className={btn}>
            Search
          </button>
        </div>
        {hits && (
          <ul className="mt-3 space-y-2">
            {hits.length === 0 && <li className="text-sm text-muted">No matching passages.</li>}
            {hits.map((h) => (
              <li key={h.source_id} className="rounded-lg border border-line bg-bg p-2">
                <p className="text-xs text-accent">{h.source}</p>
                <p className="whitespace-pre-wrap text-sm">{h.text}</p>
              </li>
            ))}
          </ul>
        )}
      </form>
    </div>
  );
}
