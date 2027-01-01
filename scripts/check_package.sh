#!/usr/bin/env bash
# Build the package, install it in a clean environment, and use it like a new
# user would. This finds files that are missing from the package.
# Usage: check_package.sh [FOLDER]   (keeps the built files in a new FOLDER)
set -euo pipefail

repository=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fail() {
    echo "FAILED: $1" >&2
    exit 1
}

uv build --quiet --out-dir "$work/dist" "$repository"

# Look at what was really built: no private planning files.
files=$(tar -tzf "$work"/dist/*.tar.gz && python3 -m zipfile -l "$work"/dist/*.whl)
if grep -E 'CLAUDE|PLAN' <<<"$files"; then
    fail "the package contains private files"
fi

uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$work"/dist/*.whl

mkdir "$work/project"
(cd "$work/project" && bash "$repository/scripts/try_package.sh" "$work/venv/bin/agenttremor")

if [ $# -gt 0 ]; then
    mkdir "$1"  # must be new, so that no old files are published
    cp "$work"/dist/*.whl "$work"/dist/*.tar.gz "$1"
fi
echo "Package check passed."
