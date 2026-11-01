// Voice helpers (v0.8). Voice only ever produces CHAT TEXT or spoken replies; nothing here can approve an action.

export type VoiceInputPref = "auto" | "browser" | "server";
export interface Prefs {
  voiceInput: VoiceInputPref;
  speakReplies: boolean; // read assistant replies aloud (default OFF)
  autoSend: boolean; // send a recognised voice message straight away
  wake: boolean; // start voice chat when the server hears the wake word (default OFF)
  voiceName: string; // a voice from this device ("" = the device default)
  rate: number; // 0.7 - 1.4
  pitch: number; // 0.7 - 1.4
  briefing: boolean; // greet with a spoken briefing when the dashboard opens
  alerts: boolean; // speak up when something new needs you (approval, Claude question, finished work)
  natural: boolean; // v1.18: the server's natural voice (Orpheus via Groq); falls back to the device voice
}
export const DEFAULT_PREFS: Prefs = {
  voiceInput: "auto",
  speakReplies: false,
  autoSend: true,
  wake: false,
  voiceName: "",
  rate: 1.05,
  pitch: 1,
  briefing: true,
  alerts: true,
  natural: false,
};
const clampNum = (v: unknown, d: number) => (typeof v === "number" && isFinite(v) ? Math.min(1.4, Math.max(0.7, v)) : d);
const PREFS_KEY = "jarvis_prefs";

