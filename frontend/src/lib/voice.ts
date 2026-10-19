// Voice helpers (v0.8). Voice only ever produces CHAT TEXT or spoken replies; nothing here can approve an action.

export type VoiceInputPref = "auto" | "browser" | "server";
export interface Prefs {
  voiceInput: VoiceInputPref;
  speakReplies: boolean; // read assistant replies aloud (default OFF)
  autoSend: boolean; // send a recognised voice message straight away
  wake: boolean; // start listening when the server hears the wake word (default OFF)
}
export const DEFAULT_PREFS: Prefs = { voiceInput: "auto", speakReplies: false, autoSend: true, wake: false };
const PREFS_KEY = "jarvis_prefs";

export function loadPrefs(): Prefs {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<Prefs>;
    return {
      voiceInput: raw.voiceInput === "browser" || raw.voiceInput === "server" ? raw.voiceInput : "auto",
      speakReplies: raw.speakReplies === true,
      autoSend: raw.autoSend !== false,
      wake: raw.wake === true,
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}
export function savePrefs(p: Prefs): void {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(p));
  } catch {
    /* storage unavailable: the choice just won't persist */
  }
}

// ---------- capabilities ----------
export interface Caps {
  speechRecognition: boolean;
  recording: boolean; // getUserMedia + MediaRecorder
  speechSynthesis: boolean;
  secure: boolean; // microphone access needs HTTPS (or localhost)
  iosStandalone: boolean; // iPhone/iPad home-screen app, where Web Speech recognition is unreliable
}

export function detectCaps(w: Window & typeof globalThis = window): Caps {
  const nav = w.navigator as Navigator & { standalone?: boolean };
  const ios = /iPad|iPhone|iPod/.test(nav.userAgent) || (nav.platform === "MacIntel" && (nav.maxTouchPoints ?? 0) > 1);
  const standalone = nav.standalone === true || (w.matchMedia?.("(display-mode: standalone)").matches ?? false);
  return {
    speechRecognition: !!((w as any).SpeechRecognition || (w as any).webkitSpeechRecognition),
    recording: typeof nav.mediaDevices?.getUserMedia === "function" && !!(w as any).MediaRecorder,
    speechSynthesis: "speechSynthesis" in w && typeof (w as any).SpeechSynthesisUtterance === "function",
    secure: w.isSecureContext !== false,
    iosStandalone: ios && standalone,
  };
}

export type VoiceMode = "browser" | "server";

/** Which input method to use, or null (with the reason from `explainUnavailable`). Pure, so it is easy to test. */
export function chooseVoiceInput(pref: VoiceInputPref, caps: Caps, serverAvailable: boolean): VoiceMode | null {
  if (!caps.secure) return null;
  const browser = caps.speechRecognition;
  const server = caps.recording && serverAvailable;
  if (pref === "browser") return browser ? "browser" : null;
  if (pref === "server") return server ? "server" : null;
  // auto: prefer the browser's recogniser, except in an iOS home-screen app where it is unreliable
  if (caps.iosStandalone) return server ? "server" : browser ? "browser" : null;
  return browser ? "browser" : server ? "server" : null;
}

export function explainUnavailable(pref: VoiceInputPref, caps: Caps, serverAvailable: boolean): string {
  if (!caps.secure) return "Voice input needs a secure (HTTPS) connection. See 'Use from iPhone' in the README.";
  if (pref === "browser") return "This browser has no speech recognition. Try Voice input: Auto or Server in Settings.";
  if (pref === "server") {
    if (!caps.recording) return "This browser cannot record audio.";
    return "Server transcription is not available. Set up an AI model in .env (GEMINI_* or GROQ_* settings).";
  }
  if (caps.recording && !serverAvailable) return "Voice input needs an AI model configured on the server (GEMINI_* or GROQ_* settings in .env).";
  return "Voice input is not supported in this browser.";
}

// ---------- browser speech recognition ----------
export function friendlyRecognitionError(code: string): string | null {
  switch (code) {
    case "aborted":
      return null; // we stopped it ourselves
    case "no-speech":
      return "I didn't hear anything. Tap the mic and try again.";
    case "not-allowed":
    case "service-not-allowed":
      return "Microphone or speech recognition is blocked. Allow it in your browser settings (on iPhone also check Settings > Siri & Search / Dictation).";
    case "audio-capture":
      return "No microphone was found.";
    case "network":
      return "Speech recognition needs a network connection.";
    case "language-not-supported":
      return "That language is not supported for speech recognition.";
    default:
      return `Speech recognition failed (${code}).`;
  }
}

export interface Listener {
  start(): void;
  stop(): void; // finish and deliver what was heard
  abort(): void;
}
export interface ListenerHandlers {
  onResult: (text: string) => void;
  onEnd: () => void;
  onError: (message: string) => void;
}

export function createBrowserListener(h: ListenerHandlers, w: Window & typeof globalThis = window): Listener {
  const Ctor = (w as any).SpeechRecognition || (w as any).webkitSpeechRecognition;
  const rec = new Ctor();
  rec.lang = w.navigator.language || "en-US";
  rec.interimResults = false;
  rec.continuous = false;
  rec.maxAlternatives = 1;
  let heard = "";
  rec.onresult = (e: any) => {
    for (let i = e.resultIndex ?? 0; i < e.results.length; i++) {
      if (e.results[i].isFinal) heard += (heard ? " " : "") + e.results[i][0].transcript.trim();
    }
  };
  rec.onerror = (e: any) => {
    const m = friendlyRecognitionError(String(e.error ?? "unknown"));
    if (m) h.onError(m);
  };
  rec.onend = () => {
    if (heard.trim()) h.onResult(heard.trim());
    h.onEnd();
  };
  return { start: () => rec.start(), stop: () => rec.stop(), abort: () => rec.abort() };
}

