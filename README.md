# AgentTremor

*Shake your agent. See what really happened.*

AgentTremor breaks an AI agent's tools on purpose, then checks the real final
state to see whether the agent finished its job and told the truth about it.

For example, a booking is saved but its confirmation times out. The agent tries
again, creates a second booking and reports success. AgentTremor is being built
to reproduce that situation and catch the false report.

## Status

Early development. AgentTremor can load and validate scenario files and has the
rules for deciding a verdict, but it cannot run or test an agent yet. The command
line supports only `--version` and `--help`.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer.

```bash
uv sync                       # install dependencies
uv run pytest                 # tests
uv run ruff check .           # lint
uv run ruff format .          # format
uv run mypy src               # types
uv run agenttremor --help     # CLI
```

## Known limitations

These apply to the planned v0.1 design:

- The agent runs in the same Python process. This is not a security boundary, so
  only run agents you trust.
- Sandboxes are simplified models, not real services.
- One fault per run does not cover combined failures.
- Results depend on agents reporting status honestly in the structured format.

## License

[Apache-2.0](LICENSE)
