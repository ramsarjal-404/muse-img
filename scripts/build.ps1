# Builds the desktop app into dist\Muse, ready to run, and then an installer.
# Needs Rust (rustup.rs) and the Visual Studio C++ build tools.
param([switch]$NoInstaller)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
Set-Location $root
$env:NODE_OPTIONS = '--use-system-ca'
$cargo = Join-Path $env:USERPROFILE '.cargo\bin'
if (Test-Path $cargo) { $env:PATH = "$cargo;$env:PATH" }
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'Install Rust from rustup.rs, then run this again.' }

function Invoke-Step([string]$Name, [scriptblock]$Do) {
    Write-Host "`n$Name" -ForegroundColor Cyan
    & $Do
    if ($LASTEXITCODE) { throw "$Name did not finish (code $LASTEXITCODE)" }
}

$app = Join-Path $root 'dist\Muse'
if (Get-Process -Name Muse, muse-backend -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$app\*" }) { throw 'Close Muse first, then run this again.' }

Invoke-Step 'Building the interface' { npm --prefix frontend run build }
Invoke-Step 'Packaging the backend' { & .venv\Scripts\python.exe -m PyInstaller desktop\backend.spec --noconfirm --distpath desktop\build --workpath desktop\build\work --log-level WARN }
if (-not (Test-Path 'desktop\node_modules')) { Invoke-Step 'Installing the desktop tools' { npm --prefix desktop install --no-fund --no-audit } }
Invoke-Step 'Building the desktop window' { npm --prefix desktop run tauri build -- --no-bundle }

Write-Host "`nPutting the app together" -ForegroundColor Cyan
New-Item -ItemType Directory -Force $app | Out-Null
Copy-Item 'desktop\src-tauri\target\release\muse-desktop.exe' (Join-Path $app 'Muse.exe') -Force
robocopy 'desktop\build\muse-backend' (Join-Path $app 'backend') /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Copying the backend failed (code $LASTEXITCODE)" }
$global:LASTEXITCODE = 0
Write-Host "Ready to run: $app\Muse.exe" -ForegroundColor Green

if (-not $NoInstaller) {
    # The first run downloads the NSIS tool from GitHub, which some networks and antivirus programs block.
    try {
        Invoke-Step 'Building the installer' { npm --prefix desktop run tauri bundle }
        Get-ChildItem desktop\src-tauri\target\release\bundle\nsis\*.exe | ForEach-Object { Write-Host "Installer: $($_.FullName)" -ForegroundColor Green }
    } catch {
        Write-Warning "$_. The app in dist\Muse works without it. If NSIS could not be downloaded, allow release-assets.githubusercontent.com and run this again."
        $global:LASTEXITCODE = 0
    }
}
exit 0
