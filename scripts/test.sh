#!/bin/bash
# Runs every test file at the same time and prints the output of those that fail.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] || { echo "Run this first: bash scripts/setup.sh" >&2; exit 1; }
out=$(mktemp -d "${TMPDIR:-/tmp}/muse-tests.XXXXXX")
trap 'rm -rf "$out"' EXIT

names=() pids=()
for file in tests/test_*.py; do
    name=$(basename "$file" .py)
    # A folder of its own for each file: parallel runs would otherwise clear each other's temporary files.
    .venv/bin/python -m pytest "$file" -q --basetemp "$out/$name" >"$out/$name.txt" 2>&1 &
    names+=("$name") pids+=("$!")
done
failed=0
for i in "${!pids[@]}"; do
    if wait "${pids[$i]}"; then
        printf '\033[32mpassed\033[0m  %s\n' "${names[$i]}"
    else
        failed=$((failed + 1))
        printf '\033[31mFAILED\033[0m  %s\n' "${names[$i]}"
        tail -n 60 "$out/${names[$i]}.txt"
    fi
done
exit "$failed"
