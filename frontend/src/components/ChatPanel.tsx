import { useEffect, useRef, useState } from "react";
import type { AnswerReview, ChatMessage } from "../lib/api";
import Markdown from "../lib/markdown";
import { cancelSpeech, loadPrefs, setVoiceChatOpen, speakAndWait, unlockSpeech } from "../lib/voice";
import VoiceButton, { type VoiceDeps } from "./VoiceButton";

interface Props {
  messages: ChatMessage[];
  loading: boolean;
  error: string | null;
  /** Resolves with JARVIS's reply (null on error); voice chat reads it aloud and then listens again. */
  onSend: (text: string, input?: "text" | "voice" | "conversation", heardWhileSpeaking?: boolean) => Promise<string | null> | void;
  /** What JARVIS calls you in its spoken greeting. */
  userName?: string;
  wakeSignal?: number;
  voiceDeps?: Partial<VoiceDeps>;
  /** v1.18: thumbs up / down on a reply (a thumbs-down reason steers later replies). */
  onRate?: (reply: string, rating: 1 | -1, comment: string) => Promise<unknown>;
}

/** v1.20: "Checked by a second model" under a reply, with what it fixed. */
function Review({ review }: { review: AnswerReview }) {
  const short = (m?: string) => (m ?? "").split("/").pop() || "another model";
  if (review.status === "unchecked") {
    return <p className="mt-1.5 text-xs text-muted">Not double-checked ({review.reason ?? "the checker was busy"}).</p>;
  }
  const issues = review.issues ?? [];
  const label =
    review.status === "fixed"
      ? `✓ Checked by ${short(review.verifier)}: ${issues.length} fix${issues.length === 1 ? "" : "es"} applied`
      : `✓ Checked by ${short(review.verifier)}`;
  if (!issues.length) return <p className="mt-1.5 text-xs text-accent">{label}</p>;
  return (
    <details className="mt-1.5 text-xs">
      <summary className="cursor-pointer text-accent">{label}</summary>
      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted">
        {issues.map((i, k) => (
          <li key={k}>
            {i.problem}
            {i.fix ? ` → ${i.fix}` : ""}
          </li>
        ))}
      </ul>
      <p className="mt-1 text-muted">
        Drafted by {short(review.thinker)}, checked by {short(review.verifier)}, final answer by {short(review.finalizer || review.thinker)}.
      </p>
    </details>
  );
}

/** 👍 / 👎 under a reply; a thumbs down asks (optionally) what was wrong. */
function Rate({ reply, onRate }: { reply: string; onRate: NonNullable<Props["onRate"]> }) {
  const [rated, setRated] = useState<1 | -1 | null>(null);
  const [asking, setAsking] = useState(false);
  const [why, setWhy] = useState("");
  const [err, setErr] = useState(false);
  const send = async (rating: 1 | -1, comment = "") => {
    setErr(false);
    try {
      await onRate(reply, rating, comment);
      setRated(rating);
      setAsking(false);
    } catch {
      setErr(true);
    }
  };
  const btn = "rounded px-1.5 py-0.5 text-xs text-muted hover:bg-panel hover:text-white";
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1">
      <button type="button" aria-label="Good reply" aria-pressed={rated === 1} className={`${btn} ${rated === 1 ? "text-accent" : ""}`} onClick={() => send(1)}>
        👍
      </button>
      <button
        type="button"
        aria-label="Bad reply"
        aria-pressed={rated === -1}
        className={`${btn} ${rated === -1 ? "text-danger" : ""}`}
        onClick={() => (rated === -1 ? null : setAsking(true))}
      >
        👎
      </button>
      {asking && (
        <form
          className="flex flex-1 gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            send(-1, why.trim());
          }}
        >
          <input
            aria-label="What was wrong"
            value={why}
            maxLength={300}
            onChange={(e) => setWhy(e.target.value)}
            placeholder="What was wrong? (optional)"
            className="min-w-0 flex-1 rounded border border-line bg-panel px-2 py-0.5 text-xs"
          />
          <button type="submit" className={btn}>
            Send
          </button>
        </form>
      )}
      {err && <span className="text-xs text-danger">Couldn't save that.</span>}
    </div>
  );
}

