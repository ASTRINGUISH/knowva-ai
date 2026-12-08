# KNOWVA AI - one-command local start (Windows PowerShell)
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\start.ps1 [-Port 8010]
# First run: creates .venv, installs dependencies, starts Ollama, pulls qwen2.5:3b, and the app indexes
# ./sample_data automatically when the knowledge base is empty.
param([int]$Port = 8010)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

if (-not (Test-Path .venv\Scripts\python.exe)) {
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) { Fail 'Python 3.11+ was not found on PATH. Install it from https://www.python.org/downloads/' }
    $ver = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ([version]$ver -lt [version]'3.11') { Fail "Python $ver found; KNOWVA AI needs Python 3.11 or newer." }
    Write-Host "Creating virtual environment with Python $ver and installing dependencies (first run only)..."
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail 'Could not create .venv' }
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
    if ($LASTEXITCODE -ne 0) { Fail 'Installing PyTorch (CPU) failed' }
    .\.venv\Scripts\python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Fail 'Installing requirements.txt failed' }
}

$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama) { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" } else { $ollama = $ollama.Source }
try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:11434/api/tags -TimeoutSec 3 | Out-Null }
catch {
    if (Test-Path $ollama) { Write-Host 'Starting Ollama...'; Start-Process $ollama -ArgumentList 'serve' -WindowStyle Hidden; Start-Sleep 3 }
    else { Write-Warning 'Ollama not found. Install it from https://ollama.com/download, then run: ollama pull qwen2.5:3b' }
}
if (Test-Path $ollama) {
    $models = & $ollama list 2>$null
    if (-not ($models -match 'qwen2.5:3b')) { Write-Host 'Pulling qwen2.5:3b (~1.9 GB, first run only)...'; & $ollama pull qwen2.5:3b }
}
if (-not (Test-Path sample_data\Employee_Handbook.pdf)) { .\.venv\Scripts\python scripts\generate_sample_data.py }

$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) { Fail "Port $Port is already in use. Stop the other program or run: scripts\start.ps1 -Port 8011" }

$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
Write-Host ''
Write-Host "KNOWVA AI:  http://127.0.0.1:$Port"
Write-Host "Swagger:    http://127.0.0.1:$Port/docs"
Write-Host '(bound to 127.0.0.1 only - not reachable from other machines)'
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port $Port
