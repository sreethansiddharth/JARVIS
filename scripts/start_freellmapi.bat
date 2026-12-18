@echo off
setlocal EnableExtensions
rem ---------------------------------------------------------------------------
rem Start FreeLLMAPI (v1.21) in the background, on this PC only (127.0.0.1:3001).
rem Safe to run twice: if something already answers on the port, it does nothing.
rem Set FREELLMAPI_DIR to use a different folder.
rem ---------------------------------------------------------------------------
if not defined FREELLMAPI_DIR set "FREELLMAPI_DIR=%~dp0..\..\freellmapi-main\freellmapi-main"
if not exist "%FREELLMAPI_DIR%\server\dist\index.js" (
  echo FreeLLMAPI is not built in "%FREELLMAPI_DIR%" - run: npm ci --ignore-scripts, npm rebuild better-sqlite3, npm run build
  exit /b 2
)
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:3001/ -TimeoutSec 3).StatusCode | Out-Null; exit 0 } catch { exit 1 }"
if %ERRORLEVEL%==0 (
  echo FreeLLMAPI is already running on port 3001.
  exit /b 0
)
cd /d "%FREELLMAPI_DIR%"
start "" /B /MIN node server\dist\index.js >> freellmapi.log 2>> freellmapi.err.log
echo Starting FreeLLMAPI on http://127.0.0.1:3001 ...
