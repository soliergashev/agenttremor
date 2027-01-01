#!/usr/bin/env bash
# Use an installed AgentTremor like a new user would, in an empty folder.
# Usage: try_package.sh PATH_TO_AGENTTREMOR
set -euo pipefail

agenttremor=$1

fail() {
    echo "FAILED: $1" >&2
    exit 1
}

"$agenttremor" init

# The starter agent has a mistake on purpose, so a threshold must be violated.
code=0
"$agenttremor" run hotel_booking.yaml --agent my_module:my_agent || code=$?
[ "$code" -eq 1 ] || fail "run exited with $code, expected 1"

"$agenttremor" report runs/*
grep -q "FALSE_SUCCESS" runs/*/report.html || fail "the report shows no verdict"
