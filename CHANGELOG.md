# Changelog

## Unreleased

- Project skeleton with `agenttremor --version` and `agenttremor --help`.
- Scenario files are loaded and validated, with errors that name each bad field.
- Verdict rules that combine an agent's report with the check results.
- Hotel sandbox with four tools and idempotency keys.
- Checks run through a separate read-only connection, and cannot use random or
  date/time functions.
- Six faults that hit the Nth accepted call to a tool, and a trace of what really happened in each tool call.
- Runner, metrics (including false claims outside valid runs), thresholds and three scripted example agents.
- `agenttremor init` and `agenttremor run`.
- `agenttremor report` creates an offline HTML page from saved results.
- The trace records the final rows of every table. Saved results use format 2, so
  older results must be run again.
