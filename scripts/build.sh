#!/bin/bash
# Builds the Mac app into dist/Muse.app, ready to run, and a disk image to copy to other Macs.
# Needs Rust (rustup.rs) and Apple's command line tools (xcode-select --install).
#   --no-dmg   only build the app
set -euo pipefail
cd "$(dirname "$0")/.."

dmg=yes
for option in "$@"; do
    case "$option" in
        --no-dmg) dmg=no ;;
        *) echo "Unknown option: $option" >&2; exit 2 ;;
    esac
done

step() { printf '\n\033[36m%s\033[0m\n' "$1"; }
stop() { printf '\n\033[31m%s\033[0m\n' "$1" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] || stop "This script is for a Mac. On Windows, use scripts\\build.ps1."
[ -x .venv/bin/python ] || stop "Run this first: bash scripts/setup.sh"
xcode-select -p >/dev/null 2>&1 || stop "Install Apple's command line tools with \"xcode-select --install\", then run this again."
export PATH="$HOME/.cargo/bin:$PATH:/opt/homebrew/bin:/usr/local/bin"
# Lets npm trust the certificates that macOS trusts. Node versions before 22.15 do not know the option and refuse to start with it.
if node --use-system-ca -e 0 2>/dev/null; then export NODE_OPTIONS=--use-system-ca; fi
command -v cargo >/dev/null || stop "Install Rust from rustup.rs, then run this again."
! pgrep -f "$PWD/dist/Muse.app/" >/dev/null || stop "Close Muse first, then run this again."

app=dist/Muse.app
backend=$app/Contents/Resources/backend

step "Building the interface"
npm --prefix frontend run build
step "Packaging the backend"
.venv/bin/python -m PyInstaller desktop/backend.spec --noconfirm --distpath desktop/build --workpath desktop/build/work --log-level WARN
if [ ! -d desktop/node_modules ]; then
    step "Installing the desktop tools"
    npm --prefix desktop install --no-fund --no-audit
fi
step "Building the window"
if [ "$(uname -m)" = arm64 ]; then oldest=14.0; else oldest=13.0; fi # what the vision runtime needs
npm --prefix desktop run tauri build -- --bundles app --config "{\"bundle\":{\"macOS\":{\"minimumSystemVersion\":\"$oldest\"}}}"

step "Putting the app together"
mkdir -p dist
rm -rf "$app"
ditto desktop/src-tauri/target/release/bundle/macos/Muse.app "$app"
# Copied here and not by Tauri, because the backend contains links between files that must stay links.
ditto desktop/build/muse-backend "$backend"
# Apple silicon only runs signed programs. "-" signs for this Mac without a developer account.
codesign --force --sign - "$app"
codesign --verify --strict "$app"
"$backend/muse-backend" --help >/dev/null || stop "The packaged backend does not start."
printf '\033[32m%s\033[0m\n' "Ready to run: $PWD/$app"

if [ $dmg = yes ]; then
    step "Building the disk image"
    stage=$(mktemp -d "${TMPDIR:-/tmp}/muse-dmg.XXXXXX")
    trap 'rm -rf "$stage"' EXIT
    ditto "$app" "$stage/Muse.app"
    ln -s /Applications "$stage/Applications"
    hdiutil create -volname Muse -srcfolder "$stage" -format UDZO -ov -quiet "dist/Muse-$(uname -m).dmg"
    printf '\033[32m%s\033[0m\n' "Disk image: $PWD/dist/Muse-$(uname -m).dmg"
fi
