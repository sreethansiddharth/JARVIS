"""PC actions: open listed apps, saved websites and allowed folders on this laptop.

The model only passes a NAME. Code looks it up in the owner-edited list (`data/pc_actions.json`) and launches it with no
shell and no arguments. Anything not on the list is refused. The list file sits inside JARVIS's own folder, which the
file tools refuse, so the model cannot add to it. Every action is a write tool: it needs an approval, and
`LOCAL_ONLY_TOOLS` can only be approved on the laptop's own screen (see api/routes/approvals.py).

Config shape:
  {"apps":  {"Spotify": {"exe": "C:\\...\\Spotify.exe"}, "Calculator": {"appid": "Microsoft.WindowsCalculator_...!App"}},
   "sites": {"YouTube": "https://www.youtube.com"}}
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from .registry import Prepared, Tool, ToolContext, ToolError

LOCAL_ONLY_TOOLS = frozenset({"open_app", "open_website", "open_folder"})
EDITOR_APP = "vs code"  # the list entry open_folder(in_editor=true) uses
_APPID = re.compile(r"^[A-Za-z0-9._!\-{}\\ ()]{3,200}$")
NOT_SET_UP = ("PC actions are not set up yet: data/pc_actions.json is missing or not valid. Run "
              "scripts\\make_pc_actions.ps1 on the laptop.")


def _startfile(target: str) -> None:  # tests replace this
    os.startfile(target)  # noqa: S606 - target is a listed AppsFolder id or a listed https URL


def _spawn(args: list[str]) -> None:  # tests replace this
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(args, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)


def _key(name: str) -> str:
    return (name or "").strip().casefold()


def _load(ctx: ToolContext) -> tuple[dict[str, tuple[str, dict]], dict[str, tuple[str, str]]]:
    """(apps, sites), each {normalised name: (display name, entry)}. Invalid entries are skipped, never trusted."""
    path = ctx.pc_actions_file
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("apps", {}), dict) \
            or not isinstance(data.get("sites", {}), dict):
        raise ToolError(NOT_SET_UP)
    apps: dict[str, tuple[str, dict]] = {}
    for name, entry in data.get("apps", {}).items():
        if not isinstance(name, str) or not isinstance(entry, dict) or not _key(name):
            continue
        exe, appid = entry.get("exe"), entry.get("appid")
        if isinstance(exe, str) and exe.lower().endswith(".exe") and Path(exe).is_absolute():
            apps[_key(name)] = (name.strip(), {"exe": exe})
        elif isinstance(appid, str) and _APPID.match(appid):
            apps[_key(name)] = (name.strip(), {"appid": appid})
    sites: dict[str, tuple[str, str]] = {}
    for name, url in data.get("sites", {}).items():
        if isinstance(name, str) and isinstance(url, str) and _key(name):
            u = urlparse(url)
            if u.scheme == "https" and u.netloc and " " not in url:
                sites[_key(name)] = (name.strip(), url)
    return apps, sites


def _find(table: dict, name: str, what: str) -> tuple[str, object]:
    hit = table.get(_key(name))
    if hit is None:
        raise ToolError(f"'{name}' is not on the list of {what} JARVIS may open. Ask list_pc_actions what is allowed.")
    return hit


def _app_command(display: str, entry: dict) -> tuple[str, object]:
    """('spawn', [exe]) or ('startfile', target) for a listed app; raises if its file is gone."""
    if "exe" in entry:
        if not Path(entry["exe"]).is_file():
            raise ToolError(f"{display}: its program file was not found ({entry['exe']}). Update data/pc_actions.json.")
        return "spawn", [entry["exe"]]
    return "startfile", "shell:AppsFolder\\" + entry["appid"]


# ---- list_pc_actions (read) -------------------------------------------------------------------------------------

def list_pc_actions(ctx: ToolContext) -> dict:
    apps, sites = _load(ctx)
    return {"apps": sorted(apps), "sites": sorted(sites),
            "note": "Names only. Opening any of them needs the user's approval on the laptop screen."}


# ---- open_app ----------------------------------------------------------------------------------------------------

def prepare_open_app(ctx: ToolContext, app: str) -> Prepared:
    apps, _ = _load(ctx)
    display, entry = _find(apps, app, "apps")
    _app_command(display, entry)  # fails now if the file is missing
    return Prepared("open_app", f"Open {display}", [])


def do_open_app(ctx: ToolContext, app: str) -> dict:
    apps, _ = _load(ctx)
    display, entry = _find(apps, app, "apps")
    kind, target = _app_command(display, entry)
    (_spawn if kind == "spawn" else _startfile)(target)
    return {"opened": display}


# ---- open_website ------------------------------------------------------------------------------------------------

def prepare_open_website(ctx: ToolContext, site: str) -> Prepared:
    _, sites = _load(ctx)
    display, _url = _find(sites, site, "websites")
    return Prepared("open_website", f"Open {display} in your browser", [])


def do_open_website(ctx: ToolContext, site: str) -> dict:
    _, sites = _load(ctx)
    display, url = _find(sites, site, "websites")
    _startfile(url)
    return {"opened": display}


# ---- open_folder -------------------------------------------------------------------------------------------------

def _folder_plan(ctx: ToolContext, folder: str, in_editor: bool) -> tuple[Path, list[str]]:
    p = ctx.path(folder)  # workspace or allowed extra folders only; JARVIS's own folders refused
    if not p.is_dir():
        raise ToolError(f"'{folder}' is not an existing folder (files are never opened).")
    if not in_editor:
        return p, ["explorer.exe", str(p)]
    apps, _ = _load(ctx)
    hit = apps.get(EDITOR_APP)
    if hit is None or "exe" not in hit[1]:
        raise ToolError("VS Code is not on the list with a program path, so folders can't be opened in it.")
    _app_command(hit[0], hit[1])
    return p, [hit[1]["exe"], str(p)]


def prepare_open_folder(ctx: ToolContext, folder: str, in_editor: bool = False) -> Prepared:
    p, _ = _folder_plan(ctx, folder, in_editor)
    where = "VS Code" if in_editor else "File Explorer"
    return Prepared("open_folder", f"Open folder {p} in {where}", [str(p)])


def do_open_folder(ctx: ToolContext, folder: str, in_editor: bool = False) -> dict:
    p, args = _folder_plan(ctx, folder, in_editor)
    _spawn(args)
    return {"opened": str(p)}


# ---- registration ------------------------------------------------------------------------------------------------

def make_tools() -> list[Tool]:
    def schema(props: dict, required: list[str]) -> dict:
        return {"type": "object", "properties": props, "required": required, "additionalProperties": False}

    name = {"type": "string", "minLength": 1, "maxLength": 100}
    return [
        Tool("list_pc_actions", "List the names of the apps and websites JARVIS may open on this laptop. Call it before "
             "open_app or open_website if you are unsure of a name.", schema({}, []), "read", list_pc_actions),
        Tool("open_app", "Propose opening an app from the allowed list (name only, no arguments). Nothing opens until "
             "the user approves it on the laptop screen.", schema({"app": name}, ["app"]), "write", do_open_app,
             prepare_open_app),
        Tool("open_website", "Propose opening a saved website (by its saved name, never a web address) in the browser. "
             "Needs approval on the laptop screen.", schema({"site": name}, ["site"]), "write", do_open_website,
             prepare_open_website),
        Tool("open_folder", "Propose opening a folder (workspace or an allowed folder, never a file) in File Explorer, "
             "or in VS Code with in_editor=true. Needs approval on the laptop screen.",
             schema({"folder": {"type": "string", "minLength": 1}, "in_editor": {"type": "boolean", "default": False}},
                    ["folder"]), "write", do_open_folder, prepare_open_folder),
    ]
