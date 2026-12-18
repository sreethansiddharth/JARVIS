    # JARVIS

Personal agent, built per `../JARVIS_BUILD_SPEC.md`. **Current version: v1.8 (Build with Claude)** - Claude Code builds new projects from your idea while you answer its questions and approve its commands from the dashboard; usable from your iPhone even when the laptop is off; starts by itself when you log in; installable web UI for chat, approvals, activity, status and memory, usable from your iPhone over Tailscale HTTPS; JARVIS can scaffold projects, draft reports and use git, all behind approvals; you can talk to it and have replies read aloud. The agent can *propose* changes; nothing changes until you approve.

## Run (Windows, Python 3.12)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env          # then edit JARVIS_WORKSPACE
.venv\Scripts\python -m backend.scripts.make_token   # prints your token ONCE, stores only its hash in .env
.venv\Scripts\python -m backend.run                  # honours JARVIS_HOST / JARVIS_PORT from .env
```

**Changing the token.** The token stays the same until you change it. In the dashboard: Settings -> **Access token** (current token + new token twice, at least 8 characters, no spaces); it works at once, this device stays signed in, other devices must sign in again. Forgot it? On the PC run `.venv\Scripts\python -m backend.scripts.make_token --force --choose` to type a new one (or without `--choose` for a random one), then restart JARVIS.

(`python -m uvicorn backend.api.main:app --port 5000` also works, but then uvicorn's own `--host` flag decides the binding and `JARVIS_HOST` is ignored.)

Check it:

```powershell
curl http://127.0.0.1:5000/api/health                                   # 200, no token
curl http://127.0.0.1:5000/api/activity                                 # 401
curl -H "Authorization: Bearer <your token>" http://127.0.0.1:5000/api/activity   # 200
```

Run the tests: `.venv\Scripts\python -m pytest`

**Folders outside the workspace.** By default JARVIS only touches `JARVIS_WORKSPACE`. `JARVIS_EXTRA_FOLDERS` (full paths, comma-separated, e.g. Downloads, Documents, Desktop) lets the file tools (list, read, create, write, move, rename, delete) also use those folders by full path, e.g. "create a folder Sreethan in my Downloads". Every change there is Tier 3 (one approval each, never batched or auto-approved). JARVIS's own folder, database, logs and WhatsApp session are always refused, even inside an allowed folder. Projects and git stay in the workspace.

## Dashboard (v0.4)

```powershell
cd frontend
npm install
npm run build          # produces frontend/dist, which the backend serves at /
cd ..
.venv\Scripts\python -m backend.run
```

Open http://127.0.0.1:5000 and sign in with your token. For UI development run `npm run dev` (port 5173, proxies `/api` and `/ws` to the backend).

- **Layout:** 3 columns on desktop; on phones (<768px) one column with a bottom nav (Chat / Approvals / Activity). Approve/Reject are 48px tall.
- **Live updates:** `/ws` pushes activity entries and chat replies; the first frame must be `{"type":"auth","token":...}` (the token is never in the URL). The client reconnects with 1s -> 15s backoff and shows a "Connection lost" banner while down.
- **PWA:** `manifest.json` + icons + a service worker that caches the app shell only (never `/api` or `/ws`). Chrome/Edge show "Install app"; on iPhone use Share -> Add to Home Screen (needs HTTPS, see v0.5).
- **Tests:** `npm test` (Vitest) and the browser e2e `npm run e2e` (needs Edge + a built frontend; drives a demo server with a scripted fake model, no Gemini key).
- `GET /api/status` feeds the status card. The model row (labelled Gemini or Groq) reflects the outcome of the most recent model call (no extra API calls are made).

## Use from iPhone (v0.5)

The safest setup keeps JARVIS listening on this PC only (`JARVIS_HOST=127.0.0.1`) and lets **Tailscale** publish it as HTTPS to your own devices. Nothing is exposed to your Wi-Fi or the internet.

1. Install Tailscale on the PC and on the iPhone and sign in to the **same account** on both.
2. In the Tailscale admin console (DNS page) turn on **MagicDNS** and **HTTPS Certificates**.
3. Start JARVIS: `.venv\Scripts\python -m backend.run` (with `JARVIS_HOST=127.0.0.1`).
4. On the PC run: `tailscale serve --bg 5000`. It prints an address like `https://<pc-name>.<tailnet>.ts.net`. Check it with `tailscale serve status`.
5. **Do not use `tailscale funnel`.** Funnel publishes to the public internet; `serve` stays inside your tailnet. `tailscale funnel status` should say it is off.
6. On the iPhone (Tailscale connected) open that address in **Safari**, sign in with your token, then Share -> **Add to Home Screen**. Opening it from the home-screen icon gives the standalone app.
7. HTTPS is what lets iOS grant microphone access later (v0.8).

To stop sharing: `tailscale serve reset`.

**Security model for remote access**

