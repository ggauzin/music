# Start Tempo on Windows. Creates the venv with Python 3.11+ on first run, reinstalls
# dependencies whenever pyproject.toml changes (e.g. after a git pull), then serves on your network.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Find-Python {
    foreach ($v in "3.13", "3.12", "3.11") {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py "-$v" -c "import sys" 2>$null
            if ($LASTEXITCODE -eq 0) { return @("py", "-$v") }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        & python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return @("python") }
    }
    return $null
}

$venvPython = ".\.venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    & $venvPython -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) { Write-Host "The existing .venv uses Python older than 3.11; recreating it."; Remove-Item -Recurse -Force .venv }
}
if (-not (Test-Path $venvPython)) {
    $py = Find-Python
    if ($py) { & $py[0] $py[1..9] -m venv .venv }
    elseif (Get-Command uv -ErrorAction SilentlyContinue) { uv venv --python 3.11 .venv }
    else { Write-Host "Tempo needs Python 3.11 or newer. Install it from python.org (or 'winget install Python.Python.3.12') and run this again."; exit 1 }
}

# Reinstall when the dependency list changed since the last install.
$stamp = ".venv\.tempo-installed"
if (-not (Test-Path $stamp) -or (Get-Item pyproject.toml).LastWriteTime -gt (Get-Item $stamp).LastWriteTime) {
    Write-Host "Installing Tempo's dependencies..."
    & $venvPython -m pip install -q --disable-pip-version-check -e .
    if ($LASTEXITCODE -ne 0) { & uv pip install --python $venvPython -q -e . }
    New-Item -ItemType File -Force $stamp | Out-Null
}

if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env - fill in API_KEY and Spotify keys, then run again."; exit 1 }
& $venvPython -m app
