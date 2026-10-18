<#
.SYNOPSIS
  Start JARVIS automatically when you log in to Windows (v0.9).

.DESCRIPTION
  Creates a Windows Task Scheduler task (default name "JARVIS") that runs scripts\start_jarvis.bat
  "At log on" for the current user.

  - Runs in YOUR session ("Run only when user is logged on"), so it can reach your workspace folder.
    It does not run when you are logged off, and it does not need administrator rights or a stored password.
  - Restarts the server if it crashes: up to 3 retries, 1 minute apart.
  - No time limit; a second copy is never started while one is running.
  - Everything the server prints goes to data\logs\server.log.

.PARAMETER Unregister
  Stop the task and the JARVIS server it started (if running), then remove the task. A server you started by hand
  in a terminal is not touched.

.PARAMETER StartNow
  Also start the task right after registering it (so you do not have to log off and on).

.PARAMETER DryRun
  Print what would be registered, without changing anything.

.PARAMETER TaskName
  Task name. Default "JARVIS". (Use another name only for experiments.)

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -StartNow
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Unregister
#>
[CmdletBinding()]
param(
    [switch]$Unregister,
    [switch]$StartNow,
    [switch]$DryRun,
    [string]$TaskName = "JARVIS"
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Bat = Join-Path $PSScriptRoot "start_jarvis.bat"
$User = "$env:USERDOMAIN\$env:USERNAME"

function Get-JarvisTask {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------- unregister
if ($Unregister) {
    $existing = Get-JarvisTask
    if (-not $existing) {
        Write-Host "No task named '$TaskName' exists - nothing to remove."
        exit 0
    }
    if ($DryRun) {
        Write-Host "[dry run] would stop (if running) and remove task '$TaskName'."
        exit 0
    }
    # Stop-ScheduledTask ends the task but leaves the server it started running, so end that process tree first.
    # Only the hidden PowerShell host that Task Scheduler launched for THIS launcher is matched, so a server you
    # started by hand in a terminal is left alone.
    $hosts = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($Bat) -and $_.CommandLine.Contains("-WindowStyle Hidden") })
    if ($hosts.Count -gt 0) {
        Write-Host "Stopping the running JARVIS server that this task started..."
        foreach ($h in $hosts) { & taskkill.exe /PID $h.ProcessId /T /F | Out-Null }
    }
    if ($existing.State -eq "Running") { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    if ($hosts.Count -gt 0) { Start-Sleep -Seconds 2 }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed task '$TaskName'. JARVIS will no longer start automatically."
    exit 0
}

# ---------------------------------------------------------------- checks
if (-not (Test-Path $Bat)) { throw "Cannot find $Bat" }
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\pythonw.exe"))) {
    Write-Warning "Virtual environment not found at $Root\.venv - create it first (see README, Run). The task will fail until you do."
}
$envFile = Join-Path $Root ".env"
if (-not (Test-Path $envFile) -or -not (Select-String -Path $envFile -Pattern "^JARVIS_TOKEN_HASH=\S+" -Quiet)) {
    Write-Warning "No JARVIS_TOKEN_HASH in .env - run: .venv\Scripts\python -m backend.scripts.make_token. The server will refuse to start without it."
}

# ---------------------------------------------------------------- definition
# The launcher runs inside a hidden PowerShell so no console window appears; the exit code is passed
# through so that Task Scheduler sees a crash as a failure and applies the restart settings.
$batEscaped = $Bat.Replace("'", "''")
$arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"& '$batEscaped'; exit `$LASTEXITCODE`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited

if ($DryRun) {
    [pscustomobject]@{
        TaskName        = $TaskName
        User            = $User
        Trigger         = $trigger.CimClass.CimClassName
        TriggerUser     = $trigger.UserId
        LogonType       = [string]$principal.LogonType
        RunLevel        = [string]$principal.RunLevel
        Execute         = $action.Execute
        Arguments       = $action.Arguments
        WorkingDirectory = $action.WorkingDirectory
        RestartCount    = $settings.RestartCount
        RestartInterval = [string]$settings.RestartInterval
        ExecutionTimeLimit = [string]$settings.ExecutionTimeLimit
        MultipleInstances = [string]$settings.MultipleInstances
    } | ConvertTo-Json
    exit 0
}

# ---------------------------------------------------------------- register
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Starts the JARVIS personal agent server at log on (restarts it if it crashes). Logs: data\logs\server.log" `
    -Force | Out-Null

Write-Host "Registered task '$TaskName' for $User."
Write-Host "  Runs: $Bat   (at every log on, in your session)"
Write-Host "  Crash restart: 3 tries, 1 minute apart.   Log: $Root\data\logs\server.log"
Write-Host "  Remove it any time with:  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Unregister"

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started. Check http://127.0.0.1:5000/api/health in a few seconds."
} else {
    Write-Host "It will start the next time you log on (or run with -StartNow to start it now)."
}