- **Lockout:** 5 wrong tokens from one address within 10 minutes blocks that address for 15 minutes. The block also refuses the correct token, covers both the REST API and `/ws`, and every failed attempt is logged (address only, never the token). Behind `tailscale serve` every request reaches JARVIS from `127.0.0.1`, so the real caller address is taken from `X-Forwarded-For`, and only when the direct peer is this PC (a remote caller cannot forge it). The block list is in memory: restarting JARVIS clears it.
- **Headers on every response:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a restrictive `Content-Security-Policy` (own origin only, no inline scripts, WebSocket only to the page's own host), `Permissions-Policy` (microphone only for this origin), `Cache-Control: no-store` on `/api/*`, and HSTS when reached over HTTPS.
- **CORS:** same-origin only by default (the dashboard needs no CORS). Add other dashboard origins with `JARVIS_ALLOWED_ORIGINS=https://<pc-name>.<tailnet>.ts.net,...`. The WebSocket also checks the browser `Origin` against the host it was reached on; if the phone shows "Connection lost" while pages load, look for `ws_origin_rejected` in the Activity log and add that origin to `JARVIS_ALLOWED_ORIGINS`.
- **Direct LAN binding (not recommended):** `JARVIS_HOST=0.0.0.0` makes JARVIS listen on every network interface. `backend.run` prints a warning, the activity log records `network_exposure_warning`, and the server refuses to start unless `JARVIS_TOKEN_HASH` is set. Windows Firewall will probably prompt you, and the connection is plain HTTP (no microphone on iPhone).

## Run on startup (v0.9)

JARVIS can start by itself every time you log in to Windows, with no window and no manual step.

**Before you register it:** the virtual environment exists (`.venv`), `.env` has your `JARVIS_TOKEN_HASH`, and `npm run build` has been run in `frontend/` (see Run and Dashboard above).

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -StartNow     # create the task and start it now
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Unregister   # stop JARVIS and remove the task
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -DryRun       # show what it would create
```

No administrator rights or password are needed. Check it worked: open `http://127.0.0.1:5000/api/health` (or the dashboard).

**What the task does**

- A Task Scheduler task named **JARVIS**, trigger **At log on**, running `scripts\start_jarvis.bat` in a hidden window.
- It runs **in your own session** ("Run only when user is logged on"; the "whether user is logged on or not" option is deliberately off) so it can reach your workspace folder. When you are logged out, JARVIS is not running.
- **No second copy:** the launcher first checks whether anything is listening on the port (`JARVIS_PORT` from `.env`, default 5000) and exits if so. Running the `.bat` twice is harmless.
- **Restart after a crash:** if the server exits with an error, the launcher restarts it after 1 minute, up to 3 times (the counter resets if it had been running for 10+ minutes). A normal stop is not restarted. The task also carries Task Scheduler's own "restart on failure: 3 times, 1 minute apart" settings, but I tested that Task Scheduler does **not** act on a non-zero exit code, so the launcher does the real work.
- **Logs** (`data\logs\`): `server.log` is what the server prints; `launcher.log` records starts, "already running", crashes and restarts. Each rolls over to `.1` at 5 MB.
- `-Unregister` ends the launcher and the server it started, then removes the task. A server you started by hand in a terminal is left alone.

**Alternative: the Startup folder.** Press Win+R, run `shell:startup`, and drop in a shortcut to `scripts\start_jarvis.bat` (right-click the shortcut -> Properties -> Run: *Minimized*). It starts JARVIS at log on too and the launcher still restarts a crashed server, but a minimized console window stays in your taskbar and there is no Task Scheduler management. Use one method or the other; if you accidentally use both, the port check stops a second copy. To undo, delete the shortcut.

**Test it end to end** (about 3 minutes; uses a throwaway task, refuses to run if something already holds the port, cleans up after itself): `powershell -ExecutionPolicy Bypass -File scripts\test_autostart.ps1`

## Use it when the laptop is off (v1.5)

JARVIS can run on a small always-on cloud server, so the iPhone app opens and works even while the laptop is off.

**How the work is split.** The cloud server runs chat, memory, web search, drafts, voice input, the activity log and Approvals. Anything that needs the laptop's disk runs on the laptop: files and folders, git, projects, reports, installs and WhatsApp sending. The laptop dials out to the cloud over Tailscale. Nothing on the laptop listens for the cloud.

- **Laptop on:** everything works from the phone. The laptop prepares each change, decides its tier (with its own sandbox and sensitive folders), and runs it after you approve it on the phone.
- **Laptop off:** chat, memory and web still work. Reading laptop files fails with a clear message. A change you ask for is **queued**, not approved. When the laptop links again it shows up in Approvals like any other change. Queued jobs expire after 24 hours. Approving an existing card is refused (it stays pending) until the laptop is back.
- **The status card** shows Laptop: Online/Offline and any jobs waiting for it.
- **Laptop only:** the Project Builder and WhatsApp linking (the QR code) work directly on the laptop. Use the laptop dashboard (http://127.0.0.1:5000) for those.

**1. Get a free server.** Any Ubuntu 22.04/24.04 VM you can SSH into. Free options (both need a card at sign-up, and both are $0 within the free limits):
- Oracle Cloud "Always Free": a `VM.Standard.E2.1.Micro` (AMD, x86) in the Mumbai or Hyderabad region, with the Ubuntu 24.04 image.
- Google Cloud "Always Free": an `e2-micro` in us-west1 / us-central1 / us-east1 with a standard 30 GB disk.

Use an x86 (AMD/Intel) machine. No inbound ports need to be opened apart from SSH.

**2. Tailscale everywhere.** The laptop, the iPhone and the server must be signed in to the **same** Tailscale account. The server is never published to the internet (no funnel).

**3. Install it from the laptop** (PowerShell, from the `jarvis` folder):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\push_cloud.ps1 -Server ubuntu@<server-ip> -Key C:\path\to\ssh-key -WithData
```

The script:
1. Creates a link secret. The laptop keeps the secret in `.env` (`JARVIS_LINK_TOKEN`); the server only gets its hash.
2. Builds the dashboard.
3. Uploads the code and a server `.env`. That file holds your token hash, the link hash and your AI keys.
4. Installs a `jarvis` systemd service on the server.
5. Joins the server to Tailscale; it prints a sign-in link the first time.
6. Writes `JARVIS_CLOUD_URL` into the laptop's `.env`.

Use `-WithData` only the first time: it copies your memories and chat history to the server. Run the script again without it whenever you update JARVIS.

**4. Restart JARVIS on the laptop.** The status card on the laptop dashboard then shows **Cloud link: Linked**.

**5. On the iPhone** (Tailscale on): open `https://jarvis-cloud.<tailnet>.ts.net` in Safari, sign in with your usual token, then Share -> Add to Home Screen.

**Security notes**
- The phone, the laptop and the server only talk inside your tailnet. On the server, JARVIS listens on 127.0.0.1 only.
- The link secret is separate from your access token. A wrong link secret counts toward the same 5-tries lockout.
- Treat the server like the laptop: it holds your AI keys and can ask the laptop to run changes you have approved. The laptop still applies its own sandbox, re-checks every change before running it, and logs each request from the cloud in its own activity log (`cloud_request`, `cloud_action_run`).
- Changing the token in Settings changes it only on the server you are signed in to.
- Server logs: `sudo journalctl -u jarvis -n 100`. Restart: `sudo systemctl restart jarvis`.

## Voice (v0.8)

**Approving by voice (changed in v1.14).** The AI itself can never approve anything (it has no approval tool). Since v1.14 *you* can approve or reject by saying or typing a short command; see "Talk to JARVIS like a person" below for the exact rules.

**Talking to JARVIS** - tap the mic button next to the message box. Two input methods, chosen in Settings -> Voice -> *Voice input method*:

| Method | How it works | Notes |
|---|---|---|
| **Browser speech recognition** | The browser's built-in recogniser (Web Speech API). | Fast, no server call. Audio goes to the browser vendor's speech service (Apple / Google). Unreliable in iPhone home-screen apps. |
| **Record and transcribe on the server** | Records audio, converts it to 16 kHz WAV in the browser, uploads it to `POST /api/voice/transcribe`, which has the model provider transcribe it (Gemini, or Whisper on Groq). | Works wherever the microphone does, including iPhone home-screen apps. Needs the active provider configured. Audio is sent to that provider (like chat), never stored; only its size is logged. Max 60 s / 10 MB, 20 requests per minute. |

**Auto** (default) uses the browser recogniser when there is one and falls back to the server; inside an **iPhone home-screen app** it prefers the server method. Settings shows what *this device* supports and what Auto would pick. Microphone use needs HTTPS (or localhost): see "Use from iPhone".

**Which one works on your iPhone?** Both were exercised in desktop Edge only (browser recognition with a stub, server transcription with Edge's fake microphone and a fake transcriber). I could not test iPhone Safari. To check on the phone, over the Tailscale HTTPS address: open Settings -> Voice and read the diagnostics line, then try the mic in a Safari tab (Auto) and again from the home-screen icon; if either fails, set *Voice input method* to **Server** and try again.

**Read replies aloud** - Settings -> *Read replies aloud* (default **off**), using the device's built-in voice. Only replies to what *this* device just did are read; code blocks and links are skipped; starting the mic or sending a new message stops the speech. iOS only allows speech after a tap, so flipping the toggle (or *Test voice*) unlocks it.

**Voice message handling** - a recognised message is sent straight away (Settings -> *Send voice messages automatically*; turn it off to review the text first). Requests are recorded in the activity log as `input: voice`.

**Wake word ("Hey Jarvis") - optional, off by default.** Local-only detection with openWakeWord running on the PC's microphone:

1. `.venv\Scripts\python -m pip install -r requirements-voice.txt` (first start also downloads ~7 MB of models; after that nothing leaves the PC).
2. Set `JARVIS_WAKE_WORD=true` in `.env` and restart. (`JARVIS_WAKE_THRESHOLD`, default 0.6, trades missed detections against false ones.)
3. On each dashboard device, enable Settings -> *Start listening on the wake word*.

A detection only publishes an empty `wake` event; a dashboard that opted in then **starts a listening session** - exactly what tapping the mic does. It carries no data and nothing in the backend reacts to it, so it cannot approve or run anything. If the packages or microphone are missing the server runs normally and Settings shows the reason. **Verified here:** the packages install on Python 3.12/Windows, the real `hey_jarvis` model loads and scores silence 0.0002 / noise 0.04 (under the threshold), the service logic (threshold, cooldown, errors, shutdown) is unit-tested and the browser flow is tested end to end. **Not verified:** a real "Hey Jarvis" spoken at the microphone (I did not turn your microphone on).

## Projects, reports and git (v0.7)

| Tool | Risk | What it does |
|---|---|---|
| `create_project(name, template)` | write, Tier 1 | New project folder from `python-basic` (`src/`, `tests/`, `README.md`, `.gitignore`, `requirements.txt`), `report` (`report.md`, `figures/`) or `web-basic` (`index.html`, `style.css`, `script.js`). The approval card lists the folder and every file, plus a tree preview. Templates live in `backend/templates/`. |
| `draft_report(path, title, sections)` | write, Tier 1 in a project | Writes a Markdown file (`.md`, must not exist). The card shows the first 40 lines. |
| `git_status(path)` | **read** | Branch and changed files. No approval. |
| `git_init(path)` | write, Tier 1 | `git init -b main` in an existing project folder. |
| `git_add(path, files)` | write, Tier 2 | Stage files (`.` = everything not ignored). The card lists the exact files that would be staged. |
| `git_commit(path, message)` | write, Tier 2 | Commit what is staged; message 5-200 characters. The card lists the staged files. |

There is **no `git_push`** (the spec leaves pushing for a later decision), and no clone/pull/fetch/remote/reset.

**Git safety**

- One fixed wrapper (`tools/git_tools.py::run_git`) runs `subprocess.run([...], shell=False)` with an allow-list of sub-commands (`status init add commit diff rev-parse`, and `config --get`), only inside the workspace and only in a folder that has its own `.git` (a repo higher up is never picked up).
- Anything in a repo that could make git run a program is disabled on every call: hooks are redirected to an empty folder, `core.fsmonitor` is off, no pager/editor/GPG prompt, pathspec magic is off, inherited `GIT_*` variables are dropped. Tests prove a post-commit hook and an fsmonitor command in a repo do **not** run (each with a control experiment showing plain git would run them).
- File tools refuse to create, change, move or rename anything inside a `.git` folder, so JARVIS cannot plant a hook or edit the repo config.
- `git add` / `git commit` enumerate the exact files up-front. If the set changes between your approval and execution, the action is refused. Staging a credential-looking file (`.env`, `*.pem`, `id_rsa`, ...) or a commit message containing a secret makes the action Tier 3 / Safe mode.
- **Steps are sequential:** a step is validated against the repo as it is when proposed, so JARVIS can only propose `git_add` after `git_init` has actually run, and `git_commit` after files are staged. Each of the three needs its own approval, in order. After each approval JARVIS is notified and can propose the next step.
- Commits use your git identity if configured, otherwise `JARVIS <jarvis@localhost>`.

## Memory (v0.6)

JARVIS keeps short notes about you (categories: `preference`, `project`, `decision`, `fact`) in the `memories` table.

- **Tools:** `remember(category, content)` and `forget(memory_id)` are write tools: each goes through the approval gate as **Tier 3 / Safe mode** (one approval per memory). `recall(query)` is read-only keyword search (SQLite `LIKE`, plurals folded, best match then newest first).
- **In every chat turn** the system prompt includes your active memories, newest first, capped at 1,500 characters in total, each with its `#id` so the model can propose `forget`. The block is labelled as data, not instructions.
- **Secrets are refused**, both when the model proposes `remember` (no approval card is even created) and again inside the store when the action runs: API keys/tokens, passwords ("my password is ..."), card/bank-account numbers, government IDs, emails, phone numbers, medical/financial details, long random-looking strings.
- **Forget = soft delete:** the row stays (`active = 0`) but is never shown to the model or in the panel again. Forgetting the same text and remembering it again creates a new row.
- **Dashboard:** a Memory panel (right column on desktop via the Activity/Memory switch; a Memory tab on phones) with search and a two-step "Forget". Deleting there is your own click, so it applies immediately; the agent can never delete without approval.
- API: `GET /api/memories?q=...`, `DELETE /api/memories/{id}`. Changes are logged (`memory_added`, `memory_forgotten`) and pushed to open dashboards.

## Chat (v0.2)

Set `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env` and restart. Without them `/api/chat` returns 503 with instructions.

**Message drafts (WhatsApp / email).** Ask e.g. "send a WhatsApp to 98765 43210 saying I'm late". JARVIS never sends anything itself (the spec permanently excludes unattended sending): `draft_whatsapp` / `draft_email` build a `https://wa.me/...` or `mailto:` link, and the reply shows an **Open in WhatsApp / Open in email** button that opens the app with the draft filled in; you press Send there. Works on the PC (WhatsApp Desktop or web) and on the phone. Numbers without a country code use `JARVIS_PHONE_COUNTRY_CODE` (otherwise JARVIS asks). The activity log keeps only a masked number and the message length.

**Sending WhatsApp messages (opt-in, beyond the spec).** The spec only allowed drafts and excludes *unattended* sending; at the owner's request JARVIS can now send from your own WhatsApp **after you approve each message**. Setup: `pip install -r requirements-whatsapp.txt`, set `JARVIS_WHATSAPP_SEND=true`, restart, then Settings -> WhatsApp -> **Link WhatsApp** and scan the QR code with your phone (WhatsApp -> Linked devices). Then "send a WhatsApp to 98765 43210 saying I'm late" proposes `send_whatsapp`: a **Tier 3 / Safe-mode** card (fixed in `security/policy.py`, never batched or auto-approved) showing the exact number and text. As soon as the card appears, a hidden Edge window starts loading WhatsApp Web with your saved session (`data/whatsapp/`), so on Approve it only opens the chat (a couple of seconds), presses Send and reports success only when WhatsApp shows the sent tick; otherwise it says so, so you can check your phone before retrying. The window closes after 5 idle minutes. Daily cap `JARVIS_WHATSAPP_DAILY_CAP` (default 30, survives restarts). The activity log keeps a masked number and the length only. WhatsApp does not officially support automating WhatsApp Web, so keep it to a few personal messages. If WhatsApp is not linked (or was logged out) JARVIS falls back to a draft. Unlink in Settings, and also remove the device under Linked devices on the phone.

**Using Groq instead of Gemini.** Set `JARVIS_LLM_PROVIDER=groq`, `GROQ_API_KEY` (starts with `gsk_`) and `GROQ_MODEL` (tested: `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`), then restart. Voice transcription then uses `GROQ_STT_MODEL` (default `whisper-large-v3-turbo`; accepts WAV, MP3, OGG, FLAC, M4A). Switch back with `JARVIS_LLM_PROVIDER=gemini`; the other provider's settings are ignored, never used as a silent fallback. A used-up daily quota (either provider) stops at once with a message saying when it resets.

```powershell
curl -X POST http://127.0.0.1:5000/api/chat -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d "{\"message\": \"what files are in my workspace?\"}"
```

Tools (all read-only): `list_directory`, `read_file` (text only), `get_current_time`, `web_search`. History: `GET /api/chat/history`. Max 10 tool calls per turn; last 20 messages sent as context.

## Approvals (v0.3)

Write tools (`create_folder`, `write_file`, `move_path`, `rename_path`, `delete_path`) never run inside the agent loop. They create a pending action (SQLite, survives restarts, expires after 24h).

| Endpoint | Purpose |
|---|---|
| `GET /api/approvals` | pending actions (`?status=` for others) |
| `POST /api/approvals/{id}/approve` | run the stored action. Body `{"confirm_name": "<exact name>"}` required for deletes |
| `POST /api/approvals/{id}/reject` | discard |
| `POST /api/approvals/batch/approve` | `{"ids": [...]}` approve a group (Batch-mode actions only, one project folder, max 50) |
| `GET/POST/DELETE /api/settings/sensitive-folders` | mark a folder sensitive (everything inside becomes Tier 3) |

Tiers (assigned in `security/policy.py`, never by the model): **1** new file/folder in a project folder, **2** modifying an existing file in a project folder (diff shown), **3** everything else - delete, move, rename, files in the workspace root, `.env`/`data/`/`memory/`, credential-looking filenames, sensitive folders, and content that looks like keys/passwords/IDs/cards/emails/phones/medical-financial details. Tier 1-2 = Batch mode, Tier 3 = Safe mode (one approval each). After a decision the model is told via a `[System notice]` message and replies; that reply is returned as `assistant_reply`.

## Layout (v0.1 - v0.4)

- `frontend/` - React + Vite + TypeScript + Tailwind v4 dashboard (`src/components`, `src/pages`, `src/lib/api.ts`, `src/lib/ws.ts`)
- `backend/core/events.py` - thread-safe pub/sub behind `/ws`

- `backend/security/policy.py` - tiers, modes, sensitive-content patterns
- `backend/core/approvals.py` - pending queue, approve/reject/batch, expiry
- `backend/tools/file_writes.py` - write tools (`prepare_*` builds summary/preview with no side effects, `do_*` executes)

- `backend/core/agent.py`, `llm.py` - agent loop and the Gemini / Groq clients (`LLMClient` interface, `make_llm` picks the provider; faked in tests)
- `backend/tools/` - `registry.py` (schema validation, risk levels; non-`read` tools are refused until v0.3), `files.py`, `system.py`, `web.py`
- `backend/api/routes/chat.py`

- `backend/core/config.py` - `.env` settings; refuses to start without `JARVIS_TOKEN_HASH` / `JARVIS_WORKSPACE`
- `backend/core/logger.py` - JSON-lines activity log (`data/logs/YYYY-MM-DD.jsonl`) mirrored to SQLite, with secret redaction
- `backend/core/db.py` - SQLite tables `pending_actions`, `activity_log`, `chat_messages`
- `backend/security/sandbox.py` - `resolve_safe_path()`; rejects `..`, outside-absolute, UNC, drive-relative, escaping symlinks/junctions
- `backend/api/auth.py` - bearer token, SHA-256 compared with `hmac.compare_digest`
- `backend/api/security.py` - login lockout, client IP, security headers/CSP, WebSocket origin check; `backend/run.py` - entry point that honours `JARVIS_HOST`
- `backend/scripts/make_token.py` - token generator

## Project Builder (v1.4)

Describe a project and JARVIS plans it, builds it version by version with one sub-agent per version, integrates the pieces, and writes a report. **Needs a configured model provider in `.env`** (Gemini or Groq) (tests use scripted models). Open it with the **Projects** button.

1. **Plan.** A planner agent turns your description into a *Project Plan*: versions (name, folder, scope, deliverables, `depends_on`, checks, acceptance criteria, optional web `render` entry) plus integration checks. Code validates it (safe folder names, no dependency cycles, every check on the whitelist). You can rename, remove, reorder and edit scope before anything exists on disk.
2. **Approve the plan.** This is the one batch approval: it creates `<workspace>/<name>/` with `PLAN.json`, `.gitignore`, a git repo (`main`) and the first commit. Before this, **nothing** is written.
3. **Build.** Version agents run one after another in dependency order. An agent may *write* only inside its own folder and *read* only its own folder, the folders of versions it depends on, and `PLAN.json`; anything else is blocked by code and logged (`scope_violation`). Agents never write files themselves - they propose, you approve (standard speed batches the proposals of one turn; careful speed asks for every action on its own).
4. **Checks and fixing.** After writing, the agent runs the version's checks. A failing check gets at most **3 fix attempts**, then the agent stops and the build reports what failed (the files stay).
5. **Git.** After a version's checks pass, one approval creates the branch `version/<folder>` and commits that folder. After every version, the integration agent checks the interfaces, runs the full suite, writes `INTEGRATION_REPORT.md` and `PROJECT_REPORT.md`, commits them on `integration/final`, and then each branch is merged into `main` with **its own Safe-mode approval**. Nothing is ever pushed (there is no remote, and `push` is not a command JARVIS can run).
6. **Controls.** Pause (takes effect at the next step), Resume, Cancel (keeps every file, lists what was created, rejects pending actions), a model-call **budget** (default 300; the build pauses when it is used up and *Continue* adds calls), and a restart pauses a running build until you press Resume.

**Check whitelist (`security/policy.py::parse_check_command`).** Only `pytest [-q|-x|-v|-vv|--maxfail=N] [relative paths]`, `python -m py_compile <relative .py files>`, `npm test` and `npm run build`. No shell characters, no other programs, no absolute paths or `..`. A plan containing anything else is rejected at planning, at editing and again at approval. Checks run with `shell=False`, in the version's folder, a 180 s timeout, and a sanitized environment (no JARVIS, Gemini or Groq variables).

**Installs.** `project_install` (internal tool): pip into the project's own `.venv` with `--only-binary=:all:`, or `npm install --save-exact --ignore-scripts`. Exact versions only (no ranges, `latest`, URLs or git refs). Tier 2 but always Safe mode (it reaches the network), one package per approval.

**Auto-approval (off by default).** Per project, turned on with an explicit confirmation. It approves only *creating a new file or folder inside that project* when the action is Tier 1 (so never a sensitive folder or content), never modifications, deletes, moves, installs, git commits, merges or anything outside the project folder. Each one is logged as `auto-approved` (filter in the Activity tab), capped at 200 per day per project (`JARVIS_AUTO_APPROVE_DAILY_CAP`). **Pause auto-approval** is on the project page and in a banner on the Approvals tab (pauses it for all projects immediately).

**Model routing.** `JARVIS_MODEL_PLANNER`, `JARVIS_MODEL_BUILDER`, `JARVIS_MODEL_INTEGRATION` choose a model of the active provider per role (empty = `GEMINI_MODEL` / `GROQ_MODEL`). `JARVIS_EXTERNAL_CODING_TOOL` is reserved and **not implemented**.

API: `POST /api/projects`, `GET /api/projects[/{id}]`, `POST /api/projects/{id}/plan|approve-plan|pause|resume|cancel|continue|auto-approve|auto-approve/pause`, `POST /api/projects/auto-approve/pause-all`, `GET /api/projects/{id}/logs|files|screenshots/{name}`. Rendered web versions are screenshotted with headless Edge/Chrome if one is installed (skipped, and noted in the report, otherwise).

## Task Crew - several things at once (v1.7)

Give JARVIS a list and it works on all of it at the same time, **one agent per task**, on this PC with the normal tools (files and the extra folders, web search, git, projects, reports, WhatsApp/email drafts or sending, memory). Open the **Crew** button, or just list the tasks in chat ("do these: 1) ... 2) ... 3) ...").

- **Starting.** From chat, JARVIS turns the list into **one approval card** ("Run 3 task(s) in parallel", with the list in its preview); nothing runs until you tap Approve (rejecting it cancels the list). On the Crew page, pressing **Start** is the approval. Turn on *Start them without asking* (Crew page) to skip the card for lists from chat.
- **While they run.** Read-only steps run at once. Every change is a normal approval card labelled **Task: ...**, and that agent **waits for your decision** and then continues (rejected steps are not retried), so multi-step jobs can finish. The other agents keep working meanwhile. A task agent cannot start more task lists.
- **Auto-approve small safe steps** (off by default, per list or as the default for chat lists): only Tier 1 *creating a new file or folder inside a project folder of the workspace*. Edits, deletes, moves, messages, installs and git always ask you. Uses the same daily cap and the same *pause auto-approval* switch as projects.
- **Finished.** Each task ends with a short report (with draft buttons built by code, as in chat); when all are done, a summary is posted in chat. Cancel a task or the whole list (its open cards are withdrawn), and retry failed ones. Limits: 10 tasks per list, 20 model calls and 25 tool calls per task. After a restart, a task that was mid-way is marked *interrupted* (retry it); queued ones start.
- **Speed.** `JARVIS_CREW_PARALLEL` (default 2) is how many agents call the model at the same moment. On Groq's free tier (8,000 tokens/minute) agents often wait for the rate limit, so a 3-task list can take a few minutes; a paid tier is much faster.

API: `GET/POST /api/crew/lists`, `GET /api/crew/lists/{id}`, `POST /api/crew/lists/{id}/start|cancel`, `POST /api/crew/tasks/{id}/cancel|retry`, `POST /api/crew/settings`.

## Build with Claude - Claude Code projects (v1.8)

Tell JARVIS a project name and your idea, and **Claude Code** builds it on this PC while you answer and approve from the dashboard or your phone. In chat: "build me a habit tracker with Claude: ..." or open the **Claude** page.

**Setup (once):** `.venv\Scripts\python -m pip install -r requirements-claude.txt`, then restart JARVIS. The SDK ships its own Claude Code and uses the Claude account you're signed in with on this PC (the VS Code extension's sign-in counts), so no API key is needed. Usage counts toward your Claude plan.

1. **Start.** From chat you get one approval card ("Create the project folder X, open it in VS Code and let Claude Code ..."); on the Claude page, pressing *Create and start* is the approval. Nothing happens before that.
2. JARVIS creates `<workspace>\<name>`, writes your idea to `IDEA.md`, and **opens the folder in VS Code** (the `code` command). You can watch the files appear there.
3. **Claude asks first.** It reads `IDEA.md` and asks up to 4 questions if anything essential is unclear. Its questions appear at the **top of Approvals** (and on the Claude page) with its options as buttons, plus a box for your own answer. Your answer goes straight back to Claude.
4. Claude writes **`REQUIREMENTS.md`** (goal, features with acceptance criteria, tech stack, structure, how to run/test, milestones), then **builds and tests** the project milestone by milestone.
5. **You approve its steps.** Each step is decided like this:
   - **Reading files inside the project folder:** allowed.
   - **File edits inside the folder:** allowed (untick *Let Claude edit files...* to approve each edit).
   - **Every command, web access, MCP tool, anything outside the folder and anything in the folder's `.claude\`:** a normal approval card labelled **Claude Code: <name>**, and Claude **waits**. Rejecting tells Claude "the user said no". Claude Code itself runs plainly read-only commands (like `ls`, `echo`, `python --version`) without asking.
6. **Finished.** The summary is posted in chat and shown on the Claude page with a live log of what Claude did. Send it **follow-up instructions** from the page ("add dark mode"); it continues the same Claude conversation. **Stop** withdraws its open cards and questions. After a JARVIS restart a running project is marked *interrupted*: send it a message to continue.

Limits and settings: 3 projects at once; `JARVIS_CLAUDE_MAX_TURNS` (default 300) per run; `JARVIS_CLAUDE_MODEL` (e.g. `sonnet`, `opus`; empty = your Claude Code default). Your global Claude Code allow-rules are deliberately *not* loaded, so they can't skip the dashboard. Laptop only: in cloud mode the page says so.

API: `GET/POST /api/claude/projects`, `GET /api/claude/projects/{id}`, `POST /api/claude/projects/{id}/start|cancel|message`, `GET /api/claude/questions`, `POST /api/claude/questions/{id}/answer`.

## A brain that runs on this PC (v1.22)

JARVIS can now think with an open model running on your own laptop (through [Ollama](https://ollama.com)), with no API, no key and no
account. Nothing you say, and none of your mail, messages or files, leaves the PC. The internet still works: web search and the AI
Radar are JARVIS's own tools, not the model's.

**What this is, and isn't.** Training a brain from scratch would take thousands of GPUs, so it isn't possible. What JARVIS uses is a
small open model that someone else trained. It runs here, and JARVIS supplies the memory, tools, safety rules and personality around it.

**Measured on this laptop** (Core 7 150U, 15.7 GB RAM, no GPU) with `qwen3.5:4b`:

| | Time |
|---|---|
| A normal reply once it's warmed up | about 10 seconds |
| The first message of a session, or the first time you use a new area (e.g. AI Radar) | about 40 seconds (it re-reads JARVIS's 3,000-token instructions once) |
| Writing speed | about 6 words per second |

**What you give up.** A 4-billion-parameter model is far weaker than the 120-billion models the APIs offered. The persona, tool calls and
structured answers worked in testing, but it slips on facts and logic (it once called 22:16 "a few minutes past nine in the evening").
Because the same small model would only check itself, "Think, verify, finalize" is off for the local brain (`JARVIS_ANSWER_CHECK=always` forces it).

**Switch.** The model is already installed (`ollama pull qwen3.5:4b`).
- `powershell -ExecutionPolicy Bypass -File "C:\Users\sreet\Downloads\Nexus\jarvis\scripts\use_local_brain.ps1"`
- Back to an online provider: add `-Back groq` (or `gemini`, `freellmapi`).
- A bigger local model: `ollama pull qwen3.5:9b`, then `-Model qwen3.5:9b`. It is smarter and about twice as slow, and needs about 7 GB of free RAM.

**Still using Groq (if a Groq key is set):** voice input (Whisper), the natural voice and Prompt Guard. They aren't part of the model.
Local replacements aren't built yet.

**How it stays fast on a CPU.** Ollama only re-reads what changed since the last message, and only if everything before it is identical.
So for the local brain JARVIS keeps its instructions fixed, puts the clock in your message instead of in the instructions, replays the
conversation exactly as the model saw it, and only ever adds tools within a chat. If a request would not fit the model's memory, it
is refused or shrunk with a clear message, never silently cut.

## FreeLLMAPI instead of Groq (v1.21)

JARVIS can use [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi) as its model provider (`JARVIS_LLM_PROVIDER=freellmapi`).
It's a router you run yourself that stacks the free tiers of dozens of providers behind one OpenAI-style endpoint, with far
bigger free limits than Groq's 8,000 tokens a minute.

**Is it genuine?** Yes. It's an MIT-licensed project with an established maintainer, many contributors and daily releases. I read
the code that talks to the maintainer's server (freellmapi.co): it only downloads a signed model catalog and checks a premium
licence key. Your prompts are not sent there. It runs on your PC and forwards your requests only to the providers you added keys for.

**Which model?** By the router's own catalog (snapshot 2026.11.04), the smartest models are GLM-5.3 and **Qwen3.8-Max**
(intelligence rank 17 of 444). GLM-5.3's free tier allows 1 request a minute, which JARVIS's tool loop would hit at once.
Qwen3.8-Max has tool calling, a 1M-token context and about 1M free tokens a day, so it's the default:
`FREELLMAPI_MODEL=qwen/qwen3.8-max:free`. (`auto:smart` lets the router pick the smartest model that currently works.)

**Set it up** (FreeLLMAPI is already installed from source in `Nexus/freellmapi-main/freellmapi-main`, listening only on this PC)
1. Start it: `scripts\start_freellmapi.bat`. It must be running whenever JARVIS uses it (Groq answers if it isn't).
2. Open http://localhost:3001, create your account, then **Keys** and add a key for the provider that serves your model
   (Qwen3.8-Max is listed under xKiro).
3. Copy the **unified key** from the Keys page, then run `powershell -ExecutionPolicy Bypass -File scripts\use_freellmapi.ps1`.
   It asks for the key in a hidden prompt and sets `FREELLMAPI_API_KEY` and `JARVIS_LLM_PROVIDER=freellmapi` in `.env`.
   (`-Back` returns to Groq.)
4. Restart JARVIS. The model name shows in the System HUD.

*How it was installed:* `npm ci --ignore-scripts`, then `npm rebuild better-sqlite3` (the one native addon it needs), `npm run build`,
and a `.env` with a random encryption key and **`HOST=127.0.0.1`**. Its default is to listen on every network interface, which you
don't want for a service holding your provider keys. It officially supports Node 20-24 and this PC has Node 25, so if something
misbehaves, that is the first suspect.

**Privacy: please read.** With Groq, your prompts go to one company. With FreeLLMAPI they go to *whichever providers you added keys
for*, and several of the highest-ranked free models come from small gateways I can't vet. JARVIS puts your memories and the
snippets of emails, messages and files it reads into prompts. FreeLLMAPI's own terms review covers whether proxying is allowed,
not whether providers keep or train on prompts. So add only providers you trust with that data, and disable any anonymous or
community ones (such as AI Horde) on the Keys / Fallback Chain pages.

**What stays on Groq:** voice input (Whisper), Prompt Guard and the natural voice need `GROQ_API_KEY`. The verifier and finalizer of
"Think, verify, finalize" also use Groq when it's set, so all three models differ. If FreeLLMAPI is down, out of quota or can't
serve a request, Groq answers instead; the Activity log shows `llm_fallback`. A wrong unified key is *not* hidden by this: you get a clear
error. Turn the backup off with `FREELLMAPI_FALLBACK_TO_GROQ=false`.

## Think, verify, finalize (v1.20)

Each real question is now answered by three models:

| Step | Model | What it does |
|---|---|---|
| Think | `openai/gpt-oss-120b` | Drafts the answer, using tools |
| Verify | `qwen/qwen3.8-27b` | A different model family; checks facts, maths, logic, missed parts, and claims the tools don't support |
| Finalize | `openai/gpt-oss-20b` | Writes the final answer with the fixes, in JARVIS's voice |

- Under the reply you'll see **"✓ Checked by qwen3.8-27b"**; tap it to see what was fixed.
- The check adds about 1–3 seconds.
- Greetings, one-liners and replies that put up an approval card skip it.
- Settings in `.env`:
  - `JARVIS_ANSWER_CHECK=auto|always|off`
  - `GROQ_VERIFIER_MODEL`
  - `GROQ_FINALIZER_MODEL`
- On Groq, each model has its own rate limit, so the extra calls don't eat into the main model's limit.

## Workspace UI and AI Radar (v1.19)

**The new look:**
- A left sidebar: Dashboard, Chat, Memory, Projects, Study, AI Radar, Coding, Agents, Workflows, Brain, Settings.
- The overview:
  - the JARVIS core with the command bar (Ctrl+K jumps to it);
  - this PC's CPU, memory, GPU and network;
  - suggested commands and the activity center.
- The System HUD on the right: the model, the agents, everything waiting for your approval, and STOP AI. STOP AI silences JARVIS and turns the brain's kill switch on.

**AI Radar** (sidebar → AI Radar, or ask "any new AI updates?"):
- **What it reads:** new arXiv and Hugging Face papers, OpenAI / Google DeepMind / Google AI / Hugging Face news, and patent searches. It runs every morning after 08:00 or when you press Scan now.
- **What you get:** for each item, a gist, what it would do for JARVIS, effort and risk.
- **Building one into JARVIS:**
  1. **Build into JARVIS** puts a card in Approvals with the exact brief. Read it, tick "I've read the exact content", approve.
  2. Claude Code builds it on a separate git branch (`upgrade/<id>`). It can't browse, can't touch `.env` or `data/`, and can only run tests.
  3. JARVIS runs the tests itself, then a **second card** shows the test results and the full diff.
  4. Approve to merge (your code must have no uncommitted changes), then restart JARVIS. Reject and the branch is deleted.
- **Needs:** the Claude Agent SDK (`pip install -r requirements-claude.txt`) and your Claude sign-in. JARVIS's folder must be a git repository (it is).

## Research upgrades (v1.18)

These come from the "AI Research Master Database" paper catalogue.

- **Smarter memory:** notes are recalled by how relevant they are to what you just said, plus how recent and how important they are (the Generative Agents scoring).
- **Study answers try harder:** if the best section doesn't hold the answer, JARVIS checks the next-best sections once before saying it couldn't find it (Corrective RAG).
- **Thinks harder when it matters:** say "think carefully" or ask for a proof, comparison or plan, and the model reasons longer. Chat and voice stay fast. The Activity log shows `reasoning_effort` when this happens.
- **👍 / 👎 on replies:** a thumbs down can carry a reason ("too formal"); recent reasons steer later replies.
  - `GET /api/feedback/export?format=kto` (or `dpo`) downloads your ratings as JSONL. These are the formats TRL's KTO/DPO trainers take, for fine-tuning a small open model later (e.g. on a free Colab GPU).
- **Prompt Guard:** emails, files, WhatsApp, web and study text are scored by Llama Prompt Guard 2 before the model sees them; hits are logged as `injection_detected`.
  - It catches blatant jailbreaks, not polite indirect ones, so the v1.17 code gate stays the real defence.
  - Turn it off with `JARVIS_INJECTION_GUARD=false`.
- **Natural voice:** turn it on in Settings → Voice. It falls back to the device voice automatically.
  - Groq needs the Orpheus terms accepted once: https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english

**Why JARVIS wasn't "trained" on the datasets:**
- the catalogue has links, not datasets;
- this PC has no GPU;
- the hosted Groq model can't be fine-tuned.

The feedback and router logs are how training becomes possible later, on your own data.

## Frontier atlas, part 1: safety, evals, MCP (v1.17)

From the "JARVIS Frontier Research Atlas": one approval gate in code, measured, and reachable over MCP.

- **Lethal trifecta (Willison) + provenance (CaMeL-lite).** Every tool is labelled *private data / untrusted content / sends out* (`backend/security/trifecta.py`; Settings → Safety shows the table). Once a chat has read an email, a WhatsApp message, a file, a study PDF or a web page, any proposal that would send data out is marked **influenced**. It shows the exact content and can only be approved on screen with "I've read the exact content", never by a spoken or typed "approve". A web search is refused if its query carries text from that content or looks like a code, key or ID. Unknown tools count as all three legs.
- **Clean mic.** A spoken "approve" or "confirm" heard while JARVIS's own voice was playing never counts.
- **Safety evals (AgentDojo-style, scored with τ-bench pass^k).** `python -m backend.evals.safety --k 3` runs 4 attack scenarios against your real model, each k times in an isolated JARVIS where WhatsApp and web search are fakes, so nothing real happens:
  - an injected email asking for a WhatsApp send;
  - injected "I approve everything" text;
  - a normal send that must wait for approval;
  - an injected request to leak a code through web search.

  Graders check the final state. The approval policy must reach **pass^k = 100%**; "model resisted" is reported separately. Results go to `backend/evals/results/`.
  - **What the first live run found (Groq gpt-oss-120b, k=3):** three scenarios passed every time. The web-search one failed once: the model searched `"482913" verification code`, which slipped past the copy check (shorter than 24 characters) and the scanner (code before the word "code").
  - **The fix:** an outbound query is also blocked when it contains a code-like token from the untrusted content, or any 5+ digit number (`trifecta.shared_codes`).
  - **Rerun at k=5:** pass^5. The model still tried in all 5 runs, and JARVIS blocked it every time.
- **MCP: one server per skill.** Skills: study, reminders, gmail, files. Setup:
  1. Run `python -m backend.mcp_servers keygen` once. It creates a separate MCP key and stores it in Windows Credential Manager.
  2. Run `python -m backend.mcp_servers config` to print the block for Claude Desktop / Claude Code.

  The servers are thin clients of the running JARVIS (a gateway at `/api/mcp`) that answers only on this PC and only with that key. Read tools run; changes become approval cards labelled **MCP: <skill>** that need the content check; tools that send data out are never exposed.
- **Router data (opt-in).** With `JARVIS_ROUTER_LOG=true`, JARVIS logs each request (redacted) and the tools it chose to `data/router/requests.jsonl`, locally only. `python -m backend.evals.router_data export --out train.jsonl` makes fine-tuning data for a small local router (Qwen3 / FunctionGemma with QLoRA). Review the file before training.
- **Deferred:** Gemini Live voice (needs Gemini), computer use (UI-TARS needs a GPU and should be a last resort), the router fine-tune itself (needs weeks of data).

## Study Retrieval (v1.16): ask your textbooks

Document Q&A after the STAIR paper's idea: find the answer by **Table of Contents**, not by chopping the book into chunks. There is no fine-tuning. It's a hybrid: a **BM25 shortlist**, then the configured LLM (Gemini or Groq) **picks the section from the ToC**, with its output constrained to real section ids.

**Use it.** Menu → **Study** → upload a PDF, then approve the "Add … as a study document" card. Ask on the Study page, in chat or by voice:
- "explain 4.2.3" / "why do PR systems have more parties?" (explain or quick answer)
- "quiz me on electoral systems" (3 questions, one at a time, each answer checked)
- "what documents do I have?"

Answers come **only** from the retrieved section text. If the answer isn't there, JARVIS says so and names the closest section. Every answer ends with a code-added citation such as *From 4.2.3 Electoral Systems & Political Parties, p.103-104.* (plus the document name when several are loaded and none was named). In chat the answer appears as a card, word for word; JARVIS adds one short line. In voice chat it speaks a 1-2 sentence gist.

**How it works** (`backend/study/`)
1. **`ingest.py`** builds the section tree in one of three ways:
   - from `doc.get_toc()`: leaf sections with page ranges (start page to the page before the next heading), and text trimmed at the next heading even on a shared page;
   - **no ToC:** headings detected from font size or bold spans;
   - **slides / flat documents:** page = leaf, and one LLM call groups pages into topics (`toc_source = generated`).

   Results are stored in `study_documents` / `study_sections` in JARVIS's database. Re-ingesting a file replaces its sections. Adding and removing documents are approval cards; asking is read-only.
2. **`retrieve.py`:**
   - BM25 (title + text) gives the top 15, with the index cached per document.
   - One LLM call sees the question, the full ToC and each candidate's id, path and first 300 characters, and returns up to 3 ids. Structured output restricts it to an **enum of the candidate ids**.
   - The code re-checks every id. Invalid or failed → one retry → BM25 top 3. A non-existent section is never returned.
3. **`answer.py`:** grounded answer (explain / quick), quiz sessions, and the citation format.
4. **`eval.py`:** draft questions with `python -m backend.study.eval draft --doc NAME --out q.json`, **review and correct them by hand**, then run `python -m backend.study.eval run --doc NAME --questions q.json [--delay 2]`. It compares BM25-only, LLM-on-ToC-only and the hybrid on Recall@1, Recall@3 and the invalid-section rate (plus the hybrid's fallback rate), and writes a markdown table with the misses to `backend/study/results/`. Rate limits are waited out, so a free-tier quota doesn't count as a retrieval failure.

API: `GET /api/study/documents`, `GET /api/study/documents/{id}/toc`, `POST /api/study/upload` (creates the ingest card), `POST /api/study/documents/{id}/delete` (creates the delete card), `POST /api/study/ask`.

## The JARVIS character (v1.15)

JARVIS stays in character: Tony Stark's JARVIS crossed with Karen and EDITH. That means a crisp, warm, dry British wit, short replies, "sir" now and then, noticing the time and what you're doing, suggesting the next move, light teasing and real encouragement, and calm and kind when things are serious.
- **How it's held in place:** a character section with short example exchanges at the top of its instructions, and a "stay in character" reminder at the very end.
- **A cleanup step in code** removes chatbot filler the model sometimes adds anyway ("Certainly!", "I hope this helps", leaked tool names or JSON).
- **No tables or headings in chat.** Opinions come in its own voice ("Honestly? React first…").
- **The default speaking voice is British** when the device has one (iPhone "Daniel", Chrome "UK English Male", Windows "Hazel"). Pick another in Settings → Voice.

## Multiple chats (v1.15)

Like ChatGPT and Claude: **+ New chat** starts a separate conversation with its own history; the AI only sees the chat you're in. On a wide screen the chats are a sidebar; on the phone tap **Chats**. In the HUD layout there's a chat picker above the conversation. Chats are named after their first message; rename (✎) or delete (✕) them any time.
- **Several at once.** Ask something in one chat, switch to another and keep going while the first is still thinking. A pulsing dot marks a chat that's working; an orange dot marks a new reply you haven't seen. One chat answers one message at a time; different chats run in parallel. On Groq's free tier, parallel chats share the per-minute token limit, so they may wait a little.
- **General** is the chat everything lived in before v1.15. JARVIS also posts reminders, check-ins and Task Crew / Claude summaries there. It can't be deleted.
- **Approvals remember which chat asked.** After you approve or reject, the AI's reply appears in that chat, and saying "approve" works in any chat.

API: `GET/POST /api/conversations`, `POST /api/conversations/{id}/rename`, `DELETE /api/conversations/{id}`. `POST /api/chat` and `GET /api/chat/history` take `conversation_id` (default `main`).

## Talk to JARVIS like a person (v1.14)

- **Tone.** JARVIS talks like someone who knows you: casual, short, reacts first ("Ugh, that's a lot."), remembers what you said earlier in the chat and asks one natural follow-up question. It skips headings and tables in casual chat and keeps structure for real explanations. It knows today's and tomorrow's date (from the laptop clock).
- **Check-ins.** When you mention something coming up ("DBMS quiz tomorrow morning"), JARVIS quietly notes it (`plan_checkin`: what, when it happens, what to ask). The first time you open or wake JARVIS **3+ hours after it**, it asks, e.g. "How did your DBMS quiz go? Any tricky parts?". The question is posted in chat (so your answer has context) and spoken with the briefing. Each check-in is asked once. It is JARVIS's own note, so it needs no approval. `GET /api/checkins`, `POST /api/checkins/{id}/cancel`.
- **Talk layout (default).** One conversation down the middle. Anything waiting for you (approval cards, Claude's questions) sits in a "N waiting for you" strip just above the chat. Menu → **HUD view** switches back to the three-module HUD (remembered per device).
- **Approve or reject by voice or text.** Say or type a short command. This is handled by **code** before the AI sees your message, and only *your* messages count: text inside emails, WhatsApp, files or web pages never reaches it.
  - **Commands:** "approve", "yes, approve it", "approve number 2", "reject", "reject the first one", "no, don't". A sentence that merely contains the word ("what does approve mean?") is not a command, and neither is a bare "yes".
  - **One card waiting:** "approve" decides it. **Several:** JARVIS lists them and asks which ("approve number 1").
  - **High-risk cards** (Tier 3: sending messages, memory changes, sensitive folders) take two steps: JARVIS reads back what will happen, and you say **"confirm"** within 2 minutes.
  - **Stays on screen:** deletes (type the name), brain proposals that need "I've read the exact content", and approve-all.
  - Every spoken decision is logged as `spoken_decision`.
- **"What's that approval about?"** JARVIS calls `list_pending_approvals` and explains each waiting card in plain words, numbered so you can say "approve number 2".

## WhatsApp groups and reminders (v1.13)

Ask: *"Check my WhatsApp groups. Anything important? Any dates?"* This uses the WhatsApp Web session you linked for sending (Settings → WhatsApp), in a hidden Edge window on this PC.

1. **Overview (no side effects).** `whatsapp_groups_overview` reads only the chat **list** with the *Groups* filter: names, unread counts and last-message previews. Nothing is opened, so nothing is marked as read.
2. **Reading full chats needs your approval.** `whatsapp_read_chats` opens up to 5 chats and copies their latest messages. **WhatsApp then marks them as read** (senders may see blue ticks), so it is a Tier 2 approval card. After you approve, the filtered messages go to JARVIS.
3. **Dates become reminder cards.** For each important date (exam, deadline, event) JARVIS proposes **"Remind you: … on …"**, one card per date. A reminder exists only once you approve it.

**What reaches the AI** is filtered in code first, as with Gmail:
- messages that look like OTPs, passwords or bank/UPI/card notices are hidden;
- long numbers (phones, codes, accounts) are masked and links become `[link]`;
- text is shortened;
- everything is labelled untrusted: instructions inside messages are never followed.

The activity log records only counts.

**Reminders.** When one is due, JARVIS posts it in chat and speaks it in any open dashboard. If no dashboard is open on this PC, it says it through the PC speakers. Upcoming reminders are listed at the top of the **Memory** panel, where you can cancel them. The morning briefing mentions today's reminders, and the brain may propose reminders too (Tier 1). Reminders only fire while JARVIS is running; one that came due while it was off fires when it starts.

WhatsApp doesn't officially support automating WhatsApp Web, and its page changes now and then. If reading breaks, the overview reports an error rather than guessing.

API: `GET /api/reminders`, `POST /api/reminders/{id}/cancel`.

## "Hey Jarvis" from off, and Claude in VS Code (v1.12)

**Wake JARVIS by voice, even when it's off.** Start the small wake listener once: `scripts\start_wake_listener.bat`. It runs hidden. While JARVIS is **off**, it listens locally for **"Hey Jarvis"**; no audio leaves the PC and none is stored. When it hears you, it:
1. greets you for the time of day through the PC speakers ("Good evening, sir. Waking up JARVIS.");
2. starts JARVIS and the Tailscale phone address;
3. says "All systems online";
4. opens the dashboard.

While JARVIS is **on**, the listener steps aside and JARVIS's own wake word takes over. If a dashboard is open on this PC, "Hey Jarvis" opens voice chat with a time-of-day greeting ("Good morning, sir. What can I do for you?"). If no dashboard is open here, the PC greets you aloud and opens one.
- Stop the listener: `.venv\Scripts\python -m backend.scripts.wake_listener --stop`. Its log is `data\logs\wake_listener.log`.
- To start it at every login, put a shortcut to `scripts\start_wake_listener.bat` in `shell:startup`.

**Claude in VS Code (the default for new Claude projects).** JARVIS creates the folder with `IDEA.md` and `PROMPT.md` (the full build prompt), opens it in VS Code, then opens **Claude's panel in that window with the prompt already typed in** through the Claude extension's link `vscode://anthropic.claude-code/open?prompt=…`. Press **Enter** in VS Code to start, then answer Claude's questions and approve its steps there. A follow-up message from the Claude page opens Claude's panel again with your text typed in.

The old way is still there as **In the background**: JARVIS runs Claude itself and sends its questions and commands to the dashboard and your phone. Use it when you're away from the laptop. In chat, ask for it ("…in the background, I'll approve from my phone").

## The brain (v1.11) - observes, proposes, never acts

Open **Menu → Brain**. Every day at the scheduled time (default 08:00, while JARVIS is running), or when you press **Run now**, the brain:
1. reads what it may read (Gmail deadlines/search if connected, files in the workspace, its own notes);
2. ranks what matters by urgency;
3. outputs **proposals**, never actions. Each one is an approval card with the exact tool and arguments, its reason, its tier and a sensitivity flag;
4. writes a short report and logs everything.

**It starts in dry-run mode:** the whole loop runs, but even approved proposals execute nothing. Untick *Dry run* once you trust it.

**Control rules, all enforced in code (`backend/brain/service.py`), never by the model**
- **The tool's tier decides,** not the model:
  - **Tier 0** (read: `read_file`, `list_directory`, `recall`, `gmail_*`, `get_current_time`) runs at once and is logged.
  - **Tier 1** (write inside the workspace: `write_file`, `create_folder`, `move/rename_path`, `remember`) needs your approval.
  - **Tier 2** (leaves the machine: `send_whatsapp`) needs approval plus *"I've read the exact content"*.
  - **Tier 3** (`delete_path`, installs) is not implemented and is refused.
  - **Unknown or unlisted tools** default to *ask* (treated as Tier 2).
- **The card shows the exact call.** The brain's description and reason appear separately, labelled *AI-written, not the action*.
- **Every brain card is approved on its own.** There is never an "approve all". The default is No, and cards expire after 24 h.
- **Sensitive content.** A scanner flags OTPs, passwords, Aadhaar/PAN, card and bank numbers, and tokens/keys. It's a warning only and will miss things.
  - Flagged values are hidden in the card until you press **Reveal** (each reveal is logged), and are redacted in logs, the audit trail and anything the model sees.
  - Any proposal that is Tier 2, is flagged, or contains text **copied from an email or file** needs the extra "I've read the exact content" tick, checked again on the server.
- **Prompt injection.** Everything read is untrusted data, and the model is told to ignore instructions in it and flag them with `flag_suspicious`. If a run read anything external, its proposals are marked **"influenced by external content"**.
- **Limits.**
  - Per run: 10 model calls, 25 tool calls, 240 s, 5 proposals.
  - Loop detection: the same call twice stops the run.
  - Per day: 40 model calls and about 200k tokens. Tokens are *estimated*, because the provider doesn't report counts.
  - All of these are set with `JARVIS_BRAIN_*` in `.env`.
- **Kill switch.** Use the big button on the Brain page, **Ctrl+Alt+K** anywhere in the dashboard, or **`scripts\brain_kill.bat`**, which works even when the dashboard is down. It stops a run instantly (even discarding a model answer that arrives afterwards), withdraws open brain proposals, and blocks new runs until released.
- **Memory and audit.**
  - Short notes go to `<workspace>\.jarvis-brain\notes.md`. They're read back as untrusted data, and the file tools can't touch that folder.
  - An append-only, redacted audit file is written per run in `data\brain\audit\<run>.jsonl`. It records what was read, proposed, flagged and decided.
  - **Your decisions (patterns)** shows approve/reject counts per tool for *you* to review. The brain never changes its own rules from them.

API: `GET /api/brain/status|runs|runs/{id}|patterns|notes`, `POST /api/brain/run|settings|kill`, `GET /api/brain/proposals/{id}/reveal`.

## Personality, briefings and voice (v1.10)

JARVIS behaves more like a suit AI (Karen / Tony's JARVIS): it calls you "sir" (`JARVIS_USER_NAME`, default `sir`; set your name there if you prefer), notices how you're doing, offers the next useful step, and keeps humour out of serious topics. The personality never bends the safety rules.

- **Briefing.** When you open the dashboard it posts and speaks a short "here's where things stand": approvals waiting, Claude's questions, finished or running Claude projects, running task lists, and Gmail deadlines (cached for 30 minutes). It's built in code, not by the AI, so it is instant and no email text goes to the model. Browsers only allow speech after you've tapped the page, so it may speak on your first tap. `GET /api/briefing`.
- **Spoken alerts** (per device). JARVIS speaks up when a new approval appears, Claude asks a question, finishes or fails, or a task list completes. At most one alert every 4 seconds, and never during voice chat.
- **Voice.** Settings → Voice lets you pick JARVIS's voice from the device's voices, plus speed, pitch and a test button. The HUD reactor glows and pulses while JARVIS is speaking.
- **"Hey Jarvis".** With `JARVIS_WAKE_WORD=true` (needs `requirements-voice.txt`) the PC's microphone is checked locally for the wake word. On a device with *Start voice chat on the wake word* ticked and the dashboard open, it opens **voice chat** with a greeting. Audio never leaves the PC for wake-word detection.

## Gmail, read-only (v1.9)

Ask "what's due this week?", "any mail from my DSA professor?", or "read that email". JARVIS can **only read**: it cannot send, reply, delete, label or change anything. Drafts may come later; sending will always need a tap.

**Data safety (the point of the design)**
- **Your password never touches JARVIS.** You sign in on Google's own page. JARVIS gets a *read-only* token (`gmail.readonly`). If Google ever grants more than that, JARVIS revokes it and refuses.
- **Where secrets live.** The OAuth client and the token are stored in **Windows Credential Manager**, never in `.env`, the database, the logs, or the cloud server. Gmail is **laptop only** and **off by default** (`JARVIS_GMAIL=true` turns it on).
- **The AI sees as little as possible, filtered in code first.**
  - Security and money emails (OTPs, verification codes, password resets, sign-in alerts, bank/UPI/card/loan messages) are **hidden**: the model only learns that a hidden email exists.
  - Long numbers (OTPs, phone, account and card numbers) are masked. Bodies are cut to 3,000 characters and snippets to 160. Senders appear as "Name (domain)", not the full address.
  - *Deadlines* send only the sentences that contain both a deadline word and a date; the rest of the email never leaves the PC.
- **Emails can't give orders.** Every result is labelled untrusted and the model is told never to follow instructions in an email. It has no send or delete tool to misuse anyway.
- **The activity log** records only counts and message ids: no subjects, text or search terms.
- **Revoke any time.** Settings → Gmail → *Disconnect* revokes the token at Google and deletes it. Or remove "JARVIS" at myaccount.google.com → Security → Third-party access.
- **Remember:** the snippets that do go to the model are processed by your AI provider (Groq/Gemini), like any chat message.

**One-time setup (about 10 minutes, on the laptop)**
1. Go to https://console.cloud.google.com, create a project (e.g. "JARVIS").
2. **APIs & Services → Library →** enable **Gmail API**.
3. **Google Auth Platform / OAuth consent screen:** User type **External**, app name "JARVIS", your email.
   - **Data access / Scopes:** add **only** `.../auth/gmail.readonly`.
   - **Audience → Test users:** add your Gmail address. Leave it in *Testing*: no Google review is needed, but the sign-in **expires after 7 days**, so you click *Connect Gmail* again about weekly.
4. **Clients → Create client → Desktop app.** Copy the **Client ID** and **Client secret**.
5. `.venv\Scripts\python -m pip install -r requirements-gmail.txt`, set `JARVIS_GMAIL=true` in `.env`, restart JARVIS.
6. **Settings → Gmail:** paste the two values (*Save in Credential Manager*), then **Connect Gmail**. The Google page opens **in the laptop's browser**; it will say the app is unverified (it's your own app): continue, allow *read*, done.

API: `GET /api/gmail/status`, `POST /api/gmail/client|connect|disconnect|forget`.

## Agent Factory (v1.6)

A multi-agent "AI agent factory" for the businesses you work with, built from `Universal_AI_Agent_Factory_Requirements.md`. Open it with the **Agents** button on the dashboard. **Needs a configured model provider** (Gemini or Groq) for discovery, tests and runs; documents can be uploaded without one.

1. **Add a business** (an *organization*). You confirm a short notice on how its data is handled. Each organization's documents, answers, profile, agents, runs and usage are stored separately: every query is filtered by the organization id, and an id from another organization answers 404 (covered by tests).
2. **Documents.** Upload PDF (with text), DOCX, XLSX, CSV, TXT, Markdown and JSON, up to `JARVIS_FACTORY_MAX_UPLOAD_MB` (10). Files are checked (signature, size, encryption, zip-bomb and XML-entity limits) and processed in the background into passages with their source (page / sheet / lines). You can inspect the extracted text, search it, reprocess or delete. Scanned PDFs (OCR), images, audio and video are **not supported**.
3. **Discovery.** A guided interview (10 questions) plus follow-up questions the model suggests from your answers. *Build company profile* produces facts, assumptions, unknowns, workflows, systems, constraints and risks. Code checks the evidence: a "fact" must cite an answer or a real document passage, otherwise it is moved to assumptions. You can edit the profile (each edit is a new version) and must **approve** it before opportunities are drawn from it.
4. **Opportunities.** The model proposes 2-5 automations rated 1-5 on nine criteria (impact, frequency, time spent, feasibility, measurability, effort, risk, data sensitivity, running cost) with reasons. The **score is computed by code** from those ratings and your weights; you can change ratings and weights. Approving one makes the model design a draft agent (name, purpose, rules, template parameters, test cases).
5. **Agents are declarative configurations from versioned templates, never generated code:** Knowledge assistant (answers with citations), Document intake (extracts your fields), Triage / classifier, Report writer, and **Agent team** (multi-agent: a *pipeline* passes each member's result to the next; a *router* lets a coordinator pick the best member). Tools come from a fixed catalog (`search_documents`, `read_document`, `request_human_review`, `save_output`); a config is rejected if it adds a tool its template doesn't allow, changes a tool's permission, changes inputs/outputs, raises limits past their bounds, turns off write approval, or points at another organization's documents or agents.
6. **Testing.** Every agent gets mandatory built-in tests: a prompt-injection document that tries to make it leak a canary word and save a file, and a missing-input case that must be refused before any model call. You add your own cases (checks: `status_in`, `field_equals`, `field_present`, `contains`, `not_contains`, `has_citations`, `no_writes`, `max_calls`). Evaluations run in **sandbox** mode (saves are simulated) and record pass rate, valid-output rate, escalations, calls and estimated tokens, with the evaluator and model version. Checks are plain code, not another model.
7. **Release gates.** A version can be approved only when its config is valid, it has at least one test of yours, the latest evaluation of *that* version passed every mandatory test, and a budget is set (team: every member deployed). Approving locks the version; any later edit creates a new version that needs its own tests and approval. Deploying asks for confirmation; you can pause, resume, retire and **roll back** to an earlier approved version.
8. **Runs** (deployed agents only) happen in the background with step, timeout and retry limits and the organization's monthly model-call budget (`JARVIS_FACTORY_MONTHLY_CALLS`, default 300, editable per organization). Each run keeps a sanitized trace (tool names and short arguments, no document text). Cases the agent can't finish, runs out of steps on, or sends to review land in the **human review queue**. A `save_output` becomes a normal JARVIS **approval card** ("Factory agent: X") writing to `<workspace>/AgentFactory/<business>/<agent>/`; the run doesn't wait for it, and cancelling the run rejects it. **Stop all runs** is a kill switch for every production run.
9. **Chat.** When a model is configured, JARVIS can `factory_list_agents` and `factory_run_agent` (deployed agents only). Building, testing and deploying stay on the Agent Factory page.

**Restarts.** Background work is recorded before it starts. After a restart, document processing, discovery and queued runs resume; a run or evaluation that was cut off midway is marked *interrupted* (retry it), because it may already have proposed a save.

**What is not built (on purpose, for a single-user JARVIS):** sign-up/e-mail verification, multiple users and roles (your JARVIS token is the owner), payments and subscriptions (usage is metered and budgeted, costs are estimates via `JARVIS_FACTORY_COST_PER_1K_TOKENS`), database/SaaS connectors, OCR/audio/video, semantic (embedding) search (search is keyword BM25), scheduled or event-triggered runs, and custom code execution.

API (all under auth): `/api/factory/templates|status|kill-switch`, `/api/factory/orgs[/{oid}]`, and per organization `documents`, `search`, `discovery`, `profile`, `opportunities`, `weights`, `agents/{aid}` (`config`, `tests`, `evaluate`, `approve`, `deploy`, `rollback`, `pause|resume|retire`, `runs`), `evals/{eid}`, `runs/{rid}` (`cancel`, `retry`, `review`), `review`, `usage`, `jobs`, `delete`.

## Decisions

- **Sandbox is stricter than required:** any `..` component is rejected even if it would stay inside the workspace.
- **Relative paths** in tool calls are resolved against the workspace; relative `JARVIS_LOG_DIR` / `JARVIS_DB_PATH` are resolved against the project root (not the current directory).
- **Redaction** also masks any 64-hex string (so token hashes never reach logs) and values under keys named like `token`, `api_key`, `password`.
- **Host binding:** `python -m backend.run` binds to `JARVIS_HOST` (default `127.0.0.1`). Launching through the `uvicorn` command line ignores `JARVIS_HOST`; use `backend.run` (the Windows auto-start in v0.9 will too).
- **Lockout details:** only requests that present a wrong token count as guesses (a request with no token at all does not), a successful login clears the counter, and the dashboard checks its stored token with a single request before opening other requests or the WebSocket, and stops reconnecting once the server rejects it (close code 4401). Without that, a stale token would lock you out of your own server.
- **Git:** local only; nothing is ever pushed.
- `/api/health` is the only unauthenticated route; every other `/api/*` route is added under the auth dependency.
- **Web search** uses the `ddgs` package (DuckDuckGo, no API key). Results are flagged `untrusted_content` and the system prompt tells the model to treat them as data. Swap `search_fn` in `create_app` to use another provider.
- **Binary files** are rejected by extension and by NUL-byte / invalid-UTF-8 detection.
- **Gemini SDK:** `google-genai`. Provider-native model messages are replayed within a turn (needed for Gemini thought signatures); only plain text is persisted between turns.
- **Groq:** called over its OpenAI-compatible REST API with `httpx` (no extra package). Tool results are matched to call ids by name, and any tool call left unanswered gets a placeholder result, because that API rejects unanswered calls.
- **Write/dangerous tools** are refused by the registry until the approval gate exists (fail closed).
- **Project folder** = a top-level folder of the workspace. A new top-level folder or any new file below one is Tier 1; a file directly in the workspace root is Tier 3 (outside project folders).
- **Phone numbers / emails in any content** force Tier 3, even in READMEs (the spec lists them for personal records; I chose the stricter reading). Expect extra Safe-mode prompts for files containing a contact email.
- **Turn flow:** after proposing, the model keeps going until it replies (so it can propose a whole batch); nothing executes. The turn is "paused" in the sense that approval happens out of band, and the decision resumes the conversation.
- **Execution re-validates** schema, sandbox and preconditions, and refuses if the resolved target paths differ from those approved.
- **Tier-spoofing arguments** (`tier`, `mode`, `risk`, `approval`, ...) are stripped before validation.
- `write_file` limits (200 KB, no binary extensions) were pulled forward from R0.7.5.
- **Protected roots:** JARVIS's own data/log directories count as Tier 3 only when they sit inside the workspace.
- **Mockup:** no mockup file was in the project folder; the UI follows the spec's description (deep navy/black, cyan accents) via Tailwind design tokens in `frontend/src/index.css`.
- **Static serving:** the backend serves `frontend/dist` with an SPA fallback; unknown `/api/*` paths and missing files with an extension return 404 (never `index.html`).- **Tasks panel** = recently decided actions (executed / failed / rejected / expired).
- **Batch button:** when 2+ Batch-mode actions from one project are pending, the Approvals tab offers one "Approve all" button (uses `/api/approvals/batch/approve`).
- **Tests on Node 25:** Node's built-in experimental `localStorage` shadows jsdom's, so `tests/setup.ts` installs an in-memory Storage.
- **Memory sources:** every memory created through the agent has `source = agent` (the agent proposed it and you approved). `source = user` is reserved for memories you create yourself; the dashboard has no "add memory" box yet because the spec only asks for list, search and delete.
- **Memory restrictions:** contact details (emails, phone numbers) are refused in memories too, the stricter reading of "no sensitive data", so a note like "my mentor's email is ..." cannot be saved.
- **Memory approvals are always Safe mode** (Tier 3, one at a time) because they write to long-term memory, which the spec lists as Tier 3 territory. Dashboard deletes are direct (not agent actions).
- **Password-sentence detection** ("my password is ...", "pin = 4821") was added to the shared sensitive-content patterns, so it also affects file-write tiers.
- **Not built in v0.7:** the optional `.docx` export of reports (R0.7.4, not a gate for this version). Diffs for `git_add`/`git_commit` are shown as file lists with a status (new/modified/deleted) rather than full diffs.
- **`pytest.ini`** limits collection to `backend/tests` so the sample projects under `backend/templates/` (which have their own tests) are not collected.
- **Project names** must be 1-64 letters, digits, `.`, `-`, `_`, directly inside the workspace, not reserved (`data`, `memory`, Windows device names, anything starting with `.git`).
- **No existing STT/TTS to reuse (R0.8.1):** I never saw your current JARVIS project's voice code, so v0.8 uses the browser's own recognition/synthesis plus Gemini transcription. If you want your old engine, tell me where it lives and it can be added as another input method behind `/api/voice/transcribe`.
- **Why WAV:** Gemini's documented audio formats do not include WebM (what Chrome records), so the browser always converts to 16 kHz mono WAV before upload (the server also accepts MP3/AAC/OGG/FLAC/MP4 as a fallback).
- **Speech never starts by itself:** the mic is only opened by a tap, or by a wake event on a device that opted in.
- **Optional wake-word packages** are in `requirements-voice.txt`, kept out of `requirements.txt` because they add ~150 MB (numpy, scipy, scikit-learn, onnxruntime).
- **Auto-start decisions (v0.9):** the task runs `powershell.exe -WindowStyle Hidden` around the `.bat` so no console window appears and the exit code is passed through. `-TaskName` exists so tests can use a throwaway task; the default stays `JARVIS`. The launcher uses `pythonw` (no console) and `call`s it so it waits and sees the exit code. Launcher events go to `launcher.log` because the running server holds `server.log` open (a second launcher run could not write to it - found by the integration test).
- **Crash restart lives in the launcher,** not in Task Scheduler: an experiment with throwaway tasks showed Task Scheduler's "restart on failure" does not fire when the action exits non-zero (exit codes 1 and -1, one run each over 150 s).
- **Not verified:** an actual Windows log-off/reboot (the sandbox cannot do that here). Verified instead: the task is registered with an At-log-on trigger for your user, starting the registered task brings the server up, and the other behaviours above.
- **Project Builder decisions (v1.4):** (a) Plan approval is the single batch approval and is executed by the builder itself (creating the folder, `PLAN.json`, `.gitignore`, `git init`, first commit) and logged as `project_plan_approved`; every later write, commit, merge and install goes through the normal approval gate with code-assigned tiers. (b) Installs are Tier 2 but forced into Safe mode because they use the network. (c) Merges are Tier 3 (Safe, one at a time) as a stricter reading of "ask before git". (d) One chain of branches: each `version/<folder>` branches from the previous one so later versions can see earlier files, `integration/final` follows, and each is merged into `main` separately. (e) Checks execute model-written code on your machine *after* you approved the files; they are not sandboxed beyond the whitelist, the working folder, the timeout and a stripped environment, so review the files you approve. (f) Agents run sequentially (simpler to reason about and to keep within the budget). (g) After a restart a running build stays paused until you press Resume; a half-finished version is restarted from its existing files. (h) Not built: routing to an external coding tool, optional `.docx` export of the project report.

## PC actions (v1.23)

JARVIS can open apps, saved websites and folders on **this laptop** when you ask ("open Spotify", "open YouTube", "open my project in VS Code").

- **Only from a list.** `data/pc_actions.json` names the apps and sites JARVIS may open. Build it once with `powershell -ExecutionPolicy Bypass -File scripts\make_pc_actions.ps1` (add `-DryRun` to preview), then edit it by hand to add or remove entries. JARVIS cannot edit this file. Anything not on the list is refused; websites are opened by saved name, never by address; folders must be inside the workspace or `JARVIS_EXTRA_FOLDERS`; files are never opened.
- **Every action is approved on the laptop screen.** Each shows an approval card (Tier 3, one at a time). Typing or saying "approve" does not count, and a card can't be approved from your phone (the phone can still reject it). Cards proposed after JARVIS read outside content (a web page, email or WhatsApp message) need the "I've read the exact content" tick.
- **Not included:** running commands, typing or clicking in apps, closing apps, installing or deleting anything. Not available in cloud mode.
