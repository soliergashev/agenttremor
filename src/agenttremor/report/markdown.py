"""Short Markdown summaries, for example for a GitHub workflow run.

They never contain agent messages. Names from files are only shown as code, where
Markdown, HTML, links and mentions have no effect.
"""

from collections.abc import Iterator

from agenttremor.compare import Change, Comparison
from agenttremor.report.metric_rows import (
    comparison_outcome,
    difference_text,
    fault_rate,
    metric_rows,
    notices,
)
from agenttremor.report.text import show_invisible
from agenttremor.storage import Baseline, SavedRun


def render_comparison(comparison: Comparison) -> str:
    return "\n".join(_comparison_lines(comparison)) + "\n"


def render_results(saved: SavedRun) -> str:
    """The metrics of one saved run."""
    return "\n".join(_result_lines(saved)) + "\n"


def code(text: str) -> str:
    """Show any text as code, on one line, also inside a table."""
    line = " ".join(show_invisible(text).split())
    # These two would end the code or the table cell.
    line = line.replace("`", r"\x60").replace("|", r"\x7c")
    return f"`{line or '-'}`"


def _comparison_lines(comparison: Comparison) -> Iterator[str]:
    yield "### Comparison with the baseline"
    yield ""
    yield f"**{comparison_outcome(comparison)}**"
    yield ""
    if comparison.problems:
        yield from (f"- {code(problem)}" for problem in comparison.problems)
        yield ""
    yield "| | Run ID | Date | Agent | Trials |"
    yield "|---|---|---|---|---|"
    yield _identity("Baseline", comparison.old)
    yield _identity("New", comparison.new)
    yield ""
    several = comparison.old.trials > 1
    difference = " Difference (95% interval) |" if several else ""
    yield f"| Fault | Rate | Baseline | New |{difference} Result |"
    yield "|---|---|---|---|---|" + ("---|" if several else "")
    for item in comparison.changes:
        bold = "**" if item.change is Change.REGRESSION else ""
        cells = [
            "all" if item.fault_id is None else code(item.fault_id),
            item.rate,
            fault_rate(item.old.count, item.old.total, None),
            fault_rate(item.new.count, item.new.total, None),
            *([difference_text(item.difference)] if several else []),
            f"{bold}{item.change}{bold}",
        ]
        yield f"| {' | '.join(cells)} |"
    yield ""


def _identity(label: str, result: Baseline) -> str:
    date = f"{result.started_at:%Y-%m-%d %H:%M} UTC"
    return (
        f"| {label} | {code(result.run_id)} | {date} | {code(result.agent)} "
        f"| {result.trials} |"
    )


def _result_lines(saved: SavedRun) -> Iterator[str]:
    yield f"### Results for {code(saved.scenario.name)}"
    yield ""
    for notice in notices(saved.scenario, saved.trials, saved.complete, saved.runs):
        yield f"**{notice}**"
        yield ""
    yield "| Metric | Result |"
    yield "|---|---|"
    rows = metric_rows(
        saved.metrics,
        saved.scenario.thresholds,
        saved.threshold_violations,
        saved.runs,
    )
    yield from (f"| {label} | {text} |" for label, text in rows)
    yield ""
