// A small Markdown renderer for chat replies. It builds React elements only (never HTML strings), so model output
// cannot inject markup or scripts. Supported: headings, paragraphs, line breaks, **bold**, *italic*, `code`,
// fenced code blocks, bullet and numbered lists, tables, horizontal rules and [links](https://...).
import type { ReactNode } from "react";

const SAFE_URL = /^(https?:\/\/|mailto:)/i;

export function safeUrl(url: string): string | null {
  const u = url.trim();
  return SAFE_URL.test(u) ? u : null;
}

// Draft links (wa.me / mailto:) get a button look: they open the app with the message filled in.
function isDraftLink(url: string): boolean {
  return /^https:\/\/wa\.me\//i.test(url) || /^mailto:/i.test(url);
}

// Underscore emphasis only at word boundaries (as in CommonMark), so names like is_repo or my_file_name stay intact.
const INLINE =
  /(`[^`\n]+`)|(\*\*[^*\n]+?\*\*|(?<![\w])__[^_\n]+?__(?![\w]))|(\*[^*\s][^*\n]*?\*|(?<![\w])_[^_\s][^_\n]*?_(?![\w]))|(\[[^\]\n]+\]\([^)\s]+\))/;

export function renderInline(text: string, keyBase = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  let k = 0;
  while (rest) {
    const m = INLINE.exec(rest);
    if (!m) {
      out.push(rest);
      break;
    }
    if (m.index > 0) out.push(rest.slice(0, m.index));
    const tok = m[0];
    const key = `${keyBase}-${k++}`;
    if (m[1]) {
      out.push(
        <code key={key} className="rounded bg-bg/70 px-1 py-0.5 font-mono text-[0.9em] text-accent">
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (m[2]) {
      out.push(<strong key={key}>{renderInline(tok.slice(2, -2), key)}</strong>);
    } else if (m[3]) {
      out.push(<em key={key}>{renderInline(tok.slice(1, -1), key)}</em>);
    } else {
      const lm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(tok)!;
      const href = safeUrl(lm[2]);
      if (!href) {
        out.push(lm[1]); // unsafe scheme (javascript:, data:, ...): show the text only
      } else if (isDraftLink(href)) {
        out.push(
          <a key={key} href={href} target="_blank" rel="noopener noreferrer"
             className="my-1 inline-block rounded-xl bg-accent px-4 py-2 font-bold text-bg no-underline hover:opacity-90">
            {lm[1]}
          </a>,
        );
      } else {
        out.push(
          <a key={key} href={href} target="_blank" rel="noopener noreferrer" className="text-accent underline break-all">
            {renderInline(lm[1], key)}
          </a>,
        );
      }
    }
    rest = rest.slice(m.index + tok.length);
  }
  return out;
}

function withBreaks(lines: string[], keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  lines.forEach((l, i) => {
    if (i) out.push(<br key={`${keyBase}-br${i}`} />);
    out.push(...renderInline(l, `${keyBase}-${i}`));
  });
  return out;
}

const cells = (row: string) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const isTableSep = (l: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING_CLASS = ["text-lg", "text-lg", "text-base", "text-base", "text-sm", "text-sm"];

export function renderMarkdown(src: string): ReactNode[] {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let b = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = `b${b++}`;
    if (!line.trim()) {
      i++;
      continue;
    }
    if (/^\s*```/.test(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
      i++; // closing fence (or end)
      blocks.push(
        <pre key={key} className="overflow-x-auto rounded-lg bg-bg/70 p-3 font-mono text-[13px] leading-snug">
          <code>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    const h = HEADING.exec(line);
    if (h) {
      blocks.push(
        <p key={key} role="heading" aria-level={h[1].length} className={`font-bold text-ink ${HEADING_CLASS[h[1].length - 1]}`}>
          {renderInline(h[2].replace(/\s+#+\s*$/, ""), key)}
        </p>,
      );
      i++;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      blocks.push(<hr key={key} className="border-line" />);
      i++;
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const head = cells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(cells(lines[i++]));
      blocks.push(
        <div key={key} className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>{head.map((c, j) => <th key={j} className="border border-line px-2 py-1 text-left">{renderInline(c, `${key}h${j}`)}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>{head.map((_, j) => <td key={j} className="border border-line px-2 py-1 align-top">{renderInline(r[j] ?? "", `${key}r${ri}c${j}`)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    const list = BULLET.test(line) ? BULLET : NUMBERED.test(line) ? NUMBERED : null;
    if (list) {
      const items: string[] = [];
      while (i < lines.length && list.test(lines[i])) items.push(list.exec(lines[i++])![1]);
      const Tag = list === BULLET ? "ul" : "ol";
      blocks.push(
        <Tag key={key} className={`space-y-1 pl-5 ${list === BULLET ? "list-disc" : "list-decimal"}`}>
          {items.map((it, j) => <li key={j}>{renderInline(it, `${key}-${j}`)}</li>)}
        </Tag>,
      );
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !HEADING.test(lines[i]) && !/^\s*```/.test(lines[i])
           && !BULLET.test(lines[i]) && !NUMBERED.test(lines[i])
           && !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))) {
      para.push(lines[i++]);
    }
    blocks.push(<p key={key}>{withBreaks(para, key)}</p>);
  }
  return blocks;
}

export default function Markdown({ text }: { text: string }) {
  return <div className="space-y-2">{renderMarkdown(text)}</div>;
}
