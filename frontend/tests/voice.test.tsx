import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import ChatPanel, { timeGreeting } from "../src/components/ChatPanel";
import VoiceButton, { type VoiceDeps } from "../src/components/VoiceButton";
import { setToken } from "../src/lib/api";
import {
  chooseVoiceInput,
  detectCaps,
  encodeWav,
  explainUnavailable,
  friendlyMicError,
  friendlyRecognitionError,
  jarvisVoice,
  listVoices,
  loadPrefs,
  onSpeaking,
  pickRecorderMime,
  savePrefs,
  cancelSpeech,
  createSilenceDetector,
  DEFAULT_PREFS,
  speak,
  speakableText,
  speakAndWait,
  speechChunks,
  type Caps,
  type ListenerHandlers,
} from "../src/lib/voice";

const caps = (over: Partial<Caps> = {}): Caps => ({
  speechRecognition: true,
  recording: true,
  speechSynthesis: true,
  secure: true,
  iosStandalone: false,
  ...over,
});

beforeEach(() => setToken("t"));
afterEach(() => vi.unstubAllGlobals());

// ---------------- pure helpers ----------------
describe("chooseVoiceInput", () => {
  it("auto prefers the browser recogniser, then the server", () => {
    expect(chooseVoiceInput("auto", caps(), true)).toBe("browser");
    expect(chooseVoiceInput("auto", caps({ speechRecognition: false }), true)).toBe("server");
    expect(chooseVoiceInput("auto", caps({ speechRecognition: false }), false)).toBeNull();
    expect(chooseVoiceInput("auto", caps({ speechRecognition: false, recording: false }), true)).toBeNull();
  });
  it("auto prefers server transcription in an iOS home-screen app (Web Speech is unreliable there)", () => {
    expect(chooseVoiceInput("auto", caps({ iosStandalone: true }), true)).toBe("server");
    expect(chooseVoiceInput("auto", caps({ iosStandalone: true }), false)).toBe("browser"); // better than nothing
  });
  it("honours an explicit choice and never silently switches", () => {
    expect(chooseVoiceInput("browser", caps({ speechRecognition: false }), true)).toBeNull();
    expect(chooseVoiceInput("server", caps(), false)).toBeNull();
    expect(chooseVoiceInput("server", caps(), true)).toBe("server");
  });
  it("needs a secure context for any microphone use", () => {
    for (const pref of ["auto", "browser", "server"] as const) expect(chooseVoiceInput(pref, caps({ secure: false }), true)).toBeNull();
  });
  it("explains why voice is unavailable", () => {
    expect(explainUnavailable("auto", caps({ secure: false }), true)).toMatch(/HTTPS/);
    expect(explainUnavailable("browser", caps({ speechRecognition: false }), true)).toMatch(/no speech recognition/);
    expect(explainUnavailable("server", caps(), false)).toMatch(/GROQ_\*/);
    expect(explainUnavailable("auto", caps({ speechRecognition: false }), false)).toMatch(/AI model/);
    expect(explainUnavailable("auto", caps({ speechRecognition: false, recording: false }), true)).toMatch(/not supported/);
  });
});

describe("detectCaps", () => {
  const win = (over: Record<string, unknown>) => ({ navigator: { userAgent: "x", platform: "x", maxTouchPoints: 0, ...((over.navigator as object) ?? {}) }, isSecureContext: true, matchMedia: () => ({ matches: false }), ...over }) as unknown as Window & typeof globalThis;
  it("detects an iPhone home-screen app", () => {
    const c = detectCaps(win({ navigator: { userAgent: "iPhone OS 17", standalone: true }, webkitSpeechRecognition: function () {} }));
    expect(c.iosStandalone).toBe(true);
    expect(c.speechRecognition).toBe(true);
  });
  it("does not flag iPhone Safari in a normal tab or other platforms", () => {
    expect(detectCaps(win({ navigator: { userAgent: "iPhone OS 17", standalone: false } })).iosStandalone).toBe(false);
    expect(detectCaps(win({ navigator: { userAgent: "Windows" } })).iosStandalone).toBe(false);
  });
  it("reads secure context, recording and synthesis support", () => {
    const c = detectCaps(
      win({ isSecureContext: false, MediaRecorder: function () {}, navigator: { mediaDevices: { getUserMedia: () => {} } }, speechSynthesis: {}, SpeechSynthesisUtterance: function () {} }),
    );
    expect(c).toMatchObject({ secure: false, recording: true, speechSynthesis: true, speechRecognition: false });
  });
});

