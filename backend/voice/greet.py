"""Time-of-day greetings and speaking through the PC's own speakers (Windows' built-in voice, SAPI).

Used when "Hey Jarvis" is heard and no dashboard on this PC can do the talking (JARVIS just woke up, or no browser is
open). Speaking never blocks the caller; if the voice isn't available, it is skipped silently.
"""
from __future__ import annotations

import subprocess
import sys
import threading
from datetime import datetime


def part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def time_greeting(name: str = "", now: datetime | None = None) -> str:
    """'Good morning, sir.' / late at night: 'Still up, sir?'"""
    now = now or datetime.now()
    who = f", {name}" if name else ""
    part = part_of_day(now.hour)
    if part == "night":
        return f"Still up{who}? I'm here."
    return f"Good {part}{who}."


def speak_on_pc(text: str) -> bool:
    """Say `text` through the PC speakers in the background. Returns False if no voice is available."""
    if sys.platform != "win32" or not text:
        return False

    def run():
        try:
            import pythoncom  # pywin32
            import win32com.client

            pythoncom.CoInitialize()
            try:
                win32com.client.Dispatch("SAPI.SpVoice").Speak(text)
            finally:
                pythoncom.CoUninitialize()
            return
        except Exception:  # noqa: BLE001 - fall back to PowerShell's System.Speech
            pass
        safe = text.replace("'", "''")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Add-Type -AssemblyName System.Speech; "
                            f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"],
                           timeout=60, creationflags=flags, capture_output=True)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=run, daemon=True, name="pc-speak").start()
    return True
