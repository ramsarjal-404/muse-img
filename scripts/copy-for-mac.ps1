# Packs the project into dist\Muse-for-Mac.zip, without Windows packages, build results, or your library and settings.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$zip = Join-Path $root 'dist\Muse-for-Mac.zip'
New-Item -ItemType Directory -Force (Split-Path $zip) | Out-Null

# Only what is named here is packed, so private files in this folder can never end up in the zip.
$wanted = 'backend', 'desktop', 'extension', 'frontend', 'scripts', 'tests', 'pyproject.toml', '.env.example', '.gitattributes', '.gitignore', '.mcp.json',
          'README.md', 'AGENTS.md', 'ARCHITECTURE.md', 'CLAUDE.md', 'IMPLEMENTATION_PLAN.md', 'SKILL.md' | Where-Object { Test-Path (Join-Path $root $_) }
$skipped = 'node_modules', '__pycache__', '*.pyc', '*.egg-info', '.pytest_cache', 'backend/muse/webui', 'desktop/build', 'desktop/src-tauri/target', 'desktop/src-tauri/gen', '.env', '*.log' |
           ForEach-Object { '--exclude', $_ }
if (Test-Path $zip) { Remove-Item $zip }
& "$env:SystemRoot\System32\tar.exe" -a -c -f $zip @skipped -C $root @wanted
if ($LASTEXITCODE) { throw "Packing did not finish (code $LASTEXITCODE)" }
Write-Host "Copy this to your Mac: $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)" -ForegroundColor Green
