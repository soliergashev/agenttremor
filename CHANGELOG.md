# Changelog

## 0.2.0

The first release on PyPI.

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
- The trace records the final rows of every table.
- `--trials N` repeats every fault and shows 95% Wilson intervals, per fault and
  overall.
- False claims outside valid runs are a rate, compared with
  `max_false_success_rate`.
- Ctrl+C keeps the finished runs and marks the results as incomplete.
- Saved results use format 3. Results saved by development versions must be run again.
- `agenttremor compare` finds regressions between two results, and `agenttremor
  baseline` exports a baseline without agent messages.
- `agenttremor run --output` chooses where results are saved.
- A GitHub Action that checks an agent in pull requests.
