<#
  Point JARVIS at APINex (OpenAI-compatible, https://api.apinex.bond/v1). Asks for your APINex key in a HIDDEN prompt
  (never printed or logged) and writes it only to JARVIS's .env, with the base URL, the model and the provider.
  Every other line of .env is left as it is. To go back to the local brain: run with -Back.

    powershell -ExecutionPolicy Bypass -File scripts\use_apinex.ps1
    powershell -ExecutionPolicy Bypass -File scripts\use_apinex.ps1 -Model free/deepseek-v4.1-flash
    powershell -ExecutionPolicy Bypass -File scripts\use_apinex.ps1 -Back
#>
param(
    [string]$EnvFile = (Join-Path $PSScriptRoot "..\.env"),
    [string]$Model = "free/deepseek-v4.1-flash",
    [string]$BaseUrl = "https://api.apinex.bond/v1",
    [SecureString]$Key,
    [switch]$Back
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $EnvFile)) { throw "No .env at $EnvFile" }

function Set-EnvValue([System.Collections.Generic.List[string]]$Lines, [string]$Name, [string]$Value) {
    $pattern = "^\s*$([regex]::Escape($Name))\s*="
    $hits = @(0..($Lines.Count - 1) | Where-Object { $Lines[$_] -match $pattern })
    if ($hits.Count -eq 0) { $Lines.Add("$Name=$Value"); return }
    $Lines[$hits[0]] = "$Name=$Value"
    foreach ($i in ($hits | Select-Object -Skip 1 | Sort-Object -Descending)) { $Lines.RemoveAt($i) }
}

$lines = [System.Collections.Generic.List[string]]::new()
[IO.File]::ReadAllLines($EnvFile) | ForEach-Object { $lines.Add($_) }

if ($Back) {
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" "local"
    $what = "JARVIS_LLM_PROVIDER=local (the APINex key stays in .env, unused)"
} else {
    if (-not $BaseUrl.StartsWith("https://")) { throw "The base URL must start with https://. Nothing was changed." }
    if (-not $Key) { $Key = Read-Host "Paste your APINex key (hidden)" -AsSecureString }
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Key)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ($plain.Length -lt 8 -or $plain -match "\s") { throw "That doesn't look like a key (too short, or has spaces). Nothing was changed." }
    if ($plain -match "sk-apx.*sk-apx") { throw "That looks like the key pasted twice. Paste it once. Nothing was changed." }
    Set-EnvValue $lines "FREELLMAPI_API_KEY" $plain
    Set-EnvValue $lines "FREELLMAPI_BASE_URL" $BaseUrl
    Set-EnvValue $lines "FREELLMAPI_MODEL" $Model
    Set-EnvValue $lines "JARVIS_LLM_PROVIDER" "freellmapi"
    $plain = $null
    $what = "FREELLMAPI_API_KEY (hidden), FREELLMAPI_BASE_URL=$BaseUrl, FREELLMAPI_MODEL=$Model, JARVIS_LLM_PROVIDER=freellmapi"
}
[IO.File]::WriteAllLines($EnvFile, $lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Updated $EnvFile : $what. Restart JARVIS to apply."
