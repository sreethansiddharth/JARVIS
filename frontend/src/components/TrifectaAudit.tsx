import { useEffect, useState } from "react";
import { api } from "../lib/api";

type Row = { tool: string; private: boolean; untrusted: boolean; outbound: boolean; known: boolean };

/** v1.17: which of JARVIS's tools touch each leg of the "lethal trifecta" (private data, untrusted content, sending
 *  data out), and the rules that keep the three from combining. */
export default function TrifectaAudit() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    api
      .trifecta()
      .then((r) => setRows(r.tools))
      .catch(() => setRows([]));
  }, []);
  const mark = (on: boolean) => (on ? "●" : "");
  const all3 = (rows ?? []).filter((r) => r.private && r.untrusted && r.outbound);
  return (
    <section className="rounded-xl border border-line bg-panel p-4" aria-label="Safety audit">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Safety: the lethal trifecta</h2>
      <p className="mt-1 text-sm text-muted">
        Private data + untrusted content + a way to send data out is how assistants leak. JARVIS has all three, so it tracks them in code: after it reads
        an email, message, file or web page, anything that would send data out is marked <b>influenced</b> and can only be approved on screen with "I've
        read the exact content" (never by voice), and web searches can't carry that text or codes out.
      </p>
      {rows && (
        <p className="mt-2 text-sm">
          {rows.length} tools · {rows.filter((r) => r.outbound).length} can send data out ·{" "}
          {all3.length ? `${all3.length} touch all three (${all3.map((r) => r.tool).join(", ")}) and run their changes through approvals` : "none touch all three"}
        </p>
      )}
      <button type="button" className="mt-2 text-xs text-accent underline" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide the per-tool table" : "Show the per-tool table"}
      </button>
      {open && rows && (
        <table className="mt-2 w-full text-left text-xs">
          <thead className="text-muted">
            <tr>
              <th>Tool</th>
              <th>Private data</th>
              <th>Untrusted content</th>
              <th>Sends out</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.tool} className="border-t border-line">
                <td className="font-mono">
                  {r.tool}
                  {r.known ? "" : " (unlabelled: treated as all three)"}
                </td>
                <td className="text-accent">{mark(r.private)}</td>
                <td className="text-warn">{mark(r.untrusted)}</td>
                <td className="text-danger">{mark(r.outbound)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