export function loadPrefs(): Prefs {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<Prefs>;
    return {
      voiceInput: raw.voiceInput === "browser" || raw.voiceInput === "server" ? raw.voiceInput : "auto",
      speakReplies: raw.speakReplies === true,
      autoSend: raw.autoSend !== false,
      wake: raw.wake === true,
      voiceName: typeof raw.voiceName === "string" ? raw.voiceName.slice(0, 200) : "",
      rate: clampNum(raw.rate, DEFAULT_PREFS.rate),
      pitch: clampNum(raw.pitch, DEFAULT_PREFS.pitch),
      briefing: raw.briefing !== false,
      alerts: raw.alerts !== false,
      natural: raw.natural === true,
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

// ---------- end of speech (voice chat, recording mode) ----------
export const SILENCE_MS = 1300; // this much quiet after speaking ends the turn
export const NO_SPEECH_MS = 8000; // nothing said at all: give up on this turn

/** Feed loudness samples (RMS, every `stepMs`) and learn when the speaker has finished. Pure, so it is testable. */
export function createSilenceDetector(stepMs: number, silenceMs = SILENCE_MS, noSpeechMs = NO_SPEECH_MS) {
  let elapsed = 0;
  let floor = 0;
  let floorN = 0;
  let loudMs = 0;
  let quietMs = 0;
  let heard = false;
  return {
    /** Returns "speech-ended" or "no-speech" once, otherwise null. */
    push(rms: number): "speech-ended" | "no-speech" | null {
      elapsed += stepMs;
      if (elapsed <= 400) {
        floor = (floor * floorN + rms) / ++floorN; // the room's background level
        return null;
      }
      const loud = rms > Math.max(0.015, floor * 3);
      if (loud) {
        loudMs += stepMs;
        quietMs = 0;
        if (loudMs >= 250) heard = true;
      } else {
        quietMs += stepMs;
        if (!heard) loudMs = 0;
      }
      if (heard && quietMs >= silenceMs) return "speech-ended";
      if (!heard && elapsed >= noSpeechMs) return "no-speech";
      return null;
    },
    get heard() {
      return heard;
    },
  };
}

function watchSilence(stream: MediaStream, onDone: () => void, w: Window & typeof globalThis): () => void {
  const AC = (w as any).AudioContext || (w as any).webkitAudioContext;
  if (!AC) return () => {};
  const ctx = new AC();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  const det = createSilenceDetector(100);
  const timer = setInterval(() => {
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
    if (det.push(Math.sqrt(sum / buf.length))) {
      clearInterval(timer);
      onDone();
    }
  }, 100);
  return () => {
    clearInterval(timer);
    ctx.close?.();
  };
}

export async function startRecording(
  onAutoStop: () => void,
  w: Window & typeof globalThis = window,
  opts: { stopOnSilence?: boolean } = {},
): Promise<Recorder> {
  const stream = await w.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  const MR = (w as any).MediaRecorder;
  const mime = pickRecorderMime(MR);
  const rec = new MR(stream, mime ? { mimeType: mime } : undefined);
  const chunks: Blob[] = [];
  rec.ondataavailable = (e: BlobEvent) => e.data && e.data.size > 0 && chunks.push(e.data);
  let stopWatch = () => {};
  const release = () => {
    stopWatch();
    stream.getTracks().forEach((t) => t.stop());
  };
  const timer = setTimeout(onAutoStop, MAX_RECORD_SECONDS * 1000);
  if (opts.stopOnSilence) {
    try {
      stopWatch = watchSilence(stream, onAutoStop, w); // voice chat: no tap needed to finish a sentence
    } catch {
      /* no audio analysis here: the user taps to stop, as usual */
    }
  }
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

let speechGen = 0; // bumped by cancelSpeech, so a reply being read in pieces stops for good

// "Is JARVIS talking right now?" - drives the HUD's speaking glow.
type SpeakingListener = (speaking: boolean) => void;
const speakingListeners = new Set<SpeakingListener>();
let speakingNow = false;
function setSpeaking(v: boolean): void {
  if (v === speakingNow) return;
  speakingNow = v;
  speakingListeners.forEach((cb) => cb(v));
}
export function onSpeaking(cb: SpeakingListener): () => void {
  speakingListeners.add(cb);
  return () => speakingListeners.delete(cb);
}
export function isSpeaking(): boolean {
  return speakingNow;
}
// Voice chat is open (the mic may be live): spoken alerts wait so JARVIS doesn't talk over you or hear itself.
let voiceChatOpen = false;
export function setVoiceChatOpen(v: boolean): void {
  voiceChatOpen = v;
}
export function isVoiceChatOpen(): boolean {
  return voiceChatOpen;
}

/** The voices this device offers (they may load a moment after the page). */
export function listVoices(w: Window & typeof globalThis = window): { name: string; lang: string }[] {
  try {
    return (w.speechSynthesis?.getVoices?.() ?? []).map((v) => ({ name: v.name, lang: v.lang }));
  } catch {
    return [];
  }
}

/** The default JARVIS voice: a British male voice if the device has one (iPhone "Daniel", Chrome "Google UK English
 *  Male", Windows/Edge "Ryan"/"George"/"Thomas"), else any British voice, else none (the device default). */
export function jarvisVoice<V extends { name: string; lang: string }>(voices: V[]): V | undefined {
  const gb = voices.filter((v) => /^en[-_]GB/i.test(v.lang));
  return (
    gb.find((v) => /daniel|uk english male|ryan|george|thomas|arthur|oliver|male/i.test(v.name) && !/female/i.test(v.name)) ??
    gb.find((v) => !/female|hazel|libby|sonia|serena|kate|stephanie/i.test(v.name)) ??
    gb[0]
  );
}

/** Apply the chosen voice, speed and pitch to an utterance. */
function applyVoice(u: any, w: Window & typeof globalThis): void {
  const p = loadPrefs();
  u.lang = w.navigator.language || "en-US";
  u.rate = p.rate;
  u.pitch = p.pitch;
  try {
    const voices = w.speechSynthesis.getVoices?.() ?? [];
    // Your pick from Settings; otherwise a British voice, like Marvel's JARVIS, when this device has one.
    const v = p.voiceName ? voices.find((x) => x.name === p.voiceName) : jarvisVoice(voices);
    if (v) {
      u.voice = v;
      u.lang = v.lang;
    }
  } catch {
    /* keep the device's default voice */
  }
}

// v1.18 natural voice: the dashboard registers a fetcher (WAV from the server); null/failure = use the device voice.
type NaturalSpeaker = (text: string) => Promise<Blob | null>;
let naturalSpeaker: NaturalSpeaker | null = null;
let currentAudio: HTMLAudioElement | null = null;
export function setNaturalSpeaker(fn: NaturalSpeaker | null): void {
  naturalSpeaker = fn;
}

/** Plays the natural voice. Resolves true/false when finished/cancelled, or null if it couldn't play (fall back). */
async function speakNatural(text: string, maxChars: number): Promise<boolean | null> {
  if (!naturalSpeaker || typeof Audio === "undefined") return null;
  const gen = speechGen;
  const said = speakableText(text, maxChars);
  if (!said) return null;
  setSpeaking(true);
  const blob = await naturalSpeaker(said).catch(() => null);
  if (speechGen !== gen) return false; // cancelled while fetching
  if (!blob) {
    setSpeaking(false);
    return null;
  }
  const url = URL.createObjectURL(blob);
  return new Promise((resolve) => {
    const audio = new Audio(url);
    currentAudio = audio;
    const end = (ok: boolean | null) => {
      if (currentAudio === audio) currentAudio = null;
      URL.revokeObjectURL(url);
      if (ok !== null || speechGen !== gen) setSpeaking(false);
      resolve(speechGen !== gen ? false : ok);
    };
    audio.onended = () => end(true);
    audio.onpause = () => (audio.ended ? null : end(false));
    audio.onerror = () => end(null);
    audio.play().catch(() => end(null)); // e.g. autoplay blocked: the device voice takes over
  });
}

export function cancelSpeech(w: Window & typeof globalThis = window): void {
  speechGen++;
  setSpeaking(false);
  try {
    currentAudio?.pause();
  } catch {
    /* ignore */
  }
  currentAudio = null;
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

/** Split speech into sentence-sized pieces: some browsers silently stop a single long utterance after ~15 s. */
export function speechChunks(text: string, max = 220): string[] {
  const out: string[] = [];
  for (const sentence of text.match(/[^.!?]+[.!?]*\s*/g) ?? []) {
    let s = sentence.trim();
    while (s.length > max) {
      const cut = s.lastIndexOf(" ", max) > 0 ? s.lastIndexOf(" ", max) : max;
      out.push(s.slice(0, cut).trim());
      s = s.slice(cut).trim();
    }
    if (!s) continue;
    if (out.length && out[out.length - 1].length + s.length + 1 <= max) out[out.length - 1] += " " + s;
    else out.push(s);
  }
  return out;
}

/** Voice chat: read a reply aloud and resolve when it has FINISHED (or was cancelled), so listening can resume.
 *  A timer per piece guards against browsers that never fire `onend`. */
export async function speakAndWait(text: string, w: Window & typeof globalThis = window, maxChars = 1500): Promise<boolean> {
  if (loadPrefs().natural && naturalSpeaker) {
    const ok = await speakNatural(text, maxChars);
    if (ok !== null) return ok;
  }
  return speakWithDevice(text, w, maxChars);
}

function speakWithDevice(text: string, w: Window & typeof globalThis, maxChars: number): Promise<boolean> {
  return new Promise((resolve) => {
    let pieces: string[];
    try {
      if (!detectCaps(w).speechSynthesis) return resolve(false);
      pieces = speechChunks(speakableText(text, maxChars));
      if (!pieces.length) return resolve(false);
      w.speechSynthesis.cancel();
    } catch {
      return resolve(false);
    }
    let i = 0;
    let done = false;
    const gen = speechGen;
    const finish = (ok: boolean) => {
      if (!done) {
        done = true;
        setSpeaking(false);
        resolve(ok);
      }
    };
    setSpeaking(true);
    const next = () => {
      if (done) return;
      if (speechGen !== gen) return finish(false); // cancelled
      if (i >= pieces.length) return finish(true);
      const piece = pieces[i++];
      const u = new (w as any).SpeechSynthesisUtterance(piece);
      applyVoice(u, w);
      let advanced = false;
      const guard = setTimeout(() => go(), 4000 + piece.length * 90);
      const go = () => {
        if (advanced) return;
        advanced = true;
        clearTimeout(guard);
        next();
      };
      u.onend = go;
      u.onerror = (e: { error?: string }) => {
        clearTimeout(guard);
        advanced = true;
        // "interrupted"/"canceled": the user tapped to talk or ended voice chat
        finish(e?.error === "interrupted" || e?.error === "canceled" ? false : i >= pieces.length);
      };
      try {
        w.speechSynthesis.speak(u);
      } catch {
        clearTimeout(guard);
        finish(false);
      }
    };
    next();
  });
}

export function speak(text: string, w: Window & typeof globalThis = window): boolean {
  if (loadPrefs().natural && naturalSpeaker && speakableText(text)) {
    cancelSpeech(w);
    void speakAndWait(text, w, 600); // natural voice, or the device voice if it can't play
    return true;
  }
  try {
    if (!detectCaps(w).speechSynthesis) return false;
    const t = speakableText(text);
    if (!t) return false;
    w.speechSynthesis.cancel();
    const u = new (w as any).SpeechSynthesisUtterance(t);
    applyVoice(u, w);
    u.onend = u.onerror = () => setSpeaking(false);
    setSpeaking(true);
    w.speechSynthesis.speak(u);
    return true;
  } catch {
    return false;
  }
}
