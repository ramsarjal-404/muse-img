# Opens Muse: the desktop app if it has been built, otherwise your browser.
$root = Split-Path $PSScriptRoot
$app = Join-Path $root 'dist\Muse\Muse.exe'
if (Test-Path $app) { Start-Process $app; return }
& (Join-Path $root '.venv\Scripts\python.exe') -m muse serve --open
