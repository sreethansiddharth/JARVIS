import { useCallback, useEffect, useState } from "react";
import TokenSettings from "../components/TokenSettings";
import WhatsAppSettings from "../components/WhatsAppSettings";
import { api, type VoiceStatus } from "../lib/api";
import {
  chooseVoiceInput,
  detectCaps,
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
  const [voice, setVoice] = useState<VoiceStatus | null>(null);
  const caps = detectCaps();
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
        <button
          type="button"
          onClick={() => speak("This is how JARVIS replies will sound.")}
          disabled={!caps.speechSynthesis}
          className="mt-1 min-h-10 rounded-lg border border-line px-3 text-sm disabled:opacity-50"
        >
          Test voice
        </button>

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
            Start listening on the wake word ("Hey Jarvis")
            <span className="block text-xs text-muted">
              {voice?.wake_word.enabled
                ? voice.wake_word.running
                  ? "Server wake word is running (local only)."
                  : `Server wake word is enabled but not running${voice.wake_word.error ? `: ${voice.wake_word.error}` : "."}`
                : "Disabled on the server (JARVIS_WAKE_WORD=false). See the README to enable it."}{" "}
              It only starts a listening session.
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

      <TokenSettings />

      <button type="button" onClick={onLogout} className="min-h-12 w-full rounded-xl border border-danger/50 text-danger">
        Log out
      </button>
    </main>
  );
}
