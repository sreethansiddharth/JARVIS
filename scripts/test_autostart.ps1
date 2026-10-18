<#
.SYNOPSIS
  End-to-end check of the Windows auto-start setup (v0.9) using a THROWAWAY task, so your real "JARVIS" task is untouched.

.DESCRIPTION
  1. registers a test task            2. starts it and waits for /api/health
  3. runs the launcher twice          -> must not start a second server
  4. kills the server process         -> must be restarted automatically (takes ~1-2 minutes)
  5. unregisters the task             -> task gone and server stopped

  It refuses to run if something is already listening on JARVIS's port (e.g. your own JARVIS), and it cleans up
  after itself even if a step fails. Takes about 3 minutes.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\test_autostart.ps1
#>
[CmdletBinding()]
param([string]$TaskName = "JARVIS-autostart-test", [int]$RestartWaitSeconds = 180)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Register = Join-Path $PSScriptRoot "register_task.ps1"
$Bat = Join-Path $PSScriptRoot "start_jarvis.bat"
$Log = Join-Path $Root "data\logs\launcher.log"
$results = New-Object System.Collections.Generic.List[object]

function Check($name, $ok, $detail = "") {
    $results.Add([pscustomobject]@{ Name = $name; Ok = [bool]$ok })
    $tag = if ($ok) { "PASS" } else { "FAIL" }
    Write-Host ("{0}  {1}{2}" -f $tag, $name, $(if ($detail) { "  -> $detail" } else { "" }))
}

# which port does the launcher use? (same rule as start_jarvis.bat)
$port = 5000
$envFile = Join-Path $Root ".env"
if ($env:JARVIS_PORT) { $port = [int]($env:JARVIS_PORT -split "\s+")[0] }
elseif (Test-Path $envFile) {
    $m = Select-String -Path $envFile -Pattern "^JARVIS_PORT=(\d+)" | Select-Object -First 1
    if ($m) { $port = [int]$m.Matches[0].Groups[1].Value }
}
$health = "http://127.0.0.1:$port/api/health"

function Listener { Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1 }
function Healthy {
    try { (Invoke-WebRequest -Uri $health -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { $false }
}
function Wait-Until([scriptblock]$cond, [int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) { if (& $cond) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}
function Cleanup {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        & powershell -NoProfile -ExecutionPolicy Bypass -File $Register -Unregister -TaskName $TaskName | Out-Null
    }
}

if (Listener) {
    Write-Host "Port $port is already in use (is JARVIS running?). Stop it first so this test does not disturb it."
    exit 2
}

try {
    Write-Host "Testing with task '$TaskName' on port $port (about 3 minutes)..."

    # 1. register
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Register -TaskName $TaskName | Out-Null
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Check "register_task.ps1 creates the task" ($null -ne $task)
    Check "trigger is 'At log on'" (($task.Triggers | Select-Object -First 1).CimClass.CimClassName -eq "MSFT_TaskLogonTrigger")
    Check "runs in the user session, not elevated (not 'whether logged on or not')" (([string]$task.Principal.LogonType -eq "Interactive") -and ([string]$task.Principal.RunLevel -eq "Limited"))
    Check "Task Scheduler restart-on-failure settings: 3 times, 1 minute apart" (($task.Settings.RestartCount -eq 3) -and ($task.Settings.RestartInterval -eq "PT1M"))
    Check "the task runs start_jarvis.bat" ($task.Actions[0].Arguments -like "*start_jarvis.bat*")

    # 2. start it
    Start-ScheduledTask -TaskName $TaskName
    $up = Wait-Until { Healthy } 40
    Check "after starting the task, /api/health answers without any manual start" $up
    $first = Listener
    $pid1 = if ($first) { $first.OwningProcess } else { 0 }

    # 3. run the launcher twice
    foreach ($i in 1, 2) {
        $out = & cmd.exe /c "`"$Bat`"" 2>&1
        Check "running the .bat again (#$i) exits at once and says 'already-running'" (($LASTEXITCODE -eq 0) -and (($out -join " ") -match "already-running"))
    }
    $listeners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
    Check "still exactly one server process after running the .bat twice" (($listeners.Count -eq 1) -and ($listeners[0].OwningProcess -eq $pid1)) "pid $pid1"
    Check "launcher.log records that no second copy was started" ((Test-Path $Log) -and (Select-String -Path $Log -Pattern "not starting a second copy" -Quiet))

    # 4. kill the server -> automatic restart
    $killedAt = Get-Date
    if ($pid1) { Stop-Process -Id $pid1 -Force }
    $down = Wait-Until { -not (Healthy) } 15
    Check "killing the server process takes it down" $down
    Write-Host "      waiting for Task Scheduler to restart it (retry interval is 1 minute)..."
    $back = Wait-Until { (Healthy) } $RestartWaitSeconds
    $secs = [int]((Get-Date) - $killedAt).TotalSeconds
    Check "the server restarted automatically after being killed (launcher retry, ~1 minute)" $back "${secs}s"
    $second = Listener
    Check "the restarted server is a new process" (($null -ne $second) -and ($second.OwningProcess -ne $pid1))

    # 5. unregister
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Register -Unregister -TaskName $TaskName | Out-Null
    Check "register_task.ps1 -Unregister removes the task" ($null -eq (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue))
    $stopped = Wait-Until { -not (Healthy) } 15
    Check "unregistering also stops the server it started" $stopped
}
catch {
    Check "test run completed without an unexpected error" $false $_.Exception.Message
}
finally {
    Cleanup
    # last resort: never leave a test server behind
    $l = Listener
    if ($l) { Stop-Process -Id $l.OwningProcess -Force -ErrorAction SilentlyContinue }
}

$failed = @($results | Where-Object { -not $_.Ok })
Write-Host ""
Write-Host ("{0}/{1} checks passed" -f ($results.Count - $failed.Count), $results.Count)
exit $(if ($failed.Count) { 1 } else { 0 })
