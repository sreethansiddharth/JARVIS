@echo off
rem Brain kill switch: stops the JARVIS brain at once and blocks new runs, even if the dashboard is down.
rem Release it on the Brain page (or delete data\brain\KILL).
set "HERE=%~dp0"
if not exist "%HERE%..\data\brain" mkdir "%HERE%..\data\brain"
echo Brain stopped by brain_kill.bat at %DATE% %TIME%> "%HERE%..\data\brain\KILL"
echo JARVIS brain stopped (kill switch ON).
