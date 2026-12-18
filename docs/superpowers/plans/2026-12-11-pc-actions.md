# PC Actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (the owner asked for no subagents on this project). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** JARVIS can open listed apps, saved websites and allowed folders on the laptop, each action approved on the laptop screen, and chat runs on the Gemini API.

**Architecture:** Three write tools plus one read tool in a new `tools/pc_actions.py`. The model passes a name; code looks it up in an owner-edited `data/pc_actions.json` and launches it without a shell. Policy marks them Tier 3 (one approval each). The approvals route and spoken-approval parser refuse to approve them from anything but the laptop screen.

**Tech Stack:** Python 3.12, FastAPI, pytest (existing). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-11-pc-actions-design.md`

## Global Constraints

- Every action: approval card, on-screen button, laptop only. No batch, no spoken approval.
- No shell: launch with `os.startfile(...)` or `subprocess.Popen([...], shell=False)`.
- Anything not in the lists is refused. No arguments to apps. No admin rights.
- Starter apps: Chrome, Brave, VS Code, Antigravity, Spotify, WhatsApp, Notepad, Calculator, File Explorer, Word, Excel, PowerPoint. Starter sites: YouTube, Gmail, GitHub. No terminals.
- `open_website` is labelled outbound in `security/trifecta.py`. All four tools must have labels (`test_every_tool_has_trifecta_labels`).
- Not registered when `settings.is_cloud`.
- Never print or log the Gemini key. The owner edits `.env` themselves.

## Review Focus

- Names with different case or extra spaces ("  SPOTIFY ") resolve the same as the listed name.
- Config file missing or malformed: tools return a clear "not set up" error, JARVIS still starts.
- A listed app whose file no longer exists: clear error, nothing launched.
- Folder arguments with `..`, a drive root, UNC path, or a file instead of a folder are refused.
- An approval arriving through the tailnet (`X-Forwarded-For` = a non-loopback address) is refused with 403, but rejecting still works.
- "approve" typed or spoken in chat never approves these cards.

## File Structure

- Create `backend/tools/pc_actions.py`: config loading, the four tools, `LOCAL_ONLY_TOOLS`.
- Create `backend/tests/test_pc_actions.py`: all tests for this feature.
- Create `scripts/make_pc_actions.ps1`: writes `data/pc_actions.json` from installed apps.
- Modify `backend/tools/registry.py`: `ToolContext.pc_actions_file`, `build_default_registry(..., pc_actions=False)`.
- Modify `backend/api/main.py`: set `pc_actions_file`, pass `pc_actions=True` outside cloud mode.
- Modify `backend/security/policy.py`, `backend/security/trifecta.py`, `backend/api/routes/approvals.py`, `backend/core/spoken_approval.py`.
- Modify `README.md`: short "PC actions" section.

---

### Task 1: Switch chat to the Gemini API

No code. `JARVIS_LLM_PROVIDER=gemini` is already supported (`core/llm.py` `GeminiClient`); it needs `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env`.

**Files:** Modify `.env` (by the owner, for the key); run `scripts/use_local_brain.ps1 -Back gemini`.

- [ ] **Step 1:** The owner creates a key at Google AI Studio and adds `GEMINI_API_KEY=...` and `GEMINI_MODEL=<model>` to `.env` themselves. Check the current model names in Google's docs and pick a fast one that supports tool calls.
- [ ] **Step 2:** Run `powershell -ExecutionPolicy Bypass -File scripts\use_local_brain.ps1 -Back gemini`. Expected: `Updated ... JARVIS_LLM_PROVIDER=gemini`.
- [ ] **Step 3:** Restart the server. Run `curl http://127.0.0.1:5000/api/health` (expect 200), then in the dashboard ask "what time is it?" (expect a normal reply that used `get_current_time`) and confirm the model row in the status card says Gemini.
- [ ] **Step 4:** Run `.venv\Scripts\python -m pytest backend/tests/test_llm.py backend/tests/test_config.py -q`. Expected: pass.

