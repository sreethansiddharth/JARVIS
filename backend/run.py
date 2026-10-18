"""Start JARVIS using JARVIS_HOST / JARVIS_PORT from .env.   Run from the project root: python -m backend.run

Recommended for phone access: keep JARVIS_HOST=127.0.0.1 and expose it with `tailscale serve` (see README).
"""
from __future__ import annotations

import sys

import uvicorn

from .core.config import load_settings_or_exit
from .api.security import is_loopback


def main() -> int:
    settings = load_settings_or_exit()  # exits with a clear message on bad config (e.g. no token hash)
    if not is_loopback(settings.jarvis_host):
        print(
            f"\nWARNING: JARVIS_HOST={settings.jarvis_host} - the server will be reachable from other devices on the "
            "network. Anyone who can reach this port can try your token (failed attempts are rate-limited). Prefer "
            "JARVIS_HOST=127.0.0.1 plus `tailscale serve`.\n",
            file=sys.stderr,
        )
    from .api.main import app  # imported after config validation

    uvicorn.run(app, host=settings.jarvis_host, port=settings.jarvis_port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
