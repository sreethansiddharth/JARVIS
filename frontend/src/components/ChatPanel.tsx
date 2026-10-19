import { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "../lib/api";
import Markdown from "../lib/markdown";
import { loadPrefs } from "../lib/voice";
import VoiceButton, { type VoiceDeps } from "./VoiceButton";

interface Props {
  messages: ChatMessage[];
  loading: boolean;
  error: string | null;
  onSend: (text: string, input?: "text" | "voice") => void;
  wakeSignal?: number;
  voiceDeps?: Partial<VoiceDeps>;
}

export default function ChatPanel({ messages, loading, error, onSend, wakeSignal, voiceDeps }: Props) {
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, loading]);

  // A recognised voice message is sent like typed text (or only placed in the box, if auto-send is off).
  // It is plain chat text: speaking "approve" does nothing, approvals need a tap.
  const handleVoice = (t: string) => {
    if (loading) {
      setText(t); // the model is busy: keep what was said instead of dropping it
      return;
    }
    if (loadPrefs().autoSend) onSend(t, "voice");
    else setText(t);
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const t = text.trim();
    if (!t || loading) return;
    onSend(t);
    setText("");
  };

  return (
    <section aria-label="Chat" className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pb-3" aria-live="polite">
        {messages.length === 0 && !loading && (
          <p className="mt-8 text-center text-sm text-muted">Ask JARVIS anything. Changes always wait for your approval.</p>
        )}
        {messages.map((m, i) =>
          m.role === "event" ? (
            <p key={i} className="whitespace-pre-wrap rounded-lg border border-line bg-panel px-3 py-2 text-xs text-muted">
              {m.content.replace("[System notice] ", "")}
            </p>
          ) : (
            <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[88%] break-words rounded-2xl px-4 py-2.5 text-[15px] leading-relaxed ${
                  m.role === "user" ? "whitespace-pre-wrap bg-accent-dim/70 text-white" : "border border-line bg-panel-2"
                }`}
              >
                {m.role === "assistant" ? <Markdown text={m.content} /> : m.content}
                {m.tool_calls && m.tool_calls.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {m.tool_calls.map((t, j) => (
                      <span
                        key={j}
                        className={`rounded-full border px-2 py-0.5 font-mono text-[11px] ${
                          t.ok ? "border-accent/40 text-accent" : "border-danger/40 text-danger"
                        }`}
                      >
                        {t.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ),
        )}
        {loading && (
          <div className="flex justify-start" role="status" aria-label="JARVIS is thinking">
            <div className="rounded-2xl border border-line bg-panel-2 px-4 py-3 text-accent">
              <span className="animate-pulse">Thinking...</span>
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>
      {error && (
        <p role="alert" className="mb-2 rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
          {error}
        </p>
      )}
      <form onSubmit={submit} className="flex gap-2 pt-1">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Message JARVIS"
          aria-label="Message"
          maxLength={8000}
          className="min-h-12 min-w-0 flex-1 rounded-xl border border-line bg-panel px-4 text-base text-ink outline-none placeholder:text-muted focus:border-accent"
        />
        <VoiceButton onTranscript={handleVoice} wakeSignal={wakeSignal} deps={voiceDeps} />
        <button
          type="submit"
          disabled={loading || !text.trim()}
          className="min-h-12 rounded-xl bg-accent px-5 text-base font-bold text-bg disabled:bg-line disabled:text-muted"
        >
          Send
        </button>
      </form>
    </section>
  );
}
