# Prepares Muse to run from source. Safe to run again: finished steps are quick.
param([switch]$SkipModel, [switch]$SkipBrowser)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
Set-Location $root
$env:NODE_OPTIONS = '--use-system-ca'

function Invoke-Step([string]$Name, [scriptblock]$Do) {
    Write-Host "`n$Name" -ForegroundColor Cyan
    & $Do
    if ($LASTEXITCODE) { throw "$Name did not finish (code $LASTEXITCODE)" }
}

$python = Get-Command py, python -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $python) { throw 'Install Python 3.12 or later from python.org, then run this again.' }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'Install Node.js 22.15 or later from nodejs.org, then run this again.' }

if (-not (Test-Path '.venv')) { Invoke-Step 'Creating the Python environment' { & $python.Source -m venv .venv } }
$py = Join-Path $root '.venv\Scripts\python.exe'
Invoke-Step 'Installing Python packages' { & $py -m pip install --quiet --disable-pip-version-check --use-feature=truststore -e '.[dev]' }
Invoke-Step 'Installing interface packages' { npm --prefix frontend install --no-fund --no-audit }
Invoke-Step 'Building the interface' { npm --prefix frontend run build }
if (-not $SkipBrowser) { Invoke-Step 'Installing the research browser' { & $py -m muse browser } }
if (-not $SkipModel) { Invoke-Step 'Downloading the vision model' { & $py -m muse model } }
Write-Host "`nReady. Start Muse with: powershell -ExecutionPolicy Bypass -File scripts\start.ps1" -ForegroundColor Green
