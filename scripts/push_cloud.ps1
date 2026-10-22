# JARVIS v1.5: install or update the cloud server from this laptop, then point this laptop at it.
#
#   powershell -ExecutionPolicy Bypass -File scripts\push_cloud.ps1 -Server ubuntu@203.0.113.10 [-Key C:\path\key] [-WithData]
#
#   -Server    SSH login of your cloud VM (Ubuntu 22.04/24.04)
#   -Key       SSH private key file (if not your default key)
#   -WithData  also copy this laptop's database (memories, chat history, approvals) - do this the FIRST time only
#   -TimeZone  the server's clock for "what time is it" (default Asia/Kolkata)
#
# What it sends to the server: the backend code, the built dashboard, and a .env with your token HASH, the link
# secret's HASH and your AI provider keys. Your access token itself and the link secret never leave this PC.
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [string]$Key = "",
    [switch]$WithData,
    [string]$TimeZone = "Asia/Kolkata"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Virtual environment not found (.venv). See README (Run)." }
if (-not (Test-Path (Join-Path $Root ".env"))) { throw ".env not found. See README (Run)." }
$SshArgs = @()
if ($Key) { $SshArgs = @("-i", $Key) }

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text.Replace("`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
}

Write-Host "==> Link secret"
$HashLine = (& $Py -m backend.scripts.make_link_token | Select-Object -Last 1).Trim()
if ($HashLine -notmatch '^JARVIS_LINK_TOKEN_HASH=[0-9a-f]{64}$') { throw "Could not create the link secret." }

Write-Host "==> Building the dashboard"
Push-Location (Join-Path $Root "frontend")
npm run build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "npm run build failed." }
Pop-Location

$Stage = Join-Path $env:TEMP ("jarvis-upload-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $Stage | Out-Null
try {
    Write-Host "==> Cloud settings"
    $Copy = '^(JARVIS_LLM_PROVIDER|GEMINI_API_KEY|GEMINI_MODEL|GROQ_[A-Z_]+|JARVIS_TOKEN_HASH|JARVIS_PHONE_COUNTRY_CODE|JARVIS_WHATSAPP_SEND|JARVIS_MODEL_[A-Z_]+)='
    $Lines = Get-Content (Join-Path $Root ".env") -Encoding UTF8 | Where-Object { $_ -match $Copy }
    $Lines += @(
        "JARVIS_ROLE=cloud", $HashLine, "JARVIS_WORKSPACE=/opt/jarvis/workspace", "JARVIS_HOST=127.0.0.1",
        "JARVIS_PORT=5000", "JARVIS_LOG_DIR=./data/logs", "JARVIS_DB_PATH=./data/jarvis.db"
    )
    Write-Utf8NoBom (Join-Path $Stage "cloud.env") (($Lines -join "`n") + "`n")
    Copy-Item (Join-Path $Root "deploy\cloud\setup.sh") $Stage
    Write-Utf8NoBom (Join-Path $Stage "setup.sh") (Get-Content (Join-Path $Stage "setup.sh") -Raw)

    Write-Host "==> Packing the code"
    & tar.exe -czf (Join-Path $Stage "jarvis-bundle.tgz") --exclude "__pycache__" --exclude "backend/tests" `
        backend frontend/dist requirements.txt deploy
    if ($LASTEXITCODE -ne 0) { throw "tar failed." }

    $DataFlag = "0"
    if ($WithData) {
        Write-Host "==> Copying the database (a consistent snapshot, safe while JARVIS runs)"
        $Snap = Join-Path $Stage "jarvis.db"
        & $Py -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" `
            (Join-Path $Root "data\jarvis.db") $Snap
        if ($LASTEXITCODE -ne 0) { throw "Database snapshot failed." }
        $DataFlag = "1"
    }

    Write-Host "==> Uploading to $Server"
    & ssh @SshArgs $Server "rm -rf /tmp/jarvis-upload && mkdir -p /tmp/jarvis-upload && chmod 700 /tmp/jarvis-upload"
    if ($LASTEXITCODE -ne 0) { throw "SSH to $Server failed." }
    & scp @SshArgs -q (Get-ChildItem $Stage | ForEach-Object FullName) "${Server}:/tmp/jarvis-upload/"
    if ($LASTEXITCODE -ne 0) { throw "Upload failed." }

    Write-Host "==> Installing on the server (the first time, it asks you to sign in to Tailscale)"
    & ssh @SshArgs -t $Server "sudo bash /tmp/jarvis-upload/setup.sh /tmp/jarvis-upload '$TimeZone' $DataFlag; rc=`$?; rm -rf /tmp/jarvis-upload; exit `$rc"
    if ($LASTEXITCODE -ne 0) { throw "Setup on the server failed (see the output above)." }

    $Json = (& ssh @SshArgs $Server "tailscale status --json") -join "`n" | ConvertFrom-Json
    $Name = $Json.Self.DNSName.TrimEnd(".")
    if (-not $Name) { throw "Could not read the server's Tailscale name." }
    $Url = "https://$Name"
    & $Py -c "import sys; from backend.scripts.make_link_token import set_env_value, ENV_PATH; set_env_value(ENV_PATH, 'JARVIS_CLOUD_URL', sys.argv[1])" $Url
    Write-Host ""
    Write-Host "Done. Cloud JARVIS: $Url"
    Write-Host "This laptop's .env now has JARVIS_CLOUD_URL. Restart JARVIS on the laptop so it links to the cloud."
    Write-Host "On the iPhone (Tailscale on): open $Url in Safari, sign in, Share -> Add to Home Screen."
}
finally {
    Remove-Item -Recurse -Force $Stage -ErrorAction SilentlyContinue
}
