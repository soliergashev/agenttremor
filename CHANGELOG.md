# Changelog

## Unreleased

- Project skeleton with `agenttremor --version` and `agenttremor --help`.
- Scenario files are loaded and validated, with errors that name each bad field.
- Verdict rules that combine an agent's report with the check results.
- Hotel sandbox with four tools and idempotency keys.
- Checks run through a separate read-only connection, and cannot depend on the
  clock, the time zone or random values.
- Six faults, and a trace of what really happened in each tool call.
- Runner, metrics, thresholds and three scripted example agents.
- `agenttremor init` and `agenttremor run`.
