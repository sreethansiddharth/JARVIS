import { useCallback, useEffect, useRef, useState } from "react";
import { api, type VoiceStatus } from "../lib/api";
import {
  blobToWav,
  cancelSpeech,
  chooseVoiceInput,
  createBrowserListener,
  detectCaps,
  explainUnavailable,
  friendlyMicError,
  loadPrefs,
  startRecording,
  type Caps,
  type Listener,
  type Recorder,
} from "../lib/voice";

export type VoiceState = "idle" | "listening" | "transcribing";

/** Replaceable pieces, so the component can be tested without a microphone. */
export interface VoiceDeps {
  caps: () => Caps;
  voiceStatus: () => Promise<VoiceStatus>;
  createListener: typeof createBrowserListener;
  startRecording: typeof startRecording;
  toWav: (b: Blob) => Promise<Blob>;
  transcribe: (b: Blob) => Promise<{ text: string; empty: boolean }>;
}
const realDeps: VoiceDeps = {
  caps: () => detectCaps(),
  voiceStatus: () => api.voiceStatus(),
  createListener: createBrowserListener,
  startRecording,
  toWav: (b) => blobToWav(b),
  transcribe: (b) => api.transcribe(b),
};

interface Props {
  /** Called with the recognised text. The parent sends it as a chat message (or fills the input box). */
  onTranscript: (text: string) => void;
  /** Increment to start a listening session (wake word). Only starts listening; never does anything else. */
  wakeSignal?: number;
  deps?: Partial<VoiceDeps>;
}

export default function VoiceButton({ onTranscript, wakeSignal = 0, deps }: Props) {
  const d = { ...realDeps, ...deps };
  const [state, setState] = useState<VoiceState>("idle");
  const [message, setMessage] = useState<string | null>(null);
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const listener = useRef<Listener | null>(null);
  const recorder = useRef<Recorder | null>(null);
  const mounted = useRef(true);
  const stateRef = useRef<VoiceState>("idle");
  const setS = (s: VoiceState) => {
    stateRef.current = s;
    setState(s);
  };

  useEffect(() => {
    mounted.current = true;
    d.voiceStatus().then((s) => mounted.current && setStatus(s)).catch(() => mounted.current && setStatus(null));
    return () => {
      mounted.current = false;
      listener.current?.abort();
      recorder.current?.cancel();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const finish = useCallback(
    (text: string) => {
      const t = text.trim();
      if (!t) setMessage("I didn't catch that. Tap the mic and try again.");
      else onTranscript(t);
    },
    [onTranscript],
  );

  const stopServer = async () => {
    const rec = recorder.current;
    recorder.current = null;
    if (!rec) return;
    setS("transcribing");
    try {
      const raw = await rec.stop();
      let audio: Blob;
      try {
        audio = await d.toWav(raw); // WAV is the one format every browser can produce and Gemini accepts
      } catch {
        audio = raw; // fall back to what the browser recorded; the server validates the type
      }
      const r = await d.transcribe(audio);
      if (mounted.current) finish(r.text);
    } catch (e) {
      if (mounted.current) setMessage(e instanceof Error ? e.message : "Transcription failed.");
    } finally {
      if (mounted.current) setS("idle");
    }
  };

  const start = async () => {
    setMessage(null);
    const prefs = loadPrefs();
    const caps = d.caps();
    const chosen = chooseVoiceInput(prefs.voiceInput, caps, !!status?.server_stt);
    if (!chosen) {
      setMessage(explainUnavailable(prefs.voiceInput, caps, !!status?.server_stt));
      return;
    }
    cancelSpeech(); // never listen to our own voice
    if (chosen === "browser") {
      try {
        const l = d.createListener({
          onResult: (t) => mounted.current && finish(t),
          onEnd: () => {
            listener.current = null;
            if (mounted.current) setS("idle");
          },
          onError: (m) => mounted.current && setMessage(m),
        });
        listener.current = l;
        setS("listening");
        l.start();
      } catch {
        listener.current = null;
        setS("idle");
        setMessage("Could not start speech recognition.");
      }
    } else {
      try {
        recorder.current = await d.startRecording(() => void stopServer());
        if (mounted.current) setS("listening");
      } catch (e) {
        setMessage(friendlyMicError(e));
        setS("idle");
      }
    }
  };

  const toggle = () => {
    if (stateRef.current === "transcribing") return;
    if (stateRef.current === "listening") {
      if (listener.current) listener.current.stop();
      else void stopServer();
      return;
    }
    void start();
  };

  // Wake word: only STARTS a listening session, and only if this device opted in. It cannot do anything else.
  const lastWake = useRef(wakeSignal);
  useEffect(() => {
    if (wakeSignal !== lastWake.current) {
      lastWake.current = wakeSignal;
      if (loadPrefs().wake && stateRef.current === "idle") void start();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wakeSignal]);

  const listening = state === "listening";
  return (
    <div className="flex flex-col items-end">
      <button
        type="button"
        onClick={toggle}
        disabled={state === "transcribing"}
        aria-pressed={listening}
        aria-label={listening ? "Stop listening" : state === "transcribing" ? "Transcribing" : "Tap to speak"}
        className={`min-h-12 min-w-12 rounded-xl border px-3 text-xl ${
          listening
            ? "animate-pulse border-danger bg-danger/20 text-danger"
            : "border-line bg-panel text-accent active:bg-line disabled:opacity-60"
        }`}
      >
        <span aria-hidden>{listening ? "■" : state === "transcribing" ? "…" : "🎤"}</span>
      </button>
      <span role="status" aria-live="polite" className="sr-only">
        {listening ? "Listening" : state === "transcribing" ? "Transcribing" : ""}
      </span>
      {message && (
        <p role="alert" className="mt-1 max-w-64 text-right text-xs text-danger">
          {message}
        </p>
      )}
    </div>
  );
}
