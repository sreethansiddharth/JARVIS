@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem ---------------------------------------------------------------------------
rem JARVIS launcher (v0.9). Starts the server in the background unless it is
rem already running. Server output -> data\logs\server.log, launcher events ->
rem data\logs\launcher.log.
rem
rem   - Safe to run twice: if something is already listening on the port, it exits.
rem   - Supervises the server: if it crashes (non-zero exit) it is restarted after
rem     a delay, up to 3 times (1 minute apart). A clean stop (exit 0) is not
rem     restarted. If it ran for 10+ minutes before crashing, the retry count resets.
rem     (Task Scheduler's own "restart on failure" does NOT react to a non-zero exit
rem     code, which is why the launcher does this itself.)
rem
rem   Test/override variables (normally unset):
rem     JARVIS_PORT                   port to check (default: .env, else 5000)
rem     JARVIS_START_CHECK_ONLY=1     only report what would happen
rem     JARVIS_PYTHONW                program to run instead of .venv\Scripts\pythonw.exe
rem     JARVIS_MAX_RESTARTS           default 3
rem     JARVIS_RESTART_DELAY_SECONDS  default 60
rem ---------------------------------------------------------------------------

cd /d "%~dp0.." || exit /b 2
set "ROOT=%CD%"
set "LOGDIR=%ROOT%\data\logs"
set "LOG=%LOGDIR%\server.log"
set "LAUNCHLOG=%LOGDIR%\launcher.log"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"

rem ---- which port? environment JARVIS_PORT, else .env, else 5000 ----
set "PORT=%JARVIS_PORT%"
if not defined PORT if exist "%ROOT%\.env" (
  for /f "usebackq tokens=1,* delims==" %%A in (`findstr /b /i /c:"JARVIS_PORT=" "%ROOT%\.env"`) do set "PORT=%%B"
)
if not defined PORT set "PORT=5000"
for /f "tokens=1" %%P in ("!PORT!") do set "PORT=%%P"
echo !PORT!| findstr /r "^[0-9][0-9]*$" >nul || (
  call :log "WARNING: invalid JARVIS_PORT value, using 5000"
  set "PORT=5000"
)

rem ---- already running? ----
netstat -ano -p tcp | findstr /r /c:":%PORT% .*LISTENING" >nul
if not errorlevel 1 (
  call :log "Port %PORT% is already in use (JARVIS is probably running); not starting a second copy."
  echo already-running
  exit /b 0
)

rem ---- prerequisites ----
set "PYW=%JARVIS_PYTHONW%"
if not defined PYW set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
  call :log "ERROR: virtual environment not found at %ROOT%\.venv - see README (Run)."
  echo missing-venv
  exit /b 2
)
if not exist "%ROOT%\.env" (
  call :log "ERROR: .env not found - copy .env.example and run backend.scripts.make_token (see README)."
  echo missing-env
  exit /b 2
)

if "%JARVIS_START_CHECK_ONLY%"=="1" (
  echo would-start
  exit /b 0
)

set "MAXRETRY=%JARVIS_MAX_RESTARTS%"
if not defined MAXRETRY set "MAXRETRY=3"
set "DELAY=%JARVIS_RESTART_DELAY_SECONDS%"
if not defined DELAY set "DELAY=60"

rem ---- keep the logs from growing forever: one rolled-over copy once past 5 MB ----
rem (done only now: while a server runs it holds server.log open, so nothing may touch that file)
for %%L in ("%LOG%" "%LAUNCHLOG%") do if exist %%L for %%F in (%%L) do if %%~zF GTR 5242880 move /y %%L "%%~L.1" >nul 2>&1

if exist "%ROOT%\.venv\Scripts\activate.bat" call "%ROOT%\.venv\Scripts\activate.bat"

rem ---- run the server (pythonw = no console window), wait for it, restart after a crash ----
set /a TRIES=0
:run
call :now T0
call :log "Starting JARVIS on port %PORT%"
call "%PYW%" -m backend.run >> "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
call :now T1
set /a UP=T1-T0
call :log "JARVIS stopped (exit code %RC%) after %UP% s"
if "%RC%"=="0" exit /b 0
if %UP% GEQ 600 set /a TRIES=0
if %TRIES% GEQ %MAXRETRY% (
  call :log "JARVIS keeps crashing; giving up after %MAXRETRY% restarts."
  exit /b %RC%
)
set /a TRIES+=1
call :log "Crashed. Restarting in %DELAY% s (retry %TRIES% of %MAXRETRY%)."
set /a PINGS=DELAY+1
ping -n %PINGS% 127.0.0.1 >nul
goto run

:log
rem launcher messages go to launcher.log; server.log belongs to the running server (it keeps the file open)
>>"%LAUNCHLOG%" echo [%date% %time%] %~1
exit /b 0

:now
for /f %%T in ('powershell -NoProfile -NonInteractive -Command "[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()"') do set "%~1=%%T"
exit /b 0
