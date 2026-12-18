<#
  Point JARVIS at FreeLLMAPI (v1.21). Asks for FreeLLMAPI's unified key in a HIDDEN prompt (it is never printed or
  logged), then sets FREELLMAPI_API_KEY and JARVIS_LLM_PROVIDER=freellmapi in JARVIS's .env, leaving every other line
  as it is. To go back to Groq: run with -Back.

    powershell -ExecutionPolicy Bypass -File scripts\use_freellmapi.ps1
    powershell -ExecutionPolicy Bypass -File scripts\use_freellmapi.ps1 -Back
#>
param(
    [string]$EnvFile = (Join-Path $PSScriptRoot "..\.env"),
    [SecureString]$Key,
    [switch]$Back
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $EnvFile)) { throw "No .env at $EnvFile" }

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
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" "groq"
    $what = "JARVIS_LLM_PROVIDER=groq"
} else {
    if (-not $Key) { $Key = Read-Host "Paste FreeLLMAPI's unified key (hidden)" -AsSecureString }
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Key)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ($plain.Length -lt 8 -or $plain -match "\s") { throw "That doesn't look like a key (too short, or has spaces). Nothing was changed." }
    if (-not $plain.StartsWith("freellmapi-")) {
        throw ("That isn't FreeLLMAPI's unified key (it starts with 'freellmapi-'). On http://localhost:3001 open the Keys page and " +
               "copy the key shown in the page header, not a provider's key. Nothing was changed.")
    }
    Set-EnvValue $lines "FREELLMAPI_API_KEY" $plain
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" "freellmapi"
    $plain = $null
    $what = "FREELLMAPI_API_KEY (hidden) and JARVIS_LLM_PROVIDER=freellmapi"
}
[IO.File]::WriteAllLines($EnvFile, $lines, (New-Object System.Text.UTF8Encoding($false)))  # UTF-8, no BOM
Write-Host "Updated $EnvFile : $what. Restart JARVIS to apply."
