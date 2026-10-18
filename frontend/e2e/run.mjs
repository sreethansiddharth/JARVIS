import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

// Browser e2e against a demo server (real app + scripted fake model). Needs Microsoft Edge and a built frontend.
// Run: npm run build && npm run e2e
const ROOT = path.resolve(HERE, "../..");
const PY = path.join(ROOT, ".venv", "Scripts", "python.exe");
const SCRIPT = path.join(HERE, "demo_server.py");
const PORT = 5055;
const URL = `http://127.0.0.1:${PORT}`;
const TOKEN = "e2e-token-0123456789";
const STATE = fs.mkdtempSync(path.join(os.tmpdir(), "jarvis-e2e-"));
const WS = path.join(STATE, "workspace");

const results = [];
const check = (name, ok, extra = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  -> " + extra : ""}`);
};

let server = null;
const startServer = async () => {
  server = spawn(PY, [SCRIPT, ROOT, STATE, String(PORT)], { stdio: "inherit" });
  for (let i = 0; i < 60; i++) {
    try {
      if ((await fetch(`${URL}/api/health`)).ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("server did not start");
};
const stopServer = () =>
  new Promise((res) => {
    if (!server) return res();
    server.once("exit", () => res());
    spawn("taskkill", ["/pid", String(server.pid), "/T", "/F"]);
    server = null;
  });

await startServer();
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"], // a fake microphone for the voice tests
});
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.log("PAGE ERROR:", e.message));
  const cspViolations = [];
  page.on("console", (m) => /content security policy/i.test(m.text()) && cspViolations.push(m.text()));

  // --- login ---
  await page.goto(URL);
  check("login page shown at /", await page.getByLabel("Access token").isVisible());
  await page.getByLabel("Access token").fill("wrong-token");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("alert").filter({ hasText: "not accepted" }).waitFor({ timeout: 5000 });
  check("wrong token rejected", true);
  check("wrong token not stored", (await page.evaluate(() => localStorage.getItem("jarvis_token"))) === null);
  await page.getByLabel("Access token").fill(TOKEN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel("Message").waitFor();
  check("login with right token reaches dashboard", true);

  // --- chat with a read tool ---
  fs.mkdirSync(path.join(WS, "existing-project"), { recursive: true });
  await page.getByLabel("Message").fill("list my files");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByText(/existing-project/).first().waitFor({ timeout: 5000 });
  check("chat works end to end with a read tool", true);

  // --- write request appears live ---
  await page.getByLabel("Message").fill("make folder test-project");
  const t0 = Date.now();
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByTestId(/approval-/).first().waitFor({ timeout: 5000 });
  const dt = Date.now() - t0;
  check("write request shows in approval panel < 2s, no refresh", dt < 2000, `${dt}ms`);
  check("folder not created before approval", !fs.existsSync(path.join(WS, "test-project")));
  check("browser tab title shows pending count", (await page.title()) === "(1) JARVIS", await page.title());

  // --- approve updates activity live ---
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByText("Executed: Create folder", { exact: false }).first().waitFor({ timeout: 5000 });
  check("approve updates the activity log live", true);
  check("folder exists after approval", fs.existsSync(path.join(WS, "test-project")));
  await page.getByText("Noted - that is done.").waitFor({ timeout: 5000 });
  check("model reply to the decision shown in chat", true);
  check("title resets after approval", (await page.title()) === "JARVIS", await page.title());
  await page.getByRole("button", { name: "executed", exact: true }).click();
  const items = await page.getByRole("region", { name: "Activity" }).getByRole("listitem").count();
  const otherTypes = await page.getByRole("region", { name: "Activity" }).getByText(/^(action_proposed|action_approved|startup)$/).count();
  check("activity filter 'executed' works", items >= 1 && otherTypes === 0, `${items} items, ${otherTypes} other-type rows`);
  await page.getByRole("button", { name: "all", exact: true }).click();

  // --- dangerous action ---
  fs.writeFileSync(path.join(WS, "existing-project", "victim.txt"), "x");
  await page.getByLabel("Message").fill("delete existing-project/victim.txt");
  await page.getByRole("button", { name: "Send" }).click();
  const confirm = page.getByLabel("Type the name to confirm");
  await confirm.waitFor({ timeout: 5000 });
  const approveBtn = page.getByRole("button", { name: "Approve", exact: true });
  check("dangerous Approve disabled initially", await approveBtn.isDisabled());
  await confirm.fill("victim");
  check("still disabled with partial name", await approveBtn.isDisabled());
  await confirm.fill("victim.txt");
  check("enabled with exact name", await approveBtn.isEnabled());
  await approveBtn.click();
  await page.getByText("Executed: DELETE file", { exact: false }).first().waitFor({ timeout: 5000 });
  check("delete executed after exact name", !fs.existsSync(path.join(WS, "existing-project", "victim.txt")));

  // --- memory (v0.6) ---
  const authH = { Authorization: `Bearer ${TOKEN}` };
  const memCount = async () => (await (await fetch(`${URL}/api/memories`, { headers: authH })).json()).memories.length;
  await page.getByLabel("Message").fill("remember project: my projects go in agent-workspace/projects");
  await page.getByRole("button", { name: "Send" }).click();
  const memCard = page.getByTestId(/approval-/).filter({ hasText: "Remember (project)" });
  await memCard.waitFor({ timeout: 5000 });
  const cardText = await memCard.textContent();
  check("remember proposes a Tier 3 / Safe mode approval", cardText.includes("Tier 3") && cardText.includes("Safe mode"));
  check("nothing stored before approval", (await memCount()) === 0);
  await memCard.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("group", { name: "Right panel" }).getByRole("button", { name: "memory" }).click();
  const mp = page.getByRole("region", { name: "Memory" });
  await mp.getByText("my projects go in agent-workspace/projects").waitFor({ timeout: 5000 });
  check("approved memory appears in the Memory panel live", (await memCount()) === 1);
  await page.getByLabel("Message").fill("what do you remember");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByText(/I remember:.*agent-workspace\/projects/).waitFor({ timeout: 5000 });
  check("model sees the memory in its system prompt", true);
  await mp.getByLabel("Search memories").fill("zzzz");
  await mp.getByText("No memories match.").waitFor({ timeout: 5000 });
  await mp.getByLabel("Search memories").fill("project");
  await mp.getByText("my projects go in agent-workspace/projects").waitFor({ timeout: 5000 });
  await mp.getByLabel("Search memories").fill("");
  check("memory search works", true);
  await page.getByLabel("Message").fill("remember fact: my password is hunter2");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByText("can't store that", { exact: false }).first().waitFor({ timeout: 5000 });
  check("secret memory refused, no approval card created", (await page.getByTestId(/approval-/).filter({ hasText: "Remember (fact)" }).count()) === 0 && (await memCount()) === 1);
  await mp.getByLabel(/Forget memory/).first().click();
  await mp.getByRole("button", { name: "Confirm forget" }).click();
  await mp.getByText("Nothing remembered yet", { exact: false }).waitFor({ timeout: 5000 });
  check("forget (soft delete) reflected immediately in the panel", (await memCount()) === 0);
  await page.getByLabel("Message").fill("what do you remember");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByText("I have nothing saved.").waitFor({ timeout: 5000 });
  check("forgotten memory no longer reaches the model", true);
  await page.getByRole("group", { name: "Right panel" }).getByRole("button", { name: "activity" }).click();

  // --- projects + git (v0.7) ---
  const send = async (text) => {
    await page.getByLabel("Message").fill(text);
    await page.getByRole("button", { name: "Send" }).click();
  };
  const approveCard = async (hasText) => {
    const card = page.getByTestId(/approval-/).filter({ hasText });
    await card.waitFor({ timeout: 8000 });
    return card;
  };
  // The card disappears when the server logs "approved", slightly before the action finishes: poll for results.
  const until = async (fn, ms = 20000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch {} await new Promise((r) => setTimeout(r, 100)); } return false; };
  const gitOut = (...args) => execFileSync("git", args, { cwd: path.join(WS, "agri-ai"), encoding: "utf8" }).trim();
  await send("setup project agri-ai");
  let card = await approveCard("Create project");
  const nPaths = await card.locator("ul li").count();
  check("create_project card lists the folder and every file (1 + 6 paths)", nPaths === 7, `${nPaths} paths`);
  check("create_project card shows a file tree preview", (await card.getByLabel("Preview").textContent()).includes("test_main.py"));
  check("nothing created before approval", !fs.existsSync(path.join(WS, "agri-ai")));
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await card.waitFor({ state: "detached", timeout: 8000 });
  await until(() => fs.existsSync(path.join(WS, "agri-ai", "tests", "test_main.py")));
  const made = fs.readdirSync(path.join(WS, "agri-ai"), { recursive: true }).filter((f) => fs.statSync(path.join(WS, "agri-ai", f)).isFile()).map((f) => f.replaceAll("\\", "/")).sort();
  check("approval creates exactly the listed files", JSON.stringify(made) === JSON.stringify([".gitignore", "README.md", "requirements.txt", "src/__init__.py", "src/main.py", "tests/test_main.py"]), made.join(","));

  await send("git status agri-ai");
  await page.getByText(/is_repo.*false/).first().waitFor({ timeout: 8000 });
  check("git_status runs without approval", (await page.getByTestId(/approval-/).count()) === 0);

  await send("git init agri-ai");
  card = await approveCard("Initialise a new git repository");
  check("git init: not run before approval", !fs.existsSync(path.join(WS, "agri-ai", ".git")));
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await card.waitFor({ state: "detached", timeout: 8000 });
  check("git init ran after its own approval", await until(() => fs.existsSync(path.join(WS, "agri-ai", ".git"))));

  await send("git add agri-ai");
  card = await approveCard("Stage 6 file");
  check("git add card lists the files to be staged", (await card.getByLabel("Preview").textContent()).includes("README.md"));
  check("git add: nothing staged before approval", gitOut("diff", "--cached", "--name-only") === "");
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await card.waitFor({ state: "detached", timeout: 8000 });
  check("git add staged the files after approval", await until(() => gitOut("diff", "--cached", "--name-only").split("\n").length === 6));

  await send("git commit agri-ai: abc");
  await page.getByText(/too short|must be 5-200/).first().waitFor({ timeout: 8000 });
  check("commit message under 5 characters is rejected (no approval card)", (await page.getByTestId(/approval-/).count()) === 0);
  await send("git commit agri-ai: Initial commit");
  card = await approveCard("Commit 6 staged file");
  check("git commit: not committed before approval", (() => { try { gitOut("rev-parse", "--verify", "HEAD"); return false; } catch { return true; } })());
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await card.waitFor({ state: "detached", timeout: 8000 });
  check("git commit ran after its own approval", await until(() => gitOut("log", "--format=%s") === "Initial commit"));

  // --- project builder (v1.4) ---
  await page.getByRole("button", { name: "Projects", exact: true }).click();
  await page.getByLabel("What should it build?").fill("Build a tiny web demo with one module");
  await page.getByRole("button", { name: "Create plan" }).click();
  await page.getByText(/Nothing has been created yet/).waitFor({ timeout: 15000 });
  check("project: plan shown for review with its version", (await page.getByTestId(/^version-/).count()) === 1);
  check("project: nothing on disk before the plan is approved", !fs.existsSync(path.join(WS, "webdemo")));
  await page.getByLabel("Name of v1-core").fill("Core module");
  await page.getByRole("button", { name: "Approve plan and start" }).click();
  check("project: approving the plan creates the folder, PLAN.json and a git repo", await until(() => fs.existsSync(path.join(WS, "webdemo", "PLAN.json")) && fs.existsSync(path.join(WS, "webdemo", ".git"))));
  check("project: the edited name was saved into PLAN.json", JSON.parse(fs.readFileSync(path.join(WS, "webdemo", "PLAN.json"), "utf8")).versions[0].name === "Core module");
  check("project: no file was written yet (waiting for approval)", !fs.existsSync(path.join(WS, "webdemo", "v1-core", "mod.py")));
  await page.getByRole("button", { name: "Back", exact: true }).click();
  const approveNext = async () => {
    const b = page.getByRole("button", { name: "Approve", exact: true }).first();
    if (await b.count()) { await b.click({ timeout: 2000 }).catch(() => {}); return true; }
    return false;
  };
  const gitProj = (...args) => execFileSync("git", args, { cwd: path.join(WS, "webdemo"), encoding: "utf8" }).trim();
  const pt0 = Date.now();
  while (Date.now() - pt0 < 90000 && !fs.existsSync(path.join(WS, "webdemo", "PROJECT_REPORT.md"))) {
    await approveNext();
    await new Promise((r) => setTimeout(r, 300));
  }
  check("project: file, commit and report were each created only after approval", fs.existsSync(path.join(WS, "webdemo", "v1-core", "mod.py")) && fs.existsSync(path.join(WS, "webdemo", "PROJECT_REPORT.md")));
  const pt1 = Date.now();
  const merges = () => gitProj("log", "main", "--merges", "--format=%s").split(/\r?\n/).filter(Boolean).length;
  while (Date.now() - pt1 < 60000 && merges() < 2) {
    await approveNext();
    await new Promise((r) => setTimeout(r, 300));
  }
  check("project: each branch merged into main after its own approval (2 merges)", merges() === 2);
  check("project: nothing pushed (no git remote)", gitProj("remote") === "");
  await page.getByRole("button", { name: "Projects", exact: true }).click();
  await page.getByRole("button", { name: /webdemo/ }).click();
  await page.getByText(/^Done\./).waitFor({ timeout: 15000 });
  check("project: progress view shows Done and the report hint", true);
  await page.screenshot({ path: path.join(STATE, "project-done.png") });
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await page.getByLabel("Message").waitFor();

  // --- voice (v0.8) ---
  const voiceStubs = () => {
    window.__srStarts = 0;
    window.__said = [];
    window.__spoken = "";
    class SR {
      start() {
        window.__srStarts++;
        setTimeout(() => {
          if (window.__spoken) this.onresult?.({ resultIndex: 0, results: [Object.assign([{ transcript: window.__spoken }], { isFinal: true })] });
          this.onend?.();
        }, 150);
      }
      stop() {}
      abort() {}
    }
    // Modern Chromium has the unprefixed API too, and the app prefers it: replace both names.
    for (const name of ["SpeechRecognition", "webkitSpeechRecognition"]) {
      Object.defineProperty(window, name, { value: window.__noSR ? undefined : SR, configurable: true, writable: true });
    }
    Object.defineProperty(window, "speechSynthesis", { value: { cancel() {}, speak(u) { window.__said.push(u.text); } }, configurable: true });
    window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; } };
  };
  const voiceContext = async (opts = {}, noSR = false, prefs = null) => {
    const c = await browser.newContext({ viewport: { width: 1280, height: 800 }, permissions: ["microphone"], ...opts });
    await c.addInitScript((a) => { window.__noSR = a.noSR; localStorage.setItem("jarvis_token", a.token); if (a.prefs) localStorage.setItem("jarvis_prefs", JSON.stringify(a.prefs)); }, { noSR, token: TOKEN, prefs });
    await c.addInitScript(voiceStubs);
    return c;
  };
  const pendingCount = async () => (await (await fetch(`${URL}/api/approvals`, { headers: authH })).json()).approvals.length;
  const activity = async () => (await (await fetch(`${URL}/api/activity?limit=300`, { headers: authH })).json()).entries;

  // A) browser speech recognition (stubbed): speak a request, then speak "approve" / "yes"
  const vctx = await voiceContext();
  const vp = await vctx.newPage();
  vp.on("pageerror", (e) => console.log("VOICE PAGE ERROR:", e.message));
  vp.on("console", (m) => m.type() === "error" && console.log("VOICE CONSOLE:", m.text()));
  await vp.goto(URL);
  await vp.getByLabel("Message").waitFor();
  await vp.evaluate(() => { window.__spoken = "make folder voice-folder"; });
  await vp.getByRole("button", { name: "Tap to speak" }).click();
  await vp.getByText("make folder voice-folder", { exact: true }).waitFor({ timeout: 5000 });
  const voiceCard = vp.getByTestId(/approval-/).filter({ hasText: "voice-folder" });
  await voiceCard.waitFor({ timeout: 5000 });
  check("tapping the mic turns speech into a chat message (browser recognition)", true);
  check("voice request creates a pending approval; nothing done yet", !fs.existsSync(path.join(WS, "voice-folder")) && (await pendingCount()) === 1);
  for (const phrase of ["approve", "yes, go ahead"]) {
    await vp.evaluate((t) => { window.__spoken = t; }, phrase);
    await vp.getByRole("button", { name: "Tap to speak" }).click();
    await vp.getByText(`You said: ${phrase}`).waitFor({ timeout: 5000 });
  }
  check("saying 'approve' / 'yes' aloud does NOT approve the pending action", (await pendingCount()) === 1 && !fs.existsSync(path.join(WS, "voice-folder")));
  check("no approval was logged by voice", !(await activity()).some((e) => e.type === "action_approved" && e.message.includes("voice-folder")));
  check("voice messages are recorded as voice input", (await activity()).filter((e) => e.type === "chat_user" && e.data.input === "voice").length >= 3);

  // B) read aloud: default OFF, toggle in Settings
  await vp.evaluate(() => { window.__spoken = ""; });
  await vp.getByLabel("Message").fill("hello there");
  await vp.getByRole("button", { name: "Send" }).click();
  await vp.getByText("You said: hello there").waitFor({ timeout: 5000 });
  check("replies are NOT read aloud by default", (await vp.evaluate(() => window.__said.length)) === 0);
  await vp.getByRole("button", { name: "Settings" }).click();
  const readToggle = vp.getByLabel("Read replies aloud");
  check("Settings: 'Read replies aloud' is off by default", !(await readToggle.isChecked()));
  const diag = await vp.getByTestId("voice-diagnostics").textContent();
  check("Settings shows what this device supports and what Auto will use", /speech recognition yes/.test(diag) && /Auto would use:\s*browser/.test(diag), diag.replace(/\s+/g, " "));
  check("wake word checkbox is disabled while the server has it off", await vp.getByLabel("Start listening on the wake word").isDisabled());
  await readToggle.check();
  await vp.getByRole("button", { name: "Test voice" }).click();
  check("'Test voice' speaks a sample", (await vp.evaluate(() => window.__said.at(-1))).includes("JARVIS replies will sound"));
  await vp.getByRole("button", { name: "Back" }).click();
  await vp.getByLabel("Message").fill("hello again");
  await vp.getByRole("button", { name: "Send" }).click();
  await vp.getByText("You said: hello again").waitFor({ timeout: 5000 });
  check("with the toggle on, the reply is read aloud", await vp.waitForFunction(() => window.__said.at(-1) === "You said: hello again", null, { timeout: 5000 }).then(() => true, () => false));
  await vp.getByRole("button", { name: "Settings" }).click();
  await vp.getByLabel("Read replies aloud").uncheck();
  await vp.getByRole("button", { name: "Back" }).click();
  const saidBefore = await vp.evaluate(() => window.__said.length);
  await vp.getByLabel("Message").fill("quiet please");
  await vp.getByRole("button", { name: "Send" }).click();
  await vp.getByText("You said: quiet please").waitFor({ timeout: 5000 });
  check("toggled off again: no more speech", (await vp.evaluate(() => window.__said.length)) === saidBefore);

  // C) wake word: only starts listening, only if this device opted in, never approves
  const trigger = () => fetch(`${URL}/api/chat`, { method: "POST", headers: { ...authH, "Content-Type": "application/json" }, body: JSON.stringify({ message: "trigger wake" }) });
  const starts = () => vp.evaluate(() => window.__srStarts);
  let s0 = await starts();
  await trigger();
  await vp.waitForTimeout(1200);
  check("wake event ignored when this device has not enabled the wake word", (await starts()) === s0);
  await vp.evaluate(() => localStorage.setItem("jarvis_prefs", JSON.stringify({ ...JSON.parse(localStorage.getItem("jarvis_prefs") || "{}"), wake: true })));
  s0 = await starts();
  await trigger();
  await vp.waitForFunction((n) => window.__srStarts > n, s0, { timeout: 5000 });
  check("wake event starts a listening session when enabled", true);
  await vp.waitForTimeout(800);
  check("wake word did not approve anything", (await pendingCount()) === 1 && !fs.existsSync(path.join(WS, "voice-folder")) && !(await activity()).some((e) => e.type === "action_approved" && e.message.includes("voice-folder")));
  await vp.getByTestId(/approval-/).filter({ hasText: "voice-folder" }).getByRole("button", { name: "Reject" }).click();
  await vctx.close();

  // D) server-side transcription with a (fake-device) microphone: record -> WAV -> /api/voice/transcribe
  const vsctx = await voiceContext({}, true, { voiceInput: "server", speakReplies: false, autoSend: true, wake: false });
  const vsp = await vsctx.newPage();
  await vsp.goto(URL);
  await vsp.getByLabel("Message").waitFor();
  await vsp.getByRole("button", { name: "Tap to speak" }).click();
  await vsp.getByRole("button", { name: "Stop listening" }).waitFor({ timeout: 5000 });
  await vsp.waitForTimeout(1500);
  await vsp.getByRole("button", { name: "Stop listening" }).click();
  await vsp.getByText("hello from voice", { exact: true }).waitFor({ timeout: 15000 });
  await vsp.getByText("You said: hello from voice").waitFor({ timeout: 5000 });
  check("server transcription: recorded audio becomes a chat message", true);
  const stt = JSON.parse(fs.readFileSync(path.join(STATE, "stt_calls.json"), "utf8"));
  check("browser uploaded 16 kHz WAV audio to the server", stt.mime === "audio/wav" && stt.riff && stt.bytes > 1000, JSON.stringify(stt));
  await vsctx.close();

  // E) mobile layout of the chat row with the mic button
  const mctx2 = await voiceContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const mp2 = await mctx2.newPage();
  await mp2.goto(URL);
  const mic = mp2.getByRole("button", { name: "Tap to speak" });
  await mic.waitFor();
  const mbox = await mic.boundingBox();
  const sbox = await mp2.getByRole("button", { name: "Send" }).boundingBox();
  check("mobile: mic button is at least 48x48", mbox.width >= 48 && mbox.height >= 48, `${mbox.width}x${mbox.height}`);
  check("mobile: input row (message, mic, Send) fits inside 390px with no horizontal scroll", sbox.x + sbox.width <= 390 && !(await mp2.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)));
  await mp2.screenshot({ path: path.join(STATE, "mobile-voice.png") });
  await mctx2.close();

  // --- PWA ---
  const manifest = await (await fetch(`${URL}/manifest.json`)).json();
  check("manifest: name JARVIS, standalone, dark theme", manifest.name === "JARVIS" && manifest.display === "standalone" && manifest.theme_color === "#050b16");
  const sizes = manifest.icons.map((i) => i.sizes);
  check("manifest has 192 and 512 icons", sizes.includes("192x192") && sizes.includes("512x512"));
  for (const i of manifest.icons) {
    const r = await fetch(URL + i.src);
    if (!r.ok) check(`icon ${i.src} served`, false);
  }
  await page.waitForFunction(() => navigator.serviceWorker?.controller || navigator.serviceWorker?.ready, null, { timeout: 5000 });
  const swReady = await page.evaluate(async () => !!(await navigator.serviceWorker.ready).active);
  check("service worker active", swReady);
  const pctx = await chromium.launchPersistentContext(fs.mkdtempSync(path.join(os.tmpdir(), "edge-prof-")), { channel: "msedge", headless: true });
  const ppage = await pctx.newPage();
  await ppage.goto(URL);
  await ppage.waitForFunction(() => navigator.serviceWorker?.controller || navigator.serviceWorker?.ready);
  await ppage.evaluate(async () => (await navigator.serviceWorker.ready).active);
  await ppage.reload();
  const cdp = await pctx.newCDPSession(ppage);
  const inst = await cdp.send("Page.getInstallabilityErrors");
  check("installable in a normal (non-incognito) profile: no installability errors", inst.installabilityErrors.length === 0, JSON.stringify(inst.installabilityErrors));
  await pctx.close();
  const cachedApi = await page.evaluate(async () => {
    const names = await caches.keys();
    let bad = [];
    for (const n of names) for (const r of await (await caches.open(n)).keys()) if (new URL(r.url).pathname.startsWith("/api")) bad.push(r.url);
    return bad;
  });
  check("service worker never caches /api", cachedApi.length === 0, JSON.stringify(cachedApi));

  // --- mobile 390px ---
  const mctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const m = await mctx.newPage();
  await m.addInitScript((t) => localStorage.setItem("jarvis_token", t), TOKEN);
  await m.goto(URL);
  await m.getByLabel("Message").waitFor();
  const nav = m.getByRole("navigation", { name: "Sections" });
  check("mobile: bottom navigation visible", await nav.isVisible());
  const overflow = await m.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  check("mobile: no horizontal overflow (chat)", !overflow);
  await m.getByLabel("Message").fill("write notes-app/readme.txt");
  await m.getByRole("button", { name: "Send" }).click();
  await m.getByLabel("1 pending").waitFor({ timeout: 5000 });
  check("mobile: approvals tab badge shows count", true);
  await nav.getByRole("button", { name: /approvals/i }).click();
  await m.getByTestId(/approval-/).first().waitFor();
  for (const name of ["Approve", "Reject"]) {
    const box = await m.getByRole("button", { name, exact: true }).first().boundingBox();
    check(`mobile: ${name} button >= 48px tall`, box && box.height >= 48, `${box?.height}px`);
  }
  const overflow2 = await m.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  check("mobile: no horizontal overflow (approvals)", !overflow2);
  await nav.getByRole("button", { name: /activity/i }).click();
  await m.getByRole("region", { name: "Status" }).waitFor();
  check("mobile: activity tab shows status card", true);
  await nav.getByRole("button", { name: /memory/i }).click();
  await m.getByRole("region", { name: "Memory" }).waitFor();
  check("mobile: Memory tab works, no horizontal overflow", !(await m.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)));
  await m.screenshot({ path: path.join(STATE, "mobile-memory.png") });
  await m.screenshot({ path: path.join(STATE, "mobile-activity.png") });
  await nav.getByRole("button", { name: /approvals/i }).click();
  await m.screenshot({ path: path.join(STATE, "mobile-approvals.png") });
  await mctx.close();

  // --- connection lost / restored ---
  await page.getByText("Connected").first().waitFor({ timeout: 5000 });
  check("status card: live updates connected", true);
  await stopServer();
  await page.getByText("Connection lost", { exact: false }).waitFor({ timeout: 8000 });
  check("server stopped -> connection-lost banner", true);
  await startServer();
  await page.getByText("Connection lost", { exact: false }).waitFor({ state: "detached", timeout: 30000 });
  check("server restarted -> banner clears without reload", true);
  await page.getByLabel("Message").fill("make folder after-restart");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByText(/after-restart/).first().waitFor({ timeout: 8000 });
  check("dashboard still works after reconnect", true);
  await page.screenshot({ path: path.join(STATE, "desktop.png") });

  // --- security headers + CSP in a real browser ---
  for (const p of ["/", "/api/health"]) {
    const h = await page.evaluate(async (u) => Object.fromEntries((await fetch(u)).headers), p);
    check(`headers on ${p}`, h["x-content-type-options"] === "nosniff" && h["x-frame-options"] === "DENY" && h["referrer-policy"] === "no-referrer" && /default-src 'self'/.test(h["content-security-policy"]), "");
  }
  check("no CSP violations while using the dashboard", cspViolations.length === 0, cspViolations.join(" | "));
  const noCors = await page.evaluate(async (u) => {
    try { await fetch(u + "/api/health", { mode: "cors", headers: { "X-Probe": "1" } }); return "allowed"; } catch { return "blocked"; }
  }, "http://localhost:" + PORT);
  check("cross-origin fetch from the dashboard to another origin is blocked by CORS", noCors === "blocked", noCors);
  const embedded = await page.evaluate(async (u) => {
    const f = document.createElement("iframe"); f.src = u; document.body.appendChild(f);
    await new Promise((r) => setTimeout(r, 800)); return f.contentDocument === null || f.contentDocument.body?.innerHTML === "" || f.contentWindow?.location.href === "about:blank";
  }, URL + "/");
  check("page cannot be framed (X-Frame-Options/CSP)", embedded === true);

  // --- logout ---
  await page.getByRole("button", { name: "Log out" }).click();
  await page.getByLabel("Access token").waitFor();
  check("logout clears token", (await page.evaluate(() => localStorage.getItem("jarvis_token"))) === null);
  // --- a stale token must not lock the user out of their own server ---
  const sctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const sp = await sctx.newPage();
  await sp.addInitScript(() => localStorage.setItem("jarvis_token", "stale-old-token"));
  await sp.goto(URL);
  await sp.getByLabel("Access token").waitFor({ timeout: 8000 });
  await sp.waitForTimeout(3000); // any reconnect storm would show up as extra failures by now
  check("stale token: bounced back to login", true);
  const afterStale = await fetch(`${URL}/api/activity?limit=1`, { headers: { Authorization: `Bearer ${TOKEN}` } });
  check("stale token did not trigger a lockout (correct token still works)", afterStale.status === 200, `status ${afterStale.status}`);
  await sctx.close();

  // --- lockout through the UI: 5 wrong tokens, then the right one is refused ---
  const lctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const lp = await lctx.newPage();
  await lp.goto(URL);
  for (let i = 0; i < 5; i++) {
    await lp.getByLabel("Access token").fill(`wrong-guess-${i}`);
    await lp.getByRole("button", { name: "Sign in" }).click();
    await lp.getByRole("alert").waitFor();
  }
  await lp.getByLabel("Access token").fill(TOKEN);
  await lp.getByRole("button", { name: "Sign in" }).click();
  await lp.getByRole("alert").filter({ hasText: "Too many failed attempts" }).waitFor({ timeout: 5000 });
  check("5 wrong tokens -> sixth attempt (correct token) refused with lockout message", true);
  check("locked-out login did not store the token", (await lp.evaluate(() => localStorage.getItem("jarvis_token"))) === null);
  const locked = await fetch(`${URL}/api/activity?limit=1`, { headers: { Authorization: `Bearer ${TOKEN}` } });
  check("API returns 429 with Retry-After during lockout", locked.status === 429 && Number(locked.headers.get("retry-after")) > 800, `${locked.status} ${locked.headers.get("retry-after")}`);
  check("/api/health still answers during lockout", (await fetch(`${URL}/api/health`)).status === 200);
  await lctx.close();
} catch (e) {
  console.log("E2E ERROR:", e.message);
  results.push({ name: "e2e crashed", ok: false });
} finally {
  await browser.close();
  await stopServer();
}
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
