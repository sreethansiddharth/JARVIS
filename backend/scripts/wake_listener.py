"""Wake JARVIS by voice, even when it is OFF: say "Hey Jarvis".

A small always-on helper (run it hidden: scripts\\start_wake_listener.bat):
- While JARVIS is running it does nothing and leaves the microphone alone (JARVIS's own wake word takes over).
- While JARVIS is off it listens locally for "Hey Jarvis" (openWakeWord: no audio leaves the PC, none is stored).
  When it hears it, it greets you for the time of day through the PC speakers, starts JARVIS (and the Tailscale
  phone address, if Tailscale is installed), waits until it is up, says it is online, and opens the dashboard.

It never approves or runs anything inside JARVIS - it only starts the server, exactly like start_jarvis.bat.
Run: .venv\\Scripts\\pythonw -m backend.scripts.wake_listener      (stop: end the pythonw process, or wake_listener --stop)
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

from ..core.config import PROJECT_ROOT
from ..voice.greet import speak_on_pc, time_greeting
from ..voice.wakeword import CHUNK, SAMPLE_RATE, WakeWordService

LOG = PROJECT_ROOT / "data" / "logs" / "wake_listener.log"
PIDFILE = PROJECT_ROOT / "data" / "wake_listener.pid"
TAILSCALE = r"C:\Program Files\Tailscale\tailscale.exe"


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def env_value(key: str, default: str) -> str:
    try:
        for line in (PROJECT_ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip() or default
    except OSError:
        pass
    return default


def jarvis_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def start_jarvis(port: int) -> bool:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(["cmd", "/c", str(PROJECT_ROOT / "scripts" / "start_jarvis.bat")], cwd=str(PROJECT_ROOT),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    for _ in range(60):
        if jarvis_up(port):
            break
        time.sleep(1)
    else:
        return False
    ts = TAILSCALE if Path(TAILSCALE).exists() else shutil.which("tailscale")
    if ts:
        try:
            subprocess.run([ts, "serve", "--bg", str(port)], capture_output=True, timeout=30, creationflags=flags)
        except Exception:  # noqa: BLE001 - the laptop dashboard still works
            pass
    return True


def listen_until_wake(port: int, threshold: float) -> bool:
    """Listen while JARVIS is down. Returns True on "Hey Jarvis", False if JARVIS came up by other means."""
    heard = {"wake": False}
    svc = WakeWordService(on_wake=lambda: heard.__setitem__("wake", True), threshold=threshold)
    detector = svc._detector_factory()
    import sounddevice as sd

    last_check = 0.0
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK) as stream:
        while True:
            data, _ = stream.read(CHUNK)
            svc.handle_chunk(detector, data[:, 0].copy())
            if heard["wake"]:
                return True
            if time.monotonic() - last_check > 5:  # started some other way: hand the microphone back to JARVIS
                last_check = time.monotonic()
                if jarvis_up(port):
                    return False


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stop", action="store_true", help="stop a running wake listener")
    args = ap.parse_args()
    if args.stop:
        try:
            pid = int(PIDFILE.read_text())
            os.kill(pid, 9)
            print(f"Stopped the wake listener (pid {pid}).")
        except Exception:  # noqa: BLE001
            print("No wake listener is running.")
        return
    try:  # one listener at a time
        old = int(PIDFILE.read_text())
        out = subprocess.run(["tasklist", "/FI", f"PID eq {old}", "/NH"], capture_output=True, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        if str(old) in out and "python" in out.lower():
            return
    except Exception:  # noqa: BLE001
        pass
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(os.getpid()))
    port = int(env_value("JARVIS_PORT", "5000"))
    name = env_value("JARVIS_USER_NAME", "sir")
    threshold = float(env_value("JARVIS_WAKE_THRESHOLD", "0.6"))
    log("wake listener started")
    while True:
        try:
            if jarvis_up(port):
                time.sleep(5)  # JARVIS is on and owns the microphone
                continue
            if not listen_until_wake(port, threshold):
                continue
            log("wake word heard: starting JARVIS")
            speak_on_pc(f"{time_greeting(name)} Waking up JARVIS.")
            ok = start_jarvis(port)
            if ok:
                time.sleep(1.5)
                speak_on_pc("All systems online.")
                webbrowser.open(f"http://127.0.0.1:{port}/")
                log("JARVIS is up")
            else:
                speak_on_pc("Sorry, JARVIS didn't start. Check the logs.")
                log("JARVIS did not come up within 60 seconds")
        except KeyboardInterrupt:
            break
        except Exception as e:  # noqa: BLE001 - no microphone, missing packages...: wait and retry
            log(f"error: {type(e).__name__}: {e}")
            time.sleep(30)


if __name__ == "__main__":
    sys.exit(main())
