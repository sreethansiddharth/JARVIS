# JARVIS

Personal agent, built per `../JARVIS_BUILD_SPEC.md`. **Current version: v0.3 (Approval gate + write tools)** - the agent can *propose* changes; nothing changes until you approve.

## Run (Windows, Python 3.12)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env          # then edit JARVIS_WORKSPACE
.venv\Scripts\python -m backend.scripts.make_token   # prints your token ONCE, stores only its hash in .env
.venv\Scripts\python -m uvicorn backend.api.main:app --port 5000
```

Check it:

```powershell
curl http://127.0.0.1:5000/api/health                                   # 200, no token
curl http://127.0.0.1:5000/api/activity                                 # 401
curl -H "Authorization: Bearer <your token>" http://127.0.0.1:5000/api/activity   # 200
```

Run the tests: `.venv\Scripts\python -m pytest`

## Chat (v0.2)

Set `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env` and restart. Without them `/api/chat` returns 503 with instructions.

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

## Layout (v0.1 - v0.3)

- `backend/security/policy.py` - tiers, modes, sensitive-content patterns
- `backend/core/approvals.py` - pending queue, approve/reject/batch, expiry
- `backend/tools/file_writes.py` - write tools (`prepare_*` builds summary/preview with no side effects, `do_*` executes)

- `backend/core/agent.py`, `llm.py` - agent loop and Gemini wrapper (`LLMClient` interface, faked in tests)
- `backend/tools/` - `registry.py` (schema validation, risk levels; non-`read` tools are refused until v0.3), `files.py`, `system.py`, `web.py`
- `backend/api/routes/chat.py`

- `backend/core/config.py` - `.env` settings; refuses to start without `JARVIS_TOKEN_HASH` / `JARVIS_WORKSPACE`
- `backend/core/logger.py` - JSON-lines activity log (`data/logs/YYYY-MM-DD.jsonl`) mirrored to SQLite, with secret redaction
- `backend/core/db.py` - SQLite tables `pending_actions`, `activity_log`, `chat_messages`
- `backend/security/sandbox.py` - `resolve_safe_path()`; rejects `..`, outside-absolute, UNC, drive-relative, escaping symlinks/junctions
- `backend/api/auth.py` - bearer token, SHA-256 compared with `hmac.compare_digest`
- `backend/scripts/make_token.py` - token generator

## Decisions

- **Sandbox is stricter than required:** any `..` component is rejected even if it would stay inside the workspace.
- **Relative paths** in tool calls are resolved against the workspace; relative `JARVIS_LOG_DIR` / `JARVIS_DB_PATH` are resolved against the project root (not the current directory).
- **Redaction** also masks any 64-hex string (so token hashes never reach logs) and values under keys named like `token`, `api_key`, `password`.
- **Host binding:** v0.1 binds to uvicorn's default `127.0.0.1`. `JARVIS_HOST` is parsed and logged but not yet used for binding; the `0.0.0.0` path and its guard rails are v0.5.
- **Git:** local only; nothing is ever pushed.
- `/api/health` is the only unauthenticated route; every other `/api/*` route is added under the auth dependency.
- **Web search** uses the `ddgs` package (DuckDuckGo, no API key). Results are flagged `untrusted_content` and the system prompt tells the model to treat them as data. Swap `search_fn` in `create_app` to use another provider.
- **Binary files** are rejected by extension and by NUL-byte / invalid-UTF-8 detection.
- **Gemini SDK:** `google-genai`. Provider-native model messages are replayed within a turn (needed for Gemini thought signatures); only plain text is persisted between turns.
- **Write/dangerous tools** are refused by the registry until the approval gate exists (fail closed).
- **Project folder** = a top-level folder of the workspace. A new top-level folder or any new file below one is Tier 1; a file directly in the workspace root is Tier 3 (outside project folders).
- **Phone numbers / emails in any content** force Tier 3, even in READMEs (the spec lists them for personal records; I chose the stricter reading). Expect extra Safe-mode prompts for files containing a contact email.
- **Turn flow:** after proposing, the model keeps going until it replies (so it can propose a whole batch); nothing executes. The turn is "paused" in the sense that approval happens out of band, and the decision resumes the conversation.
- **Execution re-validates** schema, sandbox and preconditions, and refuses if the resolved target paths differ from those approved.
- **Tier-spoofing arguments** (`tier`, `mode`, `risk`, `approval`, ...) are stripped before validation.
- `write_file` limits (200 KB, no binary extensions) were pulled forward from R0.7.5.
- **Protected roots:** JARVIS's own data/log directories count as Tier 3 only when they sit inside the workspace.
