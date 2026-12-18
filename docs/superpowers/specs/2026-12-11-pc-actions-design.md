# PC actions: design (draft, awaiting approval)

## Intent

JARVIS should open apps and do set tasks on this laptop when asked, in the way Claude Desktop does tasks, without
putting the laptop's security at risk.

## Approaches

| | What it can do | Trade-off |
|---|---|---|
| A. App list only | Open listed apps | Safest, least useful |
| **B. App list plus set tasks (chosen)** | Open listed apps, saved websites and allowed folders | Covers everyday use; every new kind of task needs code |
| C. Any command, with approval | Anything the user account can do | One careless approval can delete or leak data |
| D. Screen control | Click and type in any window | Reaches everything signed in; needs a strong vision model |

The owner chose B.

## What gets built

Three tools:

- `open_app(app)`: starts an app from the list, with no arguments.
- `open_website(site)`: opens a saved site, by name, in the default browser. No free-form addresses.
- `open_folder(folder, in_editor)`: opens a folder inside the workspace or an allowed extra folder, in File Explorer
  or VS Code. Folders only, never files.

The lists live in `data/pc_actions.json`, which the owner edits by hand. JARVIS's file tools already refuse its own
folder, so the chat model cannot add to the lists.

Starter list of apps (all found on this laptop): Chrome, Brave, VS Code, Antigravity, Spotify, WhatsApp, Notepad,
Calculator, File Explorer, Word, Excel, PowerPoint. Terminals and command-line clients are left out on purpose.

Starter list of sites: YouTube, Gmail, GitHub.

## Safety rules (enforced in code)

- Each action shows an approval card and is approved with the on-screen button. No batch or spoken approval.
- Only the laptop can approve these. A request made from the phone waits until approved on the laptop.
- The model picks a name from the list. Code decides what runs. No shell is used.
- Anything not on the list is refused.
- JARVIS never asks for admin rights.
- Every proposal, approval and run is written to the activity log.
- Each tool gets a trifecta label. `open_website` counts as outbound.
- Not offered when JARVIS runs in the cloud.

## Not included

Running commands, typing or clicking in apps, screen reading, closing apps, deleting or installing anything.

## Tests

Listed names work; unlisted names, extra arguments, files and folders outside the allowed ones are refused; approval
from a non-local address is refused; spoken approval is refused. Launching is faked in tests.

## Open item

Chat needs a working model. Ollama was not found on 2026-12-11, so one of these is needed before this can be tried:
reinstall Ollama, or switch to an online provider.
