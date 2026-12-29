#!/usr/bin/env bash
# Build the package, install it in a clean environment, and use it like a new
# user would. This finds files that are missing from the package.
set -euo pipefail

repository=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fail() {
    echo "FAILED: $1" >&2
    exit 1
}

uv build --quiet --out-dir "$work/dist" "$repository"
uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$work"/dist/*.whl

mkdir "$work/project"
cd "$work/project"
agenttremor="$work/venv/bin/agenttremor"

"$agenttremor" init

# The starter agent has a mistake on purpose, so a threshold must be violated.
code=0
"$agenttremor" run hotel_booking.yaml --agent my_module:my_agent || code=$?
[ "$code" -eq 1 ] || fail "run exited with $code, expected 1"

"$agenttremor" report runs/*
grep -q "FALSE_SUCCESS" runs/*/report.html || fail "the report shows no verdict"
echo "Package check passed."
