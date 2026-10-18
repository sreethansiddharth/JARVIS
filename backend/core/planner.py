"""Project planner (v1.4, R1.4.1): turns a description into a validated Project Plan.

The model proposes; code validates. A plan is only ever accepted if every folder name is safe, dependencies form a
graph without cycles, and every check command is on the whitelist (security/policy.py).
"""
from __future__ import annotations

import re
from typing import Any, Callable

from jsonschema import Draft202012Validator

from ..security.policy import CheckRejected, parse_check_command
from ..tools.projects import NAME_RE, _RESERVED
from .llm import LLMClient

MAX_VERSIONS = 12
MAX_CHECKS = 6
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
RESERVED_FOLDERS = {"node_modules", "dist", "build", "screenshots", "venv", "env"}
MAX_ATTEMPTS = 3
SYSTEM_PROMPT = """You are the PLANNING agent of JARVIS's Project Builder. Turn the user's project description into a build plan by calling the submit_plan tool exactly once.

Rules:
- Split the work into 1-{max_versions} VERSIONS (modules/milestones). Each version is built by its own agent in its own folder, so make them focused, buildable in order, and independently checkable.
- `folder` is a short lowercase slug (letters, digits, hyphens), e.g. "v1-core". Folders must be unique. `depends_on` lists the folders of earlier versions whose code this version reads or imports (no cycles).
- `checks` are commands that prove a version works, run inside that version's folder. ONLY these forms are allowed:
    pytest [-q|-x|-v|-vv|--maxfail=N] [relative/path ...]
    python -m py_compile relative/file.py [more.py ...]
    npm test
    npm run build
  Anything else is rejected. Every version needs at least one check (or a `render` entry for a web page).
- Web/UI versions may set `render` to {{"entry": "index.html"}} (a path inside the version folder) so a screenshot is taken and shown for review.
- `acceptance` lists concrete, testable criteria. `deliverables` lists the files/features the version must produce.
- Python code must be pure standard library unless the description requires packages. Never plan to read or write outside the project folder.
- Plan only what the description asks for. Do not include secrets or personal data.
""".format(max_versions=MAX_VERSIONS)

_STR = {"type": "string"}
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 64, "description": "Project folder name, e.g. agri-ai"},
        "summary": {"type": "string", "maxLength": 600},
        "versions": {
            "type": "array", "minItems": 1, "maxItems": MAX_VERSIONS,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "maxLength": 41},  # present when an already-normalised plan is edited and re-sent
                    "name": {"type": "string", "minLength": 1, "maxLength": 60},
                    "folder": {"type": "string", "minLength": 1, "maxLength": 41},
                    "scope": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "deliverables": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "string", "maxLength": 300}},
                    "depends_on": {"type": "array", "maxItems": MAX_VERSIONS, "items": _STR},
                    "checks": {"type": "array", "maxItems": MAX_CHECKS, "items": {"type": "string", "maxLength": 200}},
                    "acceptance": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "string", "maxLength": 300}},
                    "render": {"type": ["object", "null"], "properties": {"entry": {"type": "string", "maxLength": 120}},
                               "required": ["entry"], "additionalProperties": False},
                },
                "required": ["name", "folder", "scope", "deliverables", "depends_on", "checks", "acceptance"],
                "additionalProperties": False,
            },
        },
        "integration_checks": {"type": "array", "maxItems": MAX_CHECKS, "items": {"type": "string", "maxLength": 200}},
    },
    "required": ["name", "versions"],
    "additionalProperties": False,
}
_VALIDATOR = Draft202012Validator(PLAN_SCHEMA)


class PlanError(ValueError):
    """The plan is invalid. `errors` lists every problem, in plain language."""

    def __init__(self, errors: list[str] | str) -> None:
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))


def check_project_name(name: str) -> str:
    n = (name or "").strip()
    if not NAME_RE.match(n) or n.endswith(".") or n.lower() in _RESERVED or n.lower().startswith(".git"):
        raise PlanError("Project name must be 1-64 letters, digits, '.', '-' or '_' (starting with a letter or digit) "
                        "and not a reserved name.")
    return n


def _safe_rel_html(entry: str) -> bool:
    e = entry.strip()
    return bool(e) and not e.startswith(("/", "\\", "-")) and ":" not in e and "\\" not in e and ".." not in e.split("/") \
        and e.lower().endswith(".html") and bool(re.fullmatch(r"[A-Za-z0-9_./-]+", e))


