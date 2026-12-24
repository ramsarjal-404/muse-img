#!/bin/bash
# Prepares Muse to run from source on a Mac. Safe to run again: finished steps are quick.
# Works with the bash 3.2 that comes with macOS.
#   --skip-model     do not download the vision model (about 820 MB)
#   --skip-browser   do not download the research browser
set -euo pipefail
cd "$(dirname "$0")/.."

skip_model=no skip_browser=no
for option in "$@"; do
    case "$option" in
        --skip-model) skip_model=yes ;;
        --skip-browser) skip_browser=yes ;;
        *) echo "Unknown option: $option" >&2; exit 2 ;;
    esac
done

step() { printf '\n\033[36m%s\033[0m\n' "$1"; }
stop() { printf '\n\033[31m%s\033[0m\n' "$1" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] || stop "This script is for a Mac. On Windows, use scripts\\setup.ps1."

# The vision runtime is published for macOS 14 or later on Apple silicon, and for Intel only up to Python 3.13.
# "sysctl" tells the real processor, even in a terminal that runs under Rosetta.
macos=$(sw_vers -productVersion)
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ]; then
    [ "$(uname -m)" = arm64 ] || stop "This terminal runs under Rosetta. In the Finder, choose Get Info on your terminal app, turn off \"Open using Rosetta\", and start it again."
    newest=14 oldest_macos=14
else
    newest=13 oldest_macos=13
fi
[ "${macos%%.*}" -ge "$oldest_macos" ] || stop "Muse needs macOS $oldest_macos or later on this Mac. This is macOS $macos."

if [ ! -x .venv/bin/python ] && [ -d .venv/Scripts ] || [ -d frontend/node_modules/@rolldown/binding-win32-x64-msvc ]; then
    stop "This folder still holds packages for Windows. Remove them, then run this again:
  rm -rf .venv frontend/node_modules desktop/node_modules"
fi

# Terminals started in unusual ways miss the places where Homebrew and python.org put programs.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
# Lets npm trust the certificates that macOS trusts. Node versions before 22.15 do not know the option and refuse to start with it.
if node --use-system-ca -e 0 2>/dev/null; then export NODE_OPTIONS=--use-system-ca; fi

fits() { "$1" -c "import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, $newest))" 2>/dev/null; }
if [ -x .venv/bin/python ]; then
    fits .venv/bin/python || stop "The .venv folder uses a Python version that Muse cannot use on this Mac. Remove it with \"rm -rf .venv\", then run this again."
else
    python=
    for name in python3.13 python3.12 python3.14 python3; do
        if command -v "$name" >/dev/null && fits "$name"; then python=$(command -v "$name"); break; fi
    done
    [ -n "$python" ] || stop "Install Python 3.13 from python.org (or with \"brew install python@3.13\"), then run this again."
    step "Creating the Python environment"
    "$python" -m venv .venv
fi
command -v npm >/dev/null || stop "Install Node.js 22 or later from nodejs.org (or with \"brew install node\"), then run this again."

step "Installing Python packages"
.venv/bin/python -m pip install --quiet --disable-pip-version-check --use-feature=truststore -e '.[dev]'
# .mcp.json and the notes for coding agents name the Windows path. This link makes it work here too.
mkdir -p .venv/Scripts
ln -sf ../bin/python .venv/Scripts/python.exe

step "Installing interface packages"
npm --prefix frontend install --no-fund --no-audit
step "Building the interface"
npm --prefix frontend run build
if [ $skip_browser = no ]; then step "Installing the research browser"; .venv/bin/python -m muse browser; fi
if [ $skip_model = no ]; then step "Downloading the vision model"; .venv/bin/python -m muse model; fi

command -v git >/dev/null && xcode-select -p >/dev/null 2>&1 || echo "
Note: GitHub sync needs git. Install it with \"xcode-select --install\"."
printf '\n\033[32m%s\033[0m\n' "Ready. Start Muse with: bash scripts/start.sh"