/** Saying one of these ends voice chat instead of being sent. */
export const STOP_PHRASES = /^(stop|stop listening|goodbye|good bye|bye|bye jarvis|exit|end chat|end voice chat|that'?s all|that is all)[.!]*$/i;

type Phase = "listening" | "thinking" | "speaking";
const PHASE_TEXT: Record<Phase, string> = { listening: "Listening...", thinking: "Thinking...", speaking: "Speaking..." };
const FOLLOW_UPS = ["What can I do for you?", "I'm all ears.", "What do you need?", "Ready when you are."];

/** "Good evening, sir. What can I do for you?" - by the time of day, like a suit AI answering. */
export function timeGreeting(name = "", now = new Date(), pick = Math.random()): string {
  const h = now.getHours();
  const who = name ? `, ${name}` : "";
  const follow = FOLLOW_UPS[Math.floor(pick * FOLLOW_UPS.length) % FOLLOW_UPS.length];
  if (h >= 5 && h < 12) return `Good morning${who}. ${follow}`;
  if (h >= 12 && h < 17) return `Good afternoon${who}. ${follow}`;
  if (h >= 17 && h < 22) return `Good evening${who}. ${follow}`;
  return `Still up${who}? ${follow}`;
}

export default function ChatPanel({ messages, loading, error, onSend, wakeSignal, voiceDeps, userName = "", onRate }: Props) {
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  // Voice chat: listen -> send -> read the reply aloud -> listen again, until ended.
  const [talking, setTalking] = useState(false);
  const talkingRef = useRef(false);
  const [phase, setPhase] = useState<Phase | null>(null);
  const [listenSignal, setListenSignal] = useState(0);
  const [talkNote, setTalkNote] = useState<string | null>(null);
  const misses = useRef(0);

  const listen = () => {
    if (!talkingRef.current) return;
    setPhase("listening");
    setListenSignal((n) => n + 1);
  };
  const endTalk = (note: string | null = null) => {
    talkingRef.current = false;
    setVoiceChatOpen(false);
    setTalking(false);
    setPhase(null);
    cancelSpeech();
    setTalkNote(note);
  };
  const startTalk = async () => {
    if (talkingRef.current) return;
    unlockSpeech(); // iPhone only allows speech that starts from a tap
    misses.current = 0;
    talkingRef.current = true;
    setVoiceChatOpen(true);
    setTalking(true);
    setTalkNote(null);
    setPhase("speaking");
    await speakAndWait(timeGreeting(userName)); // like a suit AI answering
    listen();
  };

  // "Hey Jarvis" (wake word, if this device opted in) opens voice chat, hands-free.
  const lastWake = useRef(wakeSignal ?? 0);
  useEffect(() => {
    if ((wakeSignal ?? 0) !== lastWake.current) {
      lastWake.current = wakeSignal ?? 0;
      if (loadPrefs().wake && !talkingRef.current && !loading) void startTalk();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wakeSignal]);
  useEffect(() => () => {
    talkingRef.current = false;
    setVoiceChatOpen(false);
    cancelSpeech();
  }, []);

  const talkTurn = async (t: string, dirty = false) => {
    misses.current = 0;
    if (STOP_PHRASES.test(t.trim())) return endTalk("Voice chat ended.");
    setPhase("thinking");
    const reply = await (dirty ? onSend(t, "conversation", true) : onSend(t, "conversation"));
    if (!talkingRef.current) return;
    if (!reply) return endTalk("Voice chat stopped because the message failed. Tap Voice chat to try again.");
    setPhase("speaking");
    await speakAndWait(reply);
    listen();
  };
  const onEmpty = () => {
    if (!talkingRef.current) return;
    misses.current += 1;
    if (misses.current >= 2) endTalk("Voice chat paused: I didn't hear anything. Tap Voice chat to talk again.");
    else listen();
  };

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, loading]);

  // A recognised voice message is sent like typed text (or only placed in the box, if auto-send is off).
  // It is plain chat text: speaking "approve" does nothing, approvals need a tap.
  const handleVoice = (t: string, dirty = false) => {
    if (talkingRef.current) {
      void talkTurn(t, dirty);
      return;
    }
    if (loading) {
      setText(t); // the model is busy: keep what was said instead of dropping it
      return;
    }
    if (loadPrefs().autoSend) void (dirty ? onSend(t, "voice", true) : onSend(t, "voice"));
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
                {m.role === "assistant" && m.review && <Review review={m.review} />}
                {m.role === "assistant" && onRate && <Rate key={m.content} reply={m.content} onRate={onRate} />}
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
      {(talking || talkNote) && (
        <div
          role="status"
          className={`mb-2 flex items-center gap-2 rounded-lg border p-2 text-sm ${talking ? "border-accent/50 bg-accent/10" : "border-line bg-panel"}`}
        >
          {talking && <span className="h-2.5 w-2.5 shrink-0 animate-pulse rounded-full bg-accent" aria-hidden />}
          <span className="flex-1">{talking ? `Voice chat: ${phase ? PHASE_TEXT[phase] : ""}` : talkNote}</span>
          {talking && phase === "speaking" && (
            <button type="button" onClick={() => cancelSpeech()} className="min-h-10 rounded-lg border border-line px-3 font-semibold">
              Interrupt
            </button>
          )}
          {talking ? (
            <button type="button" onClick={() => endTalk()} className="min-h-10 rounded-lg bg-danger/80 px-3 font-semibold text-white">
              End
            </button>
          ) : (
            <button type="button" onClick={() => setTalkNote(null)} aria-label="Dismiss" className="min-h-10 px-2 text-muted">
              ×
            </button>
          )}
        </div>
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
        {!talking && (
          <button
            type="button"
            onClick={() => void startTalk()}
            disabled={loading}
            aria-label="Start voice chat"
            title="Voice chat: talk, JARVIS answers aloud, then listens again"
            className="min-h-12 rounded-xl border border-accent/50 bg-panel px-3 text-sm font-semibold text-accent disabled:opacity-50"
          >
            <span aria-hidden>🗣️</span>
            <span className="ml-1 hidden sm:inline">Voice chat</span>
          </button>
        )}
        <VoiceButton
          onTranscript={handleVoice}
          listenSignal={listenSignal}
          conversation={talking}
          onEmpty={talking ? onEmpty : undefined}
          onFail={() => talkingRef.current && endTalk()}
          deps={voiceDeps}
        />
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
