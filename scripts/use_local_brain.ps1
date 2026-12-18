<#
  Switch JARVIS's brain (v1.22). Changes only JARVIS_LLM_PROVIDER (and LOCAL_MODEL); no secrets are touched or shown.

    # use the model running on this PC through Ollama (no API, nothing leaves the PC)
    powershell -ExecutionPolicy Bypass -File "C:\Users\sreet\Downloads\Nexus\jarvis\scripts\use_local_brain.ps1"
    # a different local model you have pulled (e.g. ollama pull qwen3.5:9b)
    powershell -ExecutionPolicy Bypass -File "...\use_local_brain.ps1" -Model qwen3.5:9b
    # go back to an online provider
    powershell -ExecutionPolicy Bypass -File "...\use_local_brain.ps1" -Back groq      (or gemini / freellmapi)

  Restart JARVIS afterwards.
#>
param(
    [string]$EnvFile = (Join-Path $PSScriptRoot "..\.env"),
    [string]$Model = "qwen3.5:4b",
    [ValidateSet("", "groq", "gemini", "freellmapi")][string]$Back = ""
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $EnvFile)) { throw "No .env at $EnvFile" }
if ($Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,80}$') { throw "That doesn't look like an Ollama model name (like qwen3.5:4b). Nothing was changed." }

function Set-EnvValue([System.Collections.Generic.List[string]]$Lines, [string]$Name, [string]$Value) {
    $pattern = "^\s*$([regex]::Escape($Name))\s*="
    $hits = @(0..($Lines.Count - 1) | Where-Object { $Lines[$_] -match $pattern })
    if ($hits.Count -eq 0) { $Lines.Add("$Name=$Value"); return }
    $Lines[$hits[0]] = "$Name=$Value"  # replace the first, drop later duplicates
    foreach ($i in ($hits | Select-Object -Skip 1 | Sort-Object -Descending)) { $Lines.RemoveAt($i) }
}

$lines = [System.Collections.Generic.List[string]]::new()
[IO.File]::ReadAllLines($EnvFile) | ForEach-Object { $lines.Add($_) }
if ($Back) {
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" $Back
    $what = "JARVIS_LLM_PROVIDER=$Back"
} else {
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" "local"
    Set-EnvValue $lines "LOCAL_MODEL" $Model
    $what = "JARVIS_LLM_PROVIDER=local, LOCAL_MODEL=$Model"
}
[IO.File]::WriteAllLines($EnvFile, $lines, (New-Object System.Text.UTF8Encoding($false)))  # UTF-8, no BOM
Write-Host "Updated $EnvFile : $what. Restart JARVIS to apply."
