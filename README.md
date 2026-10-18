# JARVIS

Personal agent, built per `../JARVIS_BUILD_SPEC.md`. **Current version: v0.1 (Foundation)** - server, config, logging, DB, auth, sandbox. No AI yet.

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

## Layout (v0.1)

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