// ---------- recording for server-side transcription ----------
export const MAX_RECORD_SECONDS = 60;
const TARGET_RATE = 16000;

/** Encode mono float samples as a 16-bit PCM WAV file. */
export function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF");
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, "WAVE");
  str(12, "fmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, sampleRate, true);
  v.setUint32(28, sampleRate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, "data");
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

/** Decode whatever the browser recorded (webm/opus, mp4/aac, ...) and re-encode it as 16 kHz mono WAV. */
export async function blobToWav(blob: Blob, w: Window & typeof globalThis = window): Promise<Blob> {
  const AC = (w as any).AudioContext || (w as any).webkitAudioContext;
  const OAC = (w as any).OfflineAudioContext || (w as any).webkitOfflineAudioContext;
  if (!AC || !OAC) throw new Error("This browser cannot process audio.");
  const ctx = new AC();
  try {
    const data = await blob.arrayBuffer();
    const decoded: AudioBuffer = await new Promise((res, rej) => {
      const p = ctx.decodeAudioData(data, res, rej); // callback form for older Safari; newer ones also return a promise
      if (p && typeof p.then === "function") p.then(res, rej);
    });
    const seconds = Math.min(decoded.duration, MAX_RECORD_SECONDS);
    const off = new OAC(1, Math.max(1, Math.ceil(seconds * TARGET_RATE)), TARGET_RATE);
    const src = off.createBufferSource();
    src.buffer = decoded;
    src.connect(off.destination);
    src.start();
    const rendered: AudioBuffer = await off.startRendering();
    return encodeWav(rendered.getChannelData(0), TARGET_RATE);
  } finally {
    ctx.close?.();
  }
}

export function pickRecorderMime(M: { isTypeSupported(t: string): boolean } | undefined): string | undefined {
  return ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg;codecs=opus"].find((t) => M?.isTypeSupported?.(t));
}

export function friendlyMicError(e: unknown): string {
  const name = (e as { name?: string } | null)?.name;
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Microphone access was blocked. Allow the microphone for this site in your browser or Safari settings.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "No microphone was found.";
  if (name === "NotReadableError") return "The microphone is busy or unavailable.";
  return "Could not start the microphone.";
}

export interface Recorder {
  stop(): Promise<Blob>;
  cancel(): void;
}

export async function startRecording(onAutoStop: () => void, w: Window & typeof globalThis = window): Promise<Recorder> {
  const stream = await w.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  const MR = (w as any).MediaRecorder;
  const mime = pickRecorderMime(MR);
  const rec = new MR(stream, mime ? { mimeType: mime } : undefined);
  const chunks: Blob[] = [];
  rec.ondataavailable = (e: BlobEvent) => e.data && e.data.size > 0 && chunks.push(e.data);
  const release = () => stream.getTracks().forEach((t) => t.stop());
  const timer = setTimeout(onAutoStop, MAX_RECORD_SECONDS * 1000);
  rec.start();
  return {
    stop: () =>
      new Promise<Blob>((resolve) => {
        clearTimeout(timer);
        rec.onstop = () => {
          release();
          resolve(new Blob(chunks, { type: rec.mimeType || mime || "audio/webm" }));
        };
        if (rec.state === "inactive") rec.onstop?.(new Event("stop"));
        else rec.stop();
      }),
    cancel: () => {
      clearTimeout(timer);
      rec.onstop = null;
      try {
        if (rec.state !== "inactive") rec.stop();
      } finally {
        release();
      }
    },
  };
}

// ---------- reading replies aloud ----------
/** Make a reply pleasant to hear: no code blocks, URLs or markdown symbols, and not too long. */
export function speakableText(text: string, maxChars = 600): string {
  let t = text
    .replace(/```[\s\S]*?```/g, " (code omitted) ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\bhttps?:\/\/\S+/gi, " link ")
    .replace(/[*_#>~|]+/g, " ")
    .replace(/^\s*[-+]\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
  if (t.length > maxChars) {
    const cut = t.slice(0, maxChars);
    t = cut.slice(0, Math.max(cut.lastIndexOf(". "), cut.lastIndexOf(" "), 0) || maxChars).trim() + " ...";
  }
  return t;
}

export function cancelSpeech(w: Window & typeof globalThis = window): void {
  try {
    w.speechSynthesis?.cancel();
  } catch {
    /* ignore */
  }
}

/** iOS only allows speech after a user gesture: call this from a tap handler once. */
export function unlockSpeech(w: Window & typeof globalThis = window): void {
  try {
    if (!detectCaps(w).speechSynthesis) return;
    const u = new (w as any).SpeechSynthesisUtterance("");
    u.volume = 0;
    w.speechSynthesis.speak(u);
  } catch {
    /* ignore */
  }
}

export function speak(text: string, w: Window & typeof globalThis = window): boolean {
  try {
    if (!detectCaps(w).speechSynthesis) return false;
    const t = speakableText(text);
    if (!t) return false;
    w.speechSynthesis.cancel();
    const u = new (w as any).SpeechSynthesisUtterance(t);
    u.lang = w.navigator.language || "en-US";
    w.speechSynthesis.speak(u);
    return true;
  } catch {
    return false;
  }
}