describe("prefs", () => {
  it("default to read-aloud OFF, wake word OFF, auto input, auto-send on", () => {
    expect(loadPrefs()).toEqual(DEFAULT_PREFS);
    expect(DEFAULT_PREFS).toMatchObject({ voiceInput: "auto", speakReplies: false, autoSend: true, wake: false, briefing: true, alerts: true });
  });
  it("persist and survive corrupt or hostile storage", () => {
    const p = { ...DEFAULT_PREFS, voiceInput: "server" as const, speakReplies: true, autoSend: false, wake: true, voiceName: "Samantha", rate: 1.2,
      pitch: 0.9, briefing: false, alerts: false };
    savePrefs(p);
    expect(loadPrefs()).toEqual(p);
    savePrefs({ ...p, rate: 99, pitch: -3 });
    expect(loadPrefs()).toMatchObject({ rate: 1.4, pitch: 0.7 }); // clamped
    localStorage.setItem("jarvis_prefs", "{not json");
    expect(loadPrefs().speakReplies).toBe(false);
    localStorage.setItem("jarvis_prefs", JSON.stringify({ voiceInput: "evil", speakReplies: "yes", wake: 1, voiceName: 5, briefing: "no" }));
    expect(loadPrefs()).toEqual(DEFAULT_PREFS);
  });
});

describe("speakableText", () => {
  it("removes code, urls and markdown noise", () => {
    expect(speakableText("Use `ls` now.\n```py\nprint(1)\n```\nSee https://example.com/a?b=1 **bold** # Head")).toBe(
      "Use ls now. (code omitted) See link bold Head",
    );
    expect(speakableText("- one\n- two")).toBe("one two");
  });
  it("trims long replies at a sentence or word boundary", () => {
    const t = speakableText("Sentence one. ".repeat(100), 100);
    expect(t.length).toBeLessThanOrEqual(105);
    expect(t.endsWith("...")).toBe(true);
  });
});

describe("speech synthesis", () => {
  const synthWindow = () => {
    const spoken: string[] = [];
    const synth = { cancel: vi.fn(), speak: vi.fn((u: { text: string }) => spoken.push(u.text)) };
    class Utt {
      text: string;
      lang = "";
      volume = 1;
      constructor(t: string) {
        this.text = t;
      }
    }
    const w = { navigator: { language: "en-IN" }, speechSynthesis: synth, SpeechSynthesisUtterance: Utt, isSecureContext: true } as unknown as Window & typeof globalThis;
    return { w, synth, spoken };
  };
  it("speaks cleaned text after cancelling anything in progress", () => {
    const { w, synth, spoken } = synthWindow();
    expect(speak("Hello **there** https://x.io", w)).toBe(true);
    expect(synth.cancel).toHaveBeenCalled();
    expect(spoken).toEqual(["Hello there link"]);
  });
  it("does nothing when unsupported or when there is nothing to say", () => {
    expect(speak("hi", { navigator: {} } as unknown as Window & typeof globalThis)).toBe(false);
    const { w, synth } = synthWindow();
    expect(speak("```code```", w)).toBe(true); // "(code omitted)"
    expect(speak("   ", w)).toBe(false);
    expect(synth.speak).toHaveBeenCalledTimes(1);
  });
});