Caveat to tell the owner: chat text, and anything JARVIS reads from files or messages for chat, goes to Google. Check Google's current terms for whether free-tier data is used for training.

### Task 2: PC action tools

**Files:**
- Create: `backend/tools/pc_actions.py`
- Modify: `backend/tools/registry.py` (add `pc_actions_file: Path | None = None` to `ToolContext`)
- Test: `backend/tests/test_pc_actions.py`

**Interfaces:**
- Produces: `LOCAL_ONLY_TOOLS: frozenset[str] = {"open_app", "open_website", "open_folder"}`; `make_tools() -> list[Tool]` returning `list_pc_actions` (read), `open_app(app: str)`, `open_website(site: str)`, `open_folder(folder: str, in_editor: bool = False)` (write, ops `"open_app"`, `"open_website"`, `"open_folder"`); module functions `_startfile(target: str) -> None` and `_spawn(args: list[str]) -> None` that tests monkeypatch.
- Config shape: `{"apps": {"<name>": {"exe": "C:\\...\\x.exe"} | {"appid": "<Start menu AppID>"}}, "sites": {"<name>": "https://..."}}`. Names are compared with `.strip().casefold()`. Sites must be `https://`. `exe` must be absolute, end in `.exe`, and exist at launch time.

- [ ] **Step 1: Write failing tests** in `test_pc_actions.py`, using a `ctx` fixture with `pc_actions_file` pointing at a temp JSON, and monkeypatching `_startfile`/`_spawn` to record calls:
  - `test_list_shows_names_only` (names of apps and sites, no paths or URLs)
  - `test_open_app_launches_listed_app_case_insensitively` (`"  SpOtIfY "` calls `_startfile` or `_spawn` once; `exe` entries use `_spawn([exe])`, `appid` entries use `_startfile("shell:AppsFolder\\<appid>")`)
  - `test_unlisted_app_is_refused_and_nothing_launches` (`"cmd"`, `"powershell"`, `"C:\\Windows\\System32\\cmd.exe"`)
  - `test_open_website_only_saved_names` (`"youtube"` opens the saved URL; `"https://evil.example"` is refused)
  - `test_open_folder_allows_workspace_and_extra_roots_only` (workspace subfolder OK; `..\\..`, `C:\\`, a file, a UNC path refused)
  - `test_open_folder_in_editor_needs_vs_code_entry`
  - `test_missing_or_malformed_config_gives_not_set_up_error` (also: JARVIS starts)
  - `test_missing_exe_gives_clear_error_and_no_launch`
  - `test_prepare_has_no_side_effects` (calling `registry.prepare` never launches)
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest backend/tests/test_pc_actions.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `backend/tools/pc_actions.py` with the interfaces above. `prepare` validates and builds a `Prepared` (`paths=[]` for apps/sites, `[str(folder)]` for folders, summary like `Open Spotify`, `Open YouTube in your browser`, `Open folder X in File Explorer`); the handler launches. Because `run_approved` re-runs `prepare`, a config change between proposal and approval is re-checked. Use `ctx.path()` for folder checks. Add the `ToolContext` field.
- [ ] **Step 4:** Re-run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat: PC action tools (open app, site, folder)`, if the owner has asked for commits.

### Task 3: Policy, labels and registry wiring

**Files:** Modify `security/policy.py`, `security/trifecta.py`, `tools/registry.py`, `api/main.py`; test in `test_pc_actions.py`.

**Interfaces:** Consumes `make_tools()` and the `ToolContext` field from Task 2. Produces `build_default_registry(..., pc_actions: bool = False)`.

- [ ] **Step 1: Write failing tests:**
  - `test_pc_ops_are_tier_3_safe_mode` (`policy.classify` on each op returns `tier == 3`, `mode == "safe"`)
  - `test_pc_tools_have_trifecta_labels` (`open_website` has `outbound`; others unlabelled-free; `test_every_tool_has_trifecta_labels` keeps passing)
  - `test_default_registry_excludes_pc_tools_unless_asked` and `test_cloud_mode_has_no_pc_tools`
  - `test_open_website_after_reading_untrusted_content_is_influenced` (same pattern as `test_trifecta.py`)
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** In `policy.py` add `PC_OPS = ('open_app', 'open_website', 'open_folder')`; in `classify`, treat them like `MESSAGE_OPS` (`bump(3, "opens something on this PC")`, skip the "no target path" rule and the per-path loop). Add labels in `trifecta.py`. In `registry.py` register `pc_actions.make_tools()` when `pc_actions=True`. In `main.py` set `pc_actions_file=settings.jarvis_db_path.parent / "pc_actions.json"` on `ToolContext` and pass `pc_actions=True` in the non-cloud branch only.
- [ ] **Step 4:** Run `.venv\Scripts\python -m pytest backend/tests -q -x`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: classify and label PC actions`.

