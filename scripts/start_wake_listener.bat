@echo off
rem Starts the "Hey Jarvis" wake listener hidden. While JARVIS is off it listens (locally) for "Hey Jarvis" and starts it.
rem Stop it with:  .venv\Scripts\python -m backend.scripts.wake_listener --stop
cd /d "%~dp0.."
start "" ".venv\Scripts\pythonw.exe" -m backend.scripts.wake_listener