describe("misc", () => {
  it("encodeWav writes a valid 16-bit mono PCM header", async () => {
    const blob = encodeWav(new Float32Array([0, 1, -1, 0.5]), 16000);
    const v = new DataView(await blob.arrayBuffer());
    const tag = (o: number) => String.fromCharCode(v.getUint8(o), v.getUint8(o + 1), v.getUint8(o + 2), v.getUint8(o + 3));
    expect([tag(0), tag(8), tag(12), tag(36)]).toEqual(["RIFF", "WAVE", "fmt ", "data"]);
    expect(v.getUint32(24, true)).toBe(16000);
    expect(v.getUint16(22, true)).toBe(1);
    expect(v.getUint32(40, true)).toBe(8);
    expect(v.getInt16(46, true)).toBe(0x7fff);
    expect(v.getInt16(48, true)).toBe(-0x8000);
    expect(blob.type).toBe("audio/wav");
  });
  it("picks the first supported recorder format (Safari: mp4, Chrome: webm)", () => {
    expect(pickRecorderMime({ isTypeSupported: (t) => t === "audio/mp4" })).toBe("audio/mp4");
    expect(pickRecorderMime({ isTypeSupported: () => true })).toBe("audio/webm;codecs=opus");
    expect(pickRecorderMime({ isTypeSupported: () => false })).toBeUndefined();
  });
  it("maps errors to plain language", () => {
    expect(friendlyRecognitionError("aborted")).toBeNull();
    expect(friendlyRecognitionError("not-allowed")).toMatch(/blocked/);
    expect(friendlyRecognitionError("no-speech")).toMatch(/didn't hear/);
    expect(friendlyRecognitionError("weird")).toMatch(/weird/);
    expect(friendlyMicError({ name: "NotAllowedError" })).toMatch(/blocked/);
    expect(friendlyMicError({ name: "NotFoundError" })).toMatch(/No microphone/);
    expect(friendlyMicError(new Error("x"))).toMatch(/Could not start/);
  });
});

// ---------------- VoiceButton ----------------
function makeDeps(over: Partial<VoiceDeps> = {}) {
  let handlers!: ListenerHandlers;
  const listener = { start: vi.fn(), stop: vi.fn(), abort: vi.fn() };
  const deps: Partial<VoiceDeps> = {
    caps: () => caps(),
    voiceStatus: async () => ({ server_stt: true, max_seconds: 60, wake_word: { enabled: false, running: false, error: null } }),
    createListener: ((h: ListenerHandlers) => {
      handlers = h;
      return listener;
    }) as VoiceDeps["createListener"],
    ...over,
  };
  return { deps, listener, handlers: () => handlers };
}

describe("VoiceButton (browser recognition)", () => {
  it("tap to speak -> listening -> text delivered once", async () => {
    const onTranscript = vi.fn();
    const { deps, listener, handlers } = makeDeps();
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    expect(listener.start).toHaveBeenCalled();
    const stop = screen.getByRole("button", { name: "Stop listening" });
    expect(stop).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(stop);
    expect(listener.stop).toHaveBeenCalled();
    act(() => {
      handlers().onResult("make a folder called test");
      handlers().onEnd();
    });
    expect(onTranscript).toHaveBeenCalledExactlyOnceWith("make a folder called test");
    expect(screen.getByRole("button", { name: "Tap to speak" })).toBeInTheDocument();
  });

  it("shows friendly errors and delivers nothing when nothing was heard", async () => {
    const onTranscript = vi.fn();
    const { deps, handlers } = makeDeps();
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    act(() => {
      handlers().onError("I didn't hear anything. Tap the mic and try again.");
      handlers().onEnd();
    });
    expect(screen.getByRole("alert")).toHaveTextContent("didn't hear");
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it("explains instead of failing when voice is unavailable or the page is not secure", async () => {
    const { deps } = makeDeps({ caps: () => caps({ secure: false }) });
    render(<VoiceButton onTranscript={vi.fn()} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/HTTPS/);
  });

  it("stops any spoken reply before listening", async () => {
    const cancel = vi.fn();
    vi.stubGlobal("speechSynthesis", { cancel });
    const { deps } = makeDeps();
    render(<VoiceButton onTranscript={vi.fn()} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    expect(cancel).toHaveBeenCalled();
  });

  it("saying 'approve' only produces chat text: no approval request is ever made", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const onTranscript = vi.fn();
    const { deps, handlers } = makeDeps();
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    act(() => {
      handlers().onResult("approve");
      handlers().onEnd();
    });
    expect(onTranscript).toHaveBeenCalledWith("approve");
    const urls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/approvals"))).toBe(false);
  });
});

describe("VoiceButton (server transcription)", () => {
  const serverCaps = () => caps({ speechRecognition: false });
  const recorder = (blob = new Blob(["raw"], { type: "audio/webm" })) => ({ stop: vi.fn(async () => blob), cancel: vi.fn() });

  it("records, converts to WAV, transcribes and delivers the text", async () => {
    const onTranscript = vi.fn();
    const rec = recorder();
    const wav = new Blob(["wav"], { type: "audio/wav" });
    const transcribe = vi.fn(async () => ({ text: "hello from the server", empty: false }));
    const { deps } = makeDeps({ caps: serverCaps, startRecording: vi.fn(async () => rec), toWav: vi.fn(async () => wav), transcribe });
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    await userEvent.click(await screen.findByRole("button", { name: "Tap to speak" }));
    await userEvent.click(await screen.findByRole("button", { name: "Stop listening" }));
    await waitFor(() => expect(onTranscript).toHaveBeenCalledWith("hello from the server"));
    expect(transcribe).toHaveBeenCalledWith(wav);
    expect(screen.getByRole("button", { name: "Tap to speak" })).toBeInTheDocument();
  });

  it("falls back to the raw recording if WAV conversion fails", async () => {
    const raw = new Blob(["raw"], { type: "audio/mp4" });
    const transcribe = vi.fn(async () => ({ text: "ok", empty: false }));
    const { deps } = makeDeps({ caps: serverCaps, startRecording: vi.fn(async () => recorder(raw)), toWav: vi.fn(async () => { throw new Error("decode"); }), transcribe });
    render(<VoiceButton onTranscript={vi.fn()} deps={deps} />);
    await userEvent.click(await screen.findByRole("button", { name: "Tap to speak" }));
    await userEvent.click(await screen.findByRole("button", { name: "Stop listening" }));
    await waitFor(() => expect(transcribe).toHaveBeenCalledWith(raw));
  });

  it("shows a friendly message when the microphone is blocked", async () => {
    const { deps } = makeDeps({ caps: serverCaps, startRecording: vi.fn(async () => { throw Object.assign(new Error("x"), { name: "NotAllowedError" }); }) });
    render(<VoiceButton onTranscript={vi.fn()} deps={deps} />);
    await userEvent.click(await screen.findByRole("button", { name: "Tap to speak" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/blocked/);
    expect(screen.getByRole("button", { name: "Tap to speak" })).toBeInTheDocument();
  });

  it("shows the server's error, and a gentle message for an empty transcript", async () => {
    const onTranscript = vi.fn();
    const transcribe = vi.fn().mockRejectedValueOnce(new Error("Gemini rate limit reached.")).mockResolvedValueOnce({ text: "", empty: true });
    const { deps } = makeDeps({ caps: serverCaps, startRecording: vi.fn(async () => recorder()), toWav: vi.fn(async (b: Blob) => b), transcribe });
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    for (const expected of [/rate limit/, /didn't catch that/]) {
      await userEvent.click(await screen.findByRole("button", { name: "Tap to speak" }));
      await userEvent.click(await screen.findByRole("button", { name: "Stop listening" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(expected);
    }
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it("explains when server transcription is not configured", async () => {
    const { deps } = makeDeps({
      caps: serverCaps,
      voiceStatus: async () => ({ server_stt: false, max_seconds: 60, wake_word: { enabled: false, running: false, error: null } }),
    });
    render(<VoiceButton onTranscript={vi.fn()} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/AI model/);
  });
});

describe("wake word signal", () => {
  it("does nothing unless this device opted in", async () => {
    const { deps, listener } = makeDeps();
    const { rerender } = render(<VoiceButton onTranscript={vi.fn()} wakeSignal={0} deps={deps} />);
    rerender(<VoiceButton onTranscript={vi.fn()} wakeSignal={1} deps={deps} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(listener.start).not.toHaveBeenCalled();
  });

  it("only STARTS listening when opted in, and ignores a wake while already listening", async () => {
    savePrefs({ ...loadPrefs(), wake: true });
    const onTranscript = vi.fn();
    const fetchMock = vi.fn().mockImplementation(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const { deps, listener } = makeDeps();
    const { rerender } = render(<VoiceButton onTranscript={onTranscript} wakeSignal={0} deps={deps} />);
    rerender(<VoiceButton onTranscript={onTranscript} wakeSignal={1} deps={deps} />);
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(1));
    rerender(<VoiceButton onTranscript={onTranscript} wakeSignal={2} deps={deps} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(listener.start).toHaveBeenCalledTimes(1);
    expect(onTranscript).not.toHaveBeenCalled(); // the wake itself produces no text, no action
    expect(fetchMock.mock.calls.map((c) => String(c[0])).some((u) => u.includes("/approvals"))).toBe(false);
  });
});

// ---------------- ChatPanel integration ----------------
describe("ChatPanel voice flow", () => {
  const setup = async (autoSend: boolean, loading = false) => {
    savePrefs({ ...loadPrefs(), autoSend });
    const onSend = vi.fn();
    const { deps, handlers } = makeDeps();
    render(<ChatPanel messages={[]} loading={loading} error={null} onSend={onSend} voiceDeps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    return { onSend, say: (t: string) => act(() => { handlers().onResult(t); handlers().onEnd(); }) };
  };

  it("sends a recognised message to chat marked as voice input (auto-send on)", async () => {
    const { onSend, say } = await setup(true);
    say("what files do I have");
    expect(onSend).toHaveBeenCalledExactlyOnceWith("what files do I have", "voice");
  });

  it("puts the text in the box for checking when auto-send is off", async () => {
    const { onSend, say } = await setup(false);
    say("make folder alpha");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Message")).toHaveValue("make folder alpha");
  });

  it("keeps what was said in the box while the model is busy instead of dropping it", async () => {
    const { onSend, say } = await setup(true, true);
    say("one more thing");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Message")).toHaveValue("one more thing");
  });

  it("typed messages are still sent as text", async () => {
    const onSend = vi.fn();
    render(<ChatPanel messages={[]} loading={false} error={null} onSend={onSend} voiceDeps={makeDeps().deps} />);
    await userEvent.type(screen.getByLabelText("Message"), "hello{enter}");
    expect(onSend).toHaveBeenCalledExactlyOnceWith("hello");
  });
});

// ---------------- voice chat (v1.8): talk, hear the answer, talk again ----------------
describe("voice chat helpers", () => {
  it("splits long replies into sentence-sized pieces", () => {
    expect(speechChunks("Hi. How are you? Fine!", 220)).toEqual(["Hi. How are you? Fine!"]);
    const long = Array.from({ length: 30 }, (_, i) => `Sentence number ${i}.`).join(" ");
    const parts = speechChunks(long, 100);
    expect(parts.length).toBeGreaterThan(3);
    expect(parts.every((p) => p.length <= 100)).toBe(true);
    expect(parts.join(" ")).toBe(long);
    expect(speechChunks("x".repeat(250), 100).map((p) => p.length)).toEqual([100, 100, 50]);
  });

  it("detects the end of speech, and silence with no speech at all", () => {
    const d = createSilenceDetector(100, 1300, 8000);
    const feed = (rms: number, n: number) => {
      let r = null;
      for (let i = 0; i < n && !r; i++) r = d.push(rms);
      return r;
    };
    expect(feed(0.002, 4)).toBeNull(); // learning the room
    expect(feed(0.1, 5)).toBeNull(); // talking
    expect(d.heard).toBe(true);
    expect(feed(0.002, 12)).toBeNull(); // a short pause is not the end
    expect(feed(0.1, 3)).toBeNull();
    expect(feed(0.002, 13)).toBe("speech-ended");
    const quiet = createSilenceDetector(100, 1300, 8000);
    let r = null;
    for (let i = 0; i < 100 && !r; i++) r = quiet.push(0.002);
    expect(r).toBe("no-speech");
  });

  it("speakAndWait resolves after the last piece finishes, and stops when cancelled", async () => {
    const spoken: string[] = [];
    class Utt {
      text: string;
      lang = "";
      onend: (() => void) | null = null;
      onerror: ((e: { error?: string }) => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    }
    const synth = { cancel: vi.fn(), speak: vi.fn((u: Utt) => { spoken.push(u.text); setTimeout(() => u.onend?.(), 0); }) };
    const w = { navigator: { language: "en-IN" }, speechSynthesis: synth, SpeechSynthesisUtterance: Utt, isSecureContext: true } as unknown as Window & typeof globalThis;
    const long = Array.from({ length: 20 }, (_, i) => `This is sentence ${i}.`).join(" ");
    await expect(speakAndWait(long, w)).resolves.toBe(true);
    expect(spoken.length).toBeGreaterThan(1);
    expect(spoken.join(" ")).toBe(long);
    spoken.length = 0;
    const p = speakAndWait(long, w);
    cancelSpeech(w);
    await expect(p).resolves.toBe(false);
    expect(spoken.length).toBe(1); // nothing more after the cancel
  });
});

describe("ChatPanel voice chat", () => {
  const stubSpeech = () => {
    const spoken: string[] = [];
    class Utt {
      text: string;
      lang = "";
      volume = 1;
      onend: (() => void) | null = null;
      onerror: ((e: { error?: string }) => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    }
    vi.stubGlobal("SpeechSynthesisUtterance", Utt);
    vi.stubGlobal("speechSynthesis", { cancel: vi.fn(), speak: vi.fn((u: Utt) => { if (u.text) spoken.push(u.text); setTimeout(() => u.onend?.(), 0); }) });
    return spoken;
  };
  const setup = (reply: string | null = "It is sunny today.") => {
    const spoken = stubSpeech();
    const onSend = vi.fn(async () => reply);
    const { deps, listener, handlers } = makeDeps();
    render(<ChatPanel messages={[]} loading={false} error={null} onSend={onSend} voiceDeps={deps} />);
    const say = (t: string) => act(() => { handlers().onResult(t); handlers().onEnd(); });
    const silence = () => act(() => handlers().onEnd());
    return { spoken, onSend, listener, say, silence };
  };

  it("listens, sends as a conversation turn, speaks the reply, then listens again", async () => {
    const { spoken, onSend, listener, say } = setup();
    await userEvent.click(await screen.findByRole("button", { name: "Start voice chat" }));
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(1));
    expect(screen.getByText(/Voice chat: Listening/)).toBeInTheDocument();
    say("what is the weather like");
    expect(onSend).toHaveBeenCalledExactlyOnceWith("what is the weather like", "conversation");
    await waitFor(() => expect(spoken.slice(1)).toEqual(["It is sunny today."]));
    expect(spoken[0]).toMatch(/^(Good (morning|afternoon|evening)\.|Still up\?) /); // it greets you for the time of day
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(2)); // two-way: listening again
    say("stop");
    expect(onSend).toHaveBeenCalledTimes(1); // "stop" ends voice chat instead of being sent
    expect(screen.getByText("Voice chat ended.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start voice chat" })).toBeInTheDocument();
  });

  it("pauses after hearing nothing twice", async () => {
    const { listener, silence, onSend } = setup();
    await userEvent.click(await screen.findByRole("button", { name: "Start voice chat" }));
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(1));
    silence();
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(2));
    silence();
    expect(await screen.findByText(/Voice chat paused/)).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("stops when the message fails", async () => {
    const { listener, say } = setup(null);
    await userEvent.click(await screen.findByRole("button", { name: "Start voice chat" }));
    await waitFor(() => expect(listener.start).toHaveBeenCalledTimes(1));
    say("hello");
    expect(await screen.findByText(/Voice chat stopped/)).toBeInTheDocument();
    expect(listener.start).toHaveBeenCalledTimes(1);
  });
});

describe("persona voice", () => {
  it("uses the chosen voice, speed and pitch, and reports speaking", async () => {
    const said: { text: string; rate: number; pitch: number; voice?: { name: string } }[] = [];
    class Utt {
      text: string;
      rate = 1;
      pitch = 1;
      lang = "";
      voice?: { name: string };
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    }
    const voices = [{ name: "Samantha", lang: "en-US" }, { name: "Rishi", lang: "en-IN" }];
    const synth = { cancel: vi.fn(), getVoices: () => voices, speak: vi.fn((u: Utt) => { said.push(u); setTimeout(() => u.onend?.(), 0); }) };
    const w = { navigator: { language: "en-IN" }, speechSynthesis: synth, SpeechSynthesisUtterance: Utt, isSecureContext: true } as unknown as Window & typeof globalThis;
    savePrefs({ ...loadPrefs(), voiceName: "Rishi", rate: 1.2, pitch: 0.9 });
    expect(listVoices(w).map((v) => v.name)).toEqual(["Samantha", "Rishi"]);
    const states: boolean[] = [];
    const off = onSpeaking((s) => states.push(s));
    await speakAndWait("Hello Sreethan.", w);
    off();
    expect(said[0]).toMatchObject({ text: "Hello Sreethan.", rate: 1.2, pitch: 0.9, lang: "en-IN" });
    expect(said[0].voice?.name).toBe("Rishi");
    expect(states).toEqual([true, false]);
  });
});

describe("time-of-day greeting", () => {
  it("greets by the hour and name", () => {
    const at = (h: number) => new Date(2026, 9, 28, h, 0);
    expect(timeGreeting("Sreethan", at(8), 0)).toBe("Good morning, Sreethan. What can I do for you?");
    expect(timeGreeting("Sreethan", at(14), 0)).toBe("Good afternoon, Sreethan. What can I do for you?");
    expect(timeGreeting("Sreethan", at(19), 0.99)).toBe("Good evening, Sreethan. Ready when you are.");
    expect(timeGreeting("Sreethan", at(2), 0)).toBe("Still up, Sreethan? What can I do for you?");
    expect(timeGreeting("", at(9), 0)).toBe("Good morning. What can I do for you?");
  });
});

describe("default JARVIS voice", () => {
  it("prefers a British male voice, then any British voice, else the device default", () => {
    const v = (name: string, lang: string) => ({ name, lang });
    expect(jarvisVoice([v("Samantha", "en-US"), v("Daniel", "en-GB"), v("Karen", "en-AU")])?.name).toBe("Daniel");
    expect(jarvisVoice([v("Google US English", "en-US"), v("Google UK English Female", "en-GB"), v("Google UK English Male", "en-GB")])?.name).toBe(
      "Google UK English Male",
    );
    expect(jarvisVoice([v("Microsoft Hazel Desktop", "en-GB"), v("Microsoft David", "en-US")])?.name).toBe("Microsoft Hazel Desktop");
    expect(jarvisVoice([v("Microsoft David", "en-US")])).toBeUndefined();
  });
});

describe("clean mic (v1.17)", () => {
  it("marks text heard while JARVIS was speaking", async () => {
    const onTranscript = vi.fn();
    const { deps, handlers } = makeDeps();
    render(<VoiceButton onTranscript={onTranscript} deps={deps} />);
    await userEvent.click(screen.getByRole("button", { name: "Tap to speak" }));
    const spoken: string[] = [];
    class Utt {
      text: string;
      onend: (() => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    }
    vi.stubGlobal("SpeechSynthesisUtterance", Utt);
    vi.stubGlobal("speechSynthesis", { cancel: vi.fn(), speak: (u: Utt) => spoken.push(u.text) });
    act(() => {
      speak("Good evening, sir."); // JARVIS talks while the mic is open
      handlers().onResult("approve");
      handlers().onEnd();
    });
    expect(onTranscript).toHaveBeenCalledWith("approve", true);
  });
});
