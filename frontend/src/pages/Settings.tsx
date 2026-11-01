import { useCallback, useEffect, useState } from "react";
import GmailSettings from "../components/GmailSettings";
import TokenSettings from "../components/TokenSettings";
import TrifectaAudit from "../components/TrifectaAudit";
import WhatsAppSettings from "../components/WhatsAppSettings";
import { api, type VoiceStatus } from "../lib/api";
import {
  chooseVoiceInput,
  detectCaps,
  listVoices,
  loadPrefs,
  savePrefs,
  speak,
  unlockSpeech,
  type Prefs,
  type VoiceInputPref,
} from "../lib/voice";

export default function Settings({ onBack, onLogout }: { onBack: () => void; onLogout: () => void }) {
  const [folders, setFolders] = useState<string[]>([]);
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<Prefs>(() => loadPrefs());
  const [natural, setNatural] = useState<{ state: string; terms_url: string | null } | null>(null);
  useEffect(() => {
    api.naturalVoice().then(setNatural).catch(() => setNatural(null));
  }, [prefs.natural]);
  const [voice, setVoice] = useState<VoiceStatus | null>(null);
  const [voices, setVoices] = useState(() => listVoices());
  const caps = detectCaps();
  // Voices often load a moment after the page.
  useEffect(() => {
    const synth = (window as Window & typeof globalThis).speechSynthesis;
    if (!synth?.addEventListener) return;
    const on = () => setVoices(listVoices());
    synth.addEventListener("voiceschanged", on);
    return () => synth.removeEventListener("voiceschanged", on);
  }, []);
  const lang = (navigator.language || "en").slice(0, 2);
  const shown = [...voices].sort((a, b) => Number(b.lang.startsWith(lang)) - Number(a.lang.startsWith(lang)) || a.name.localeCompare(b.name));
  const update = (patch: Partial<Prefs>) => {
    const next = { ...prefs, ...patch };
    setPrefs(next);
    savePrefs(next);
  };
  useEffect(() => {
    api.voiceStatus().then(setVoice).catch(() => setVoice(null));
  }, []);

  const load = useCallback(() => {
    api.sensitiveFolders().then((r) => setFolders(r.folders)).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!path.trim()) return;
    setError(null);
    try {
      await api.addSensitiveFolder(path.trim());
      setPath("");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed.");
    }
  };
  const remove = async (p: string) => {
    setError(null);
    try {
      await api.removeSensitiveFolder(p);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed.");
    }
  };

  return (
    <main className="mx-auto h-full max-w-2xl space-y-6 overflow-y-auto p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">Settings</h1>
        <button type="button" onClick={onBack} className="min-h-12 rounded-lg border border-line px-4 text-sm">
          Back
        </button>
      </header>

      <section className="rounded-xl border border-line bg-panel p-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Sensitive folders</h2>
        <p className="mt-1 text-sm text-muted">
          Everything inside a sensitive folder always needs a separate approval, whatever the speed setting.
        </p>
        <form onSubmit={add} className="mt-3 flex gap-2">
          <input
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="Folder inside the workspace, e.g. taxes"
            aria-label="Folder path"
            className="min-h-12 min-w-0 flex-1 rounded-lg border border-line bg-bg px-3 text-base outline-none focus:border-accent"
          />
          <button type="submit" className="min-h-12 rounded-lg bg-accent px-4 font-bold text-bg">
            Mark
          </button>
        </form>
        {error && (
          <p role="alert" className="mt-3 rounded-lg border border-danger/50 bg-danger/10 p-2 text-sm text-danger">
            {error}
          </p>
        )}
        <ul className="mt-3 space-y-2">
          {folders.length === 0 && <li className="text-sm text-muted">None marked.</li>}
          {folders.map((f) => (
            <li key={f} className="flex items-center justify-between gap-2 rounded-lg bg-bg px-3 py-2">
              <span className="break-all font-mono text-xs">{f}</span>
              <button type="button" onClick={() => remove(f)} className="min-h-10 shrink-0 rounded border border-line px-3 text-sm">
                Unmark
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="rounded-xl border border-line bg-panel p-4" aria-label="Voice settings">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Voice</h2>
        <p className="mt-1 text-sm text-muted">
          Voice only types for you and reads replies aloud. Saying "approve" never approves anything: approvals need a
          tap on the Approve button.
        </p>

        <label className="mt-4 flex min-h-12 items-center justify-between gap-3">
          <span>
            Read replies aloud
            <span className="block text-xs text-muted">Off by default. Uses this device's built-in voice.</span>
          </span>
          <input
            type="checkbox"
            className="h-6 w-6 accent-cyan-400"
            checked={prefs.speakReplies}
            onChange={(e) => {
              if (e.target.checked) unlockSpeech(); // iOS needs a tap before it will speak
              update({ speakReplies: e.target.checked });
            }}
            disabled={!caps.speechSynthesis}
            aria-label="Read replies aloud"
          />
        </label>
        {!caps.speechSynthesis && <p className="text-xs text-danger">This browser cannot read aloud.</p>}

        <label className="mt-4 flex min-h-12 items-center justify-between gap-3">
          <span>
            Natural voice
            <span className="block text-xs text-muted">
              A lifelike voice from the server (Orpheus on Groq). Falls back to this device's voice if it can't play.
            </span>
          </span>
          <input
            type="checkbox"
            className="h-6 w-6 accent-cyan-400"
            checked={prefs.natural}
            onChange={(e) => {
              unlockSpeech();
              update({ natural: e.target.checked });
            }}
            aria-label="Natural voice"
          />
        </label>
        {prefs.natural && natural?.state === "needs_terms" && (
          <p className="text-xs text-danger">
            Groq needs its terms for this voice accepted once:{" "}
            <a className="underline" href={natural.terms_url ?? "#"} target="_blank" rel="noreferrer">
              open the Groq console
            </a>
            . Until then JARVIS uses this device's voice.
          </p>
        )}
        {prefs.natural && natural?.state === "unavailable" && (
          <p className="text-xs text-muted">Needs GROQ_API_KEY on the server; using this device's voice.</p>
        )}

        <label className="mt-4 block">
          <span className="text-sm">JARVIS's voice</span>
          <select
            value={prefs.voiceName}
            onChange={(e) => update({ voiceName: e.target.value })}
            aria-label="JARVIS's voice"
            disabled={!caps.speechSynthesis}
            className="mt-1 block min-h-12 w-full rounded-lg border border-line bg-bg px-3 text-base"
          >
            <option value="">JARVIS default (British voice if available)</option>
            {shown.map((v) => (
              <option key={v.name} value={v.name}>
                {v.name} ({v.lang})
              </option>
            ))}
          </select>
        </label>
        <div className="mt-3 grid grid-cols-2 gap-4">
          <label className="block text-sm">
            Speed {prefs.rate.toFixed(2)}
            <input type="range" min={0.7} max={1.4} step={0.05} value={prefs.rate} onChange={(e) => update({ rate: Number(e.target.value) })}
              aria-label="Speaking speed" className="mt-1 w-full accent-cyan-400" />
          </label>
          <label className="block text-sm">
            Pitch {prefs.pitch.toFixed(2)}
            <input type="range" min={0.7} max={1.4} step={0.05} value={prefs.pitch} onChange={(e) => update({ pitch: Number(e.target.value) })}
              aria-label="Voice pitch" className="mt-1 w-full accent-cyan-400" />
          </label>
        </div>
        <button
          type="button"
          onClick={() => speak("Good to see you, sir. This is how I'll sound. Ready when you are.")}
          disabled={!caps.speechSynthesis}
          className="mt-2 min-h-10 rounded-lg border border-line px-3 text-sm disabled:opacity-50"
        >
          Test voice
        </button>

        <label className="mt-4 flex min-h-12 items-center justify-between gap-3">
          <span>
            Spoken briefing when I open JARVIS
            <span className="block text-xs text-muted">A short "here's where things stand": approvals, Claude's questions, deadlines from Gmail.</span>
          </span>
          <input type="checkbox" className="h-6 w-6 accent-cyan-400" checked={prefs.briefing} onChange={(e) => update({ briefing: e.target.checked })}
            aria-label="Spoken briefing" />
        </label>
        <label className="mt-2 flex min-h-12 items-center justify-between gap-3">
          <span>
            Speak up when something needs me
            <span className="block text-xs text-muted">New approvals, Claude's questions, finished projects and task lists. Never during voice chat.</span>
          </span>
          <input type="checkbox" className="h-6 w-6 accent-cyan-400" checked={prefs.alerts} onChange={(e) => update({ alerts: e.target.checked })}
            aria-label="Spoken alerts" />
        </label>

        <label className="mt-4 block">
          <span className="text-sm">Voice input method</span>
          <select
            value={prefs.voiceInput}
            onChange={(e) => update({ voiceInput: e.target.value as VoiceInputPref })}
            aria-label="Voice input method"
            className="mt-1 block min-h-12 w-full rounded-lg border border-line bg-bg px-3 text-base"
          >
            <option value="auto">Auto (recommended)</option>
            <option value="browser">Browser speech recognition</option>
            <option value="server">Record and transcribe on the server</option>
          </select>
        </label>
        <p className="mt-1 text-xs text-muted" data-testid="voice-diagnostics">
          This device: speech recognition {caps.speechRecognition ? "yes" : "no"}, recording {caps.recording ? "yes" : "no"},
          secure connection {caps.secure ? "yes" : "no"}, home-screen app {caps.iosStandalone ? "yes" : "no"}. Server
          transcription {voice?.server_stt ? "available" : "not available"}. Auto would use:{" "}
          <b>{chooseVoiceInput(prefs.voiceInput, caps, !!voice?.server_stt) ?? "nothing"}</b>.
        </p>

        <label className="mt-4 flex min-h-12 items-center justify-between gap-3">
          <span>
            Send voice messages automatically
            <span className="block text-xs text-muted">Off: the text is placed in the message box for you to check.</span>
          </span>
          <input
            type="checkbox"
            className="h-6 w-6 accent-cyan-400"
            checked={prefs.autoSend}
            onChange={(e) => update({ autoSend: e.target.checked })}
            aria-label="Send voice messages automatically"
          />
        </label>

        <label className="mt-2 flex min-h-12 items-center justify-between gap-3">
          <span>
            Start voice chat on the wake word ("Hey Jarvis")
            <span className="block text-xs text-muted">
              {voice?.wake_word.enabled
                ? voice.wake_word.running
                  ? "Server wake word is running (local only)."
                  : `Server wake word is enabled but not running${voice.wake_word.error ? `: ${voice.wake_word.error}` : "."}`
                : "Disabled on the server (JARVIS_WAKE_WORD=false). See the README to enable it."}{" "}
              It only opens voice chat; the dashboard must be open on this device.
            </span>
          </span>
          <input
            type="checkbox"
            className="h-6 w-6 accent-cyan-400"
            checked={prefs.wake}
            onChange={(e) => update({ wake: e.target.checked })}
            disabled={!voice?.wake_word.enabled}
            aria-label="Start listening on the wake word"
          />
        </label>
      </section>

      <WhatsAppSettings />
      <GmailSettings />

      <TrifectaAudit />
      <TokenSettings />

      <button type="button" onClick={onLogout} className="min-h-12 w-full rounded-xl border border-danger/50 text-danger">
        Log out
      </button>
    </main>
  );
}
