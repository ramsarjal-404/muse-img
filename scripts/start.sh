#!/bin/bash
# Opens Muse on a Mac: the app if it has been built, otherwise your browser. "--browser" always uses the browser.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -d dist/Muse.app ] && [ "${1:-}" != --browser ]; then exec open dist/Muse.app; fi
[ -x .venv/bin/python ] || { echo "Run this first: bash scripts/setup.sh" >&2; exit 1; }
exec .venv/bin/python -m muse serve --open
