#!/usr/bin/env bash
# Install an exact published version in a clean environment and use it like a new
# user would. Usage: check_published.sh pypi|testpypi VERSION
set -euo pipefail

index=$1
version=$2
repository=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python3 -m venv "$work/venv"
# --isolated ignores pip settings of this computer, such as another index.
pip=("$work/venv/bin/python" -m pip --isolated --disable-pip-version-check)

case $index in
pypi)
    install=("${pip[@]}" install --quiet --no-cache-dir "agenttremor==$version")
    ;;
testpypi)
    # Anyone can upload a package with any name to TestPyPI. So the dependencies
    # come from PyPI first, and only AgentTremor itself comes from TestPyPI.
    "$work/venv/bin/python" - "$repository/pyproject.toml" >"$work/needs.txt" <<'PYTHON'
import sys, tomllib
with open(sys.argv[1], "rb") as file:
    print(*tomllib.load(file)["project"]["dependencies"], sep="\n")
PYTHON
    "${pip[@]}" install --quiet -r "$work/needs.txt"
    install=("${pip[@]}" install --quiet --no-cache-dir --no-deps --index-url https://test.pypi.org/simple/ "agenttremor==$version")
    ;;
*)
    echo "Use pypi or testpypi, not '$index'." >&2
    exit 2
    ;;
esac

# A new version can take a few minutes to appear.
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    "${install[@]}" && break
    if [ "$attempt" -eq 10 ]; then
        echo "FAILED: cannot install agenttremor $version from $index" >&2
        exit 1
    fi
    sleep "${RETRY_SECONDS:-30}"
done
"${pip[@]}" check

agenttremor="$work/venv/bin/agenttremor"
[ "$("$agenttremor" --version)" = "agenttremor $version" ] || {
    echo "FAILED: a different version was installed" >&2
    exit 1
}
mkdir "$work/project"
(cd "$work/project" && bash "$repository/scripts/try_package.sh" "$agenttremor")
echo "agenttremor $version from $index works."
