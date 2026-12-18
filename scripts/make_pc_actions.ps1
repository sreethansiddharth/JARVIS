<#
  Build data\pc_actions.json (v1.23): the list of apps and websites JARVIS may open on this laptop.

    powershell -ExecutionPolicy Bypass -File scripts\make_pc_actions.ps1            # create it (refuses to overwrite)
    powershell -ExecutionPolicy Bypass -File scripts\make_pc_actions.ps1 -Force     # rebuild it (your edits are lost)
    powershell -ExecutionPolicy Bypass -File scripts\make_pc_actions.ps1 -DryRun    # show what it would write

  Apps are found in the Start menu. To add one by hand, edit the file (JARVIS itself can never edit it):
    "apps":  { "Name": { "appid": "<AppID from Get-StartApps>" } }   or   { "Name": { "exe": "C:\\full\\path\\app.exe" } }
    "sites": { "Name": "https://..." }                                (https only)
  Terminals and command-line tools are deliberately NOT in the starter list.
#>
param(
    [string]$OutFile = (Join-Path $PSScriptRoot "..\data\pc_actions.json"),
    [switch]$Force,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"

# starter name -> Start-menu name to look for (exact match first, then "starts with")
$starter = [ordered]@{
    "Chrome" = "Google Chrome"; "Brave" = "Brave"; "VS Code" = "Visual Studio Code"; "Antigravity" = "Antigravity";
    "Spotify" = "Spotify"; "WhatsApp" = "WhatsApp"; "Notepad" = "Notepad"; "Calculator" = "Calculator";
    "File Explorer" = "File Explorer"; "Word" = "Word"; "Excel" = "Excel"; "PowerPoint" = "PowerPoint"
}
# programs we also record by file path when we can find them (VS Code needs this for "open folder in VS Code")
$exeGuess = @{
    "VS Code" = @("$env:LOCALAPPDATA\Programs\Microsoft VS Code\Code.exe", "$env:ProgramFiles\Microsoft VS Code\Code.exe")
}

if ((Test-Path $OutFile) -and -not $Force -and -not $DryRun) {
    throw "$OutFile already exists. Use -Force to rebuild it (this replaces your edits) or edit it by hand."
}

$startApps = @(Get-StartApps)
$apps = [ordered]@{}
$missing = @()
foreach ($name in $starter.Keys) {
    $want = $starter[$name]
    $hit = $startApps | Where-Object { $_.Name -eq $want } | Select-Object -First 1
    if (-not $hit) { $hit = $startApps | Where-Object { $_.Name -like "$want*" } | Select-Object -First 1 }
    $exe = $null
    if ($exeGuess.ContainsKey($name)) { $exe = $exeGuess[$name] | Where-Object { Test-Path $_ } | Select-Object -First 1 }
    if ($exe) { $apps[$name] = [ordered]@{ exe = $exe } }
    elseif ($hit -and $hit.AppID -match '^[A-Za-z0-9._!\-{}\\ ()]{3,200}$') { $apps[$name] = [ordered]@{ appid = $hit.AppID } }
    else { $missing += $name }
}
$sites = [ordered]@{ "YouTube" = "https://www.youtube.com"; "Gmail" = "https://mail.google.com"; "GitHub" = "https://github.com" }
$json = ([ordered]@{ apps = $apps; sites = $sites } | ConvertTo-Json -Depth 5)

Write-Host ("Found {0} of {1} starter apps." -f $apps.Count, $starter.Count)
if ($missing) { Write-Host ("Not found (not installed, or a different name): " + ($missing -join ", ")) }
if ($DryRun) { Write-Host $json; return }
New-Item -ItemType Directory -Force -Path (Split-Path $OutFile) | Out-Null
[IO.File]::WriteAllText($OutFile, $json, (New-Object System.Text.UTF8Encoding($false)))  # UTF-8, no BOM
Write-Host "Wrote $OutFile"