### Task 4: On-screen, laptop-only approval

**Files:** Modify `api/routes/approvals.py`, `core/spoken_approval.py`; tests in `test_pc_actions.py`.

**Interfaces:** Consumes `LOCAL_ONLY_TOOLS`; uses `is_loopback` and `client_ip` from `api/security.py`.

- [ ] **Step 1: Write failing tests** (use `TestClient`, a scripted `FakeLLM` that proposes `open_app`, patched launcher):
  - `test_approve_from_tailnet_address_is_refused_403` (request with `X-Forwarded-For: 100.64.0.5`, peer loopback; card stays pending; nothing launches)
  - `test_approve_from_laptop_launches_once`
  - `test_reject_from_tailnet_address_still_works`
  - `test_batch_endpoint_refuses_pc_actions`
  - `test_typed_or_spoken_approve_does_not_approve_pc_action` (reply says to approve on screen; card stays pending)
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** In the approve route, before calling the service, look up the card's tool; if it is in `LOCAL_ONLY_TOOLS` and `not is_loopback(client_ip(request.client.host, request.headers.get("x-forwarded-for")))`, log `approval_refused` and raise `HTTPException(403, "This one can only be approved on the laptop itself.")`. In `spoken_approval.py`, in the approve branch (next to the `requires_confirmation` check), reply that it has to be approved on screen when `a["tool"]` is in `LOCAL_ONLY_TOOLS`.
- [ ] **Step 4:** Run the full suite. Expected: pass.
- [ ] **Step 5:** Commit `feat: PC actions are approved on the laptop screen only`.

### Task 5: Starter config, docs and live check

**Files:** Create `scripts/make_pc_actions.ps1`; modify `README.md`.

- [ ] **Step 1:** Write `make_pc_actions.ps1`: uses `Get-StartApps` to find the starter app names, writes `data\pc_actions.json` (apps by `appid`, VS Code and Chrome/Brave also with `exe` if found; the three starter sites), refuses to overwrite an existing file unless `-Force`, prints which names were found and which were not.
- [ ] **Step 2:** Run it. Expected: file created; the report lists any starter app not installed.
- [ ] **Step 3:** Add a short "PC actions" section to the README: the lists file, the approval rule, how to add an app.
- [ ] **Step 4:** Restart JARVIS and try in the dashboard: "open Calculator", approve on screen (Calculator opens); "open Spotify"; "open YouTube"; "open my workspace folder"; "open cmd" (refused). Then, from the phone address if available, confirm approval is refused.
- [ ] **Step 5:** Run the full suite once more. Commit `docs: PC actions`.

## Self-review

- Spec coverage: tools (Task 2), lists file (Tasks 2 and 5), Tier 3 and laptop-only and no spoken approval (Tasks 3 and 4), trifecta (Task 3), not in cloud (Task 3), logging (existing approval logs cover propose, approve, run), tests (all tasks), Gemini switch (Task 1).
- My calls beyond the spec: a read tool `list_pc_actions` so the model knows the names; rejecting works from anywhere; commits only if you ask.