def validate_plan(raw: Any) -> dict:
    """Validate and normalise a plan. Returns the clean plan (versions ordered so dependencies come first).
    Raises PlanError listing every problem found."""
    if not isinstance(raw, dict):
        raise PlanError("The plan must be a JSON object.")
    errors: list[str] = []
    for e in sorted(_VALIDATOR.iter_errors(raw), key=lambda e: list(map(str, e.path))):
        errors.append(f"{'.'.join(map(str, e.path)) or 'plan'}: {e.message}")
    if errors:
        raise PlanError(errors[:10])

    try:
        name = check_project_name(raw["name"])
    except PlanError as e:
        errors += e.errors
        name = str(raw["name"])

    versions: list[dict] = []
    seen_folders: dict[str, int] = {}
    seen_names: set[str] = set()
    for i, v in enumerate(raw["versions"]):
        label = f"version {i + 1} ('{v['name']}')"
        folder = v["folder"].strip()
        vname = " ".join(v["name"].split())
        if not SLUG_RE.match(folder) or folder in RESERVED_FOLDERS:
            errors.append(f"{label}: folder '{folder}' must be a lowercase slug (letters, digits, hyphens) and not reserved.")
        if folder in seen_folders:
            errors.append(f"{label}: folder '{folder}' is used by more than one version.")
        seen_folders[folder] = i
        if vname.lower() in seen_names:
            errors.append(f"{label}: duplicate version name.")
        seen_names.add(vname.lower())
        checks = [" ".join(c.split()) for c in v["checks"]]
        for c in checks:
            try:
                parse_check_command(c)
            except CheckRejected as e:
                errors.append(f"{label}: check refused - {e}")
        render = v.get("render") or None
        if render and not _safe_rel_html(render["entry"]):
            errors.append(f"{label}: render entry must be a relative .html path inside the version folder.")
        if not checks and not render:
            errors.append(f"{label}: needs at least one check command (or a render entry for a web page).")
        versions.append({
            "id": folder, "name": vname, "folder": folder, "scope": v["scope"].strip(),
            "deliverables": [d.strip() for d in v["deliverables"] if d.strip()],
            "depends_on": list(dict.fromkeys(v["depends_on"])), "checks": checks,
            "acceptance": [a.strip() for a in v["acceptance"] if a.strip()],
            "render": {"entry": render["entry"].strip()} if render else None,
        })
        if not versions[-1]["scope"] or not versions[-1]["deliverables"] or not versions[-1]["acceptance"]:
            errors.append(f"{label}: scope, deliverables and acceptance criteria must not be empty.")

    for v in versions:
        for d in v["depends_on"]:
            if d == v["id"]:
                errors.append(f"version '{v['name']}' cannot depend on itself.")
            elif d not in seen_folders:
                errors.append(f"version '{v['name']}' depends on unknown version '{d}'.")

    integration_checks = [" ".join(c.split()) for c in raw.get("integration_checks", [])]
    for c in integration_checks:
        try:
            parse_check_command(c)
        except CheckRejected as e:
            errors.append(f"integration check refused - {e}")

    if errors:
        raise PlanError(errors[:12])

    ordered = _topological(versions)
    return {"name": name, "summary": (raw.get("summary") or "").strip(), "versions": ordered,
            "integration_checks": integration_checks}


def _topological(versions: list[dict]) -> list[dict]:
    """Stable topological order: keeps the given order where dependencies allow. Raises PlanError on a cycle."""
    by_id = {v["id"]: v for v in versions}
    done: list[str] = []
    remaining = [v["id"] for v in versions]
    while remaining:
        progressed = False
        for vid in list(remaining):
            if all(d in done for d in by_id[vid]["depends_on"]):
                done.append(vid)
                remaining.remove(vid)
                progressed = True
                break  # restart the scan so the original order is preserved as much as possible
        if not progressed:
            raise PlanError("Versions depend on each other in a circle: " + ", ".join(remaining))
    return [by_id[i] for i in done]


class Planner:
    """Asks the model for a plan and validates it, giving the model its own validation errors to fix (max 3 tries)."""

    def __init__(self, llm: LLMClient, charge: Callable[[], None] | None = None) -> None:
        self.llm = llm
        self.charge = charge or (lambda: None)

    def make_plan(self, description: str, name_hint: str | None = None) -> dict:
        desc = (description or "").strip()
        if len(desc) < 10:
            raise PlanError("Describe the project in a little more detail.")
        user = "Project description:\n" + desc[:4000] + (f"\n\nUse the project folder name: {name_hint}" if name_hint else "")
        tools = [{"name": "submit_plan", "description": "Submit the final project plan.", "parameters": PLAN_SCHEMA}]
        messages: list[dict] = [{"role": "user", "text": user}]
        last_errors: list[str] = []
        for _attempt in range(MAX_ATTEMPTS):
            self.charge()
            resp = self.llm.generate(messages, tools, SYSTEM_PROMPT)
            call = next((c for c in resp.calls if c.name == "submit_plan"), None)
            messages.append({"role": "model", "text": resp.text, "calls": resp.calls, "raw": resp.raw})
            if call is None:
                last_errors = ["The model did not call submit_plan."]
                messages.append({"role": "user", "text": "Call the submit_plan tool with the plan now."})
                continue
            try:
                plan = validate_plan(call.args)
                if name_hint and plan["name"] != name_hint:
                    plan["name"] = check_project_name(name_hint)
                return plan
            except PlanError as e:
                last_errors = e.errors
                messages.append({"role": "tool", "name": "submit_plan", "result": {"ok": False, "errors": e.errors,
                                                                                    "instruction": "Fix these problems and call submit_plan again."}})
        raise PlanError(["The planner could not produce a valid plan:"] + last_errors[:6])
