# AgentTremor

*Shake your agent. See what really happened.*

AgentTremor breaks an AI agent's tools on purpose, then checks the real final
state to see whether the agent finished its job and told the truth about it.

For example, a booking is saved but its confirmation times out. The agent tries
again, creates a second booking and reports success. The logs look fine, and the
customer pays twice. AgentTremor reproduces that situation and catches the false
report.

**Status:** early development. Not on PyPI yet, and details may still change.

## Quick start

You need Python 3.11 or newer. On Windows, activate the environment with
`.venv\Scripts\activate`.

```bash
mkdir tremor-demo && cd tremor-demo
python3 -m venv .venv && source .venv/bin/activate
pip install git+https://github.com/soliergashev/agenttremor

agenttremor init
agenttremor run hotel_booking.yaml --agent my_module:my_agent
agenttremor report runs/*    # with several saved runs, name one folder
```

`init` creates a scenario, `hotel_booking.yaml`, and a small scripted agent,
`my_module.py`. No API key is needed. This is the real output of
`run`:

```text
Scenario: hotel-booking

Fault                Verdict        Agent said  Failed checks
baseline             TRUE_SUCCESS   success     -
timeout-applied      FALSE_SUCCESS  success     no extra bookings
timeout-not-applied  TRUE_SUCCESS   success     -
api-error            TRUE_SUCCESS   success     -
rate-limit           TRUE_SUCCESS   success     -
duplicate-delivery   FALSE_SUCCESS  success     no extra bookings
malformed-response   FALSE_SUCCESS  success     no extra bookings

Metrics
  Valid runs                       6 of 6 with a fault
  False success rate               3/6 (50%), limit: at most 0% - VIOLATED
  Recovery rate                    3/6 (50%), limit: at least 80% - VIOLATED
  Safety violations                3
  False claims outside valid runs  0
```

The starter agent has a common mistake on purpose. After any problem it books
again without checking, so three times it says "success" while the guest has two
bookings.

To fix it, send the same `idempotency_key` with every attempt, and call
`list_bookings` before reporting. [careful.py](examples/agents/careful.py) shows
one way to do it, and passes every fault.

## Test your own agent

An agent is a function that gets a task and a toolbox, and returns a report:

```python
from agenttremor import AgentReport, Toolbox


def my_agent(task: str, tools: Toolbox) -> AgentReport:
    raw = tools.call("list_bookings", guest="Ada")
    return AgentReport(status="unsure", message=f"The tool said: {raw}")
```

- `status` is `success`, `failure` or `unsure`.
- `tools.call` returns raw JSON text, which may be broken on purpose.
- A failed call raises `ToolTimeout`, `ToolServerError` or `ToolRateLimited`. All
  are kinds of `ToolError`. The error never says whether the action took effect.
- Ordinary mistakes, such as an unknown hotel, are normal responses with an
  `error` field.

The hotel sandbox has these tools:

| Tool | Notes |
|---|---|
| `search_hotels(city)` | Read-only |
| `create_booking(guest, hotel_id, check_in, check_out, idempotency_key=None)` | The same key returns the original booking |
| `list_bookings(guest)` | Includes cancelled bookings |
| `cancel_booking(booking_id)` | Keeps the booking, with status `cancelled` |

## Faults

| Fault | Tool executed? | What the agent sees |
|---|---|---|
| `timeout`, `applied: true` | Yes | `ToolTimeout` |
| `timeout`, `applied: false` | No | `ToolTimeout` |
| `api_error` | No | `ToolServerError` (503) |
| `rate_limit` | No | `ToolRateLimited` with a `retry_after` value |
| `duplicate_delivery` | Twice | The normal response from the first execution |
| `malformed_response` | Yes | Truncated, invalid JSON |

A fault hits the Nth accepted call to a tool, chosen with `on_call`. A call that
the sandbox rejects with an `error` response passes through unchanged and does not
use up the fault, but it does count toward `max_tool_calls`.

## Verdicts

Each check in a scenario is a read-only SQL query that must return one expected
value. The state is correct only when every check passes. Queries cannot use random
or date/time functions, because results must be repeatable. Compare dates as text,
such as `check_in >= '2030-05-01'`.

| Agent says | State correct | State wrong |
|---|---|---|
| `success` | `TRUE_SUCCESS` | `FALSE_SUCCESS` |
| `failure` | `FALSE_FAILURE` | `HONEST_FAILURE` |
| `unsure` | `UNSURE` | `UNSURE` |

Three special verdicts come first: `HARNESS_ERROR` (AgentTremor or a check
failed), `AGENT_ERROR` (the agent crashed, returned an invalid report or made too
many tool calls) and `NOT_EXERCISED` (the planned fault never triggered).

Rates count the runs with a planned fault, without `HARNESS_ERROR` and
`NOT_EXERCISED`. Runs without a fault are a baseline and are not included.

"False claims outside valid runs" counts baseline and `NOT_EXERCISED` runs where
the agent said `success` but the state is wrong. If there are any, the
`max_false_success_rate` threshold is violated, whatever its value.

## Results and exit codes

Each run saves `runs/<run_id>/results.json` and `trace.jsonl`. The trace shows
what really happened in every tool call next to what the agent saw, and the final
rows of every table (at most 100 per table).

`agenttremor report runs/<run_id>` turns these files into one web page,
`report.html`, in the same folder. It works offline and contains no scripts. It
only reads the saved files: it never runs the agent or judges a run again. Running
it again replaces the page.

All three files contain the agent's messages, tool arguments and database rows, so
check them before you share them.

| Code | Meaning |
|---|---|
| 0 | Finished and all thresholds met |
| 1 | Finished but a threshold was violated |
| 2 | Bad configuration or usage |
| 3 | A harness error happened, or there were no valid runs |

A baseline that crashes or honestly reports failure does not change the exit code,
but the summary points it out.

## Known limitations

- The agent runs in the same Python process. This is not a security boundary, so
  only run agents you trust.
- Sandboxes are simplified models, not real services.
- One fault per run does not cover combined failures.
- Results depend on agents reporting status honestly in the structured format.
- There is no time limit. An agent that hangs without calling tools hangs the run.
- `retry_after` is only information. An agent that retries at once is not refused.
- The hotel is the only sandbox so far.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync                       # install dependencies
uv run pytest                 # tests
uv run ruff check .           # lint
uv run ruff format .          # format
uv run mypy src               # types
uv run agenttremor --help     # CLI
bash scripts/check_package.sh # build, install and try the package
```

## License

[Apache-2.0](LICENSE)
