import { useState } from "react";
import type { ClaudeQuestion, ClaudeQuestionItem } from "../lib/claudeCode";

/** The answer Claude receives for one question: the chosen labels (comma-joined when several), or the typed text. */
export function answerFor(item: ClaudeQuestionItem, picked: string[], other: string): string {
  const typed = other.trim();
  if (typed) return item.multiSelect && picked.length ? [...picked, typed].join(", ") : typed;
  return picked.join(", ");
}

function QuestionCard({ q, onAnswer }: { q: ClaudeQuestion; onAnswer: (id: string, answers: Record<string, string>) => Promise<void> }) {
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [other, setOther] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const answers = Object.fromEntries(q.questions.map((it) => [it.question, answerFor(it, picked[it.question] ?? [], other[it.question] ?? "")]));
  const complete = Object.values(answers).every((a) => a.length > 0);

  const pick = (it: ClaudeQuestionItem, label: string) =>
    setPicked((p) => {
      const cur = p[it.question] ?? [];
      if (!it.multiSelect) return { ...p, [it.question]: [label] };
      return { ...p, [it.question]: cur.includes(label) ? cur.filter((x) => x !== label) : [...cur, label] };
    });

  return (
    <li className="rounded-xl border border-accent/50 bg-panel-2 p-4" data-testid={`claude-question-${q.id}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-full border border-accent/50 px-2 py-0.5 font-semibold text-accent">Question</span>
        {q.project && <span className="rounded-full border border-accent/40 px-2 py-0.5 text-accent">Claude Code: {q.project}</span>}
      </div>
      <div className="space-y-4">
        {q.questions.map((it) => (
          <fieldset key={it.question} className="space-y-2">
            <legend className="text-sm font-semibold leading-relaxed">
              {it.header && <span className="mr-2 text-xs uppercase tracking-wider text-muted">{it.header}</span>}
              {it.question}
            </legend>
            <div className="grid gap-2">
              {it.options.map((o) => {
                const on = (picked[it.question] ?? []).includes(o.label);
                return (
                  <button
                    key={o.label}
                    type="button"
                    aria-pressed={on}
                    onClick={() => pick(it, o.label)}
                    className={`min-h-11 rounded-lg border px-3 py-2 text-left text-sm ${on ? "border-accent bg-accent/15 text-ink" : "border-line bg-panel text-ink"}`}
                  >
                    <span className="font-semibold">{o.label}</span>
                    {o.description && <span className="block text-xs text-muted">{o.description}</span>}
                  </button>
                );
              })}
            </div>
            <input
              value={other[it.question] ?? ""}
              onChange={(e) => setOther((x) => ({ ...x, [it.question]: e.target.value }))}
              placeholder={it.multiSelect ? "Anything else (optional)" : "Or type your own answer"}
              aria-label={`Your own answer: ${it.question}`}
              maxLength={2000}
              className="min-h-11 w-full rounded-lg border border-line bg-bg px-3 text-base text-ink outline-none focus:border-accent"
            />
          </fieldset>
        ))}
      </div>
      <button
        type="button"
        disabled={!complete || busy}
        onClick={async () => {
          setBusy(true);
          try {
            await onAnswer(q.id, answers);
          } finally {
            setBusy(false);
          }
        }}
        className="mt-4 min-h-12 w-full rounded-lg bg-accent text-base font-bold text-bg disabled:cursor-not-allowed disabled:bg-line disabled:text-muted"
      >
        {busy ? "Sending..." : "Send answer to Claude"}
      </button>
    </li>
  );
}

export default function ClaudeQuestions({ questions, onAnswer }: { questions: ClaudeQuestion[]; onAnswer: (id: string, answers: Record<string, string>) => Promise<void> }) {
  if (questions.length === 0) return null;
  return (
    <ul className="mb-3 space-y-3" aria-label="Questions from Claude Code">
      {questions.map((q) => (
        <QuestionCard key={q.id} q={q} onAnswer={onAnswer} />
      ))}
    </ul>
  );
}
