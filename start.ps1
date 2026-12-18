# Start Tempo on Windows: creates the venv on first run, then serves on your network.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) {
    python -m venv .venv
    .\.venv\Scripts\python -m pip install -q -e .
}
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env - fill in API_KEY and Spotify keys, then run again."; exit 1 }
.\.venv\Scripts\python -m app
