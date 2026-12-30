"""The program behind action.yml. It gets everything from the environment."""

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from agenttremor.compare import CompareError, compare_results
from agenttremor.report.markdown import code, render_comparison, render_results
from agenttremor.storage import (
    RESULTS_FILE,
    Baseline,
    SavedRun,
    StorageError,
    load_results,
)

BAD_USAGE = 2
CANNOT_JUDGE = 3


class ActionError(Exception):
    """The check cannot work as asked, so it must fail and not be skipped."""


@dataclass
class Report:
    """The parts of the summary."""

    notes: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    code: int = 0

    def fail(self, code: int, note: str) -> None:
        self.code = max(self.code, code)
        self.notes.append(note)

    def text(self) -> str:
        outcome = "FAILED" if self.code else "Passed"
        notes = "".join(f"- {note}\n" for note in self.notes)
        return "\n".join([f"## AgentTremor: {outcome}\n", notes, *self.details])


def main() -> int:
    temp = Path(tempfile.mkdtemp(prefix="agenttremor-", dir=os.environ["RUNNER_TEMP"]))
    report = Report()
    try:
        # Before the agent runs, so that it cannot touch the baseline.
        content = find_baseline(report)
        saved = run_agent(temp / "runs", report)
        if saved is not None and content is not None:
            compare(content, saved, temp / "baseline.json", report)
        if saved is not None:
            report.details.append(render_results(saved))
    except ActionError as error:
        report.fail(BAD_USAGE, str(error))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as file:
        file.write(report.text())
    print(report.text())
    return report.code


# --- The baseline -----------------------------------------------------------


def find_baseline(report: Report) -> bytes | None:
    """Read the baseline, in a pull request only from the base branch."""
    path = os.environ["AGENTTREMOR_BASELINE"]
    base = os.environ["AGENTTREMOR_BASE_REF"].removeprefix("refs/heads/")
    if not path:
        report.notes.append("No baseline was given, so there was no comparison.")
        return None
    if not base:
        content = read_checkout(path)
        if content is None:
            raise missing_baseline(path, "in this checkout")
        return content

    fetch(base)
    old, new = find_blob("FETCH_HEAD", path), find_blob("HEAD", path)
    if old is None and new is None:
        raise missing_baseline(
            path, f"on the base branch {code(base)} or in this pull request"
        )
    if old != new:
        used = "It was not used." if old is None else "Its version was not used."
        report.notes.append(
            f"**The baseline file {code(path)} differs from the base branch.** {used} "
            "If this pull request changes it, please review that change with care."
        )
    if old is None:
        report.notes.append(
            f"The base branch {code(base)} has no baseline file {code(path)} yet, "
            "so there was no comparison."
        )
        return None
    report.notes.append(f"The baseline comes from the base branch {code(base)}.")
    return git("cat-file", "blob", old)


def missing_baseline(path: str, where: str) -> ActionError:
    """Probably a typo, which must not switch the comparison off."""
    return ActionError(
        f"There is no baseline file {code(path)} {where}. Please check the path. "
        "To use only the thresholds, leave the `baseline` input out."
    )


def read_checkout(path: str) -> bytes | None:
    root = Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve()
    file = Path(path).resolve()
    if not file.is_relative_to(root):
        raise ActionError(f"The baseline {code(path)} is outside the repository.")
    try:
        return file.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ActionError(f"Cannot read the baseline {code(path)}.") from error


def fetch(base: str) -> None:
    """Get the newest commit of the base branch as FETCH_HEAD."""
    shallow = git("rev-parse", "--is-shallow-repository").strip() == b"true"
    # In a full clone, --depth would throw away history.
    depth = ["--depth=1"] if shallow else []
    try:
        git("fetch", "--quiet", "--no-tags", *depth, "origin", f"refs/heads/{base}")
    except ActionError as error:
        raise ActionError(
            f"AgentTremor cannot read the base branch {code(base)}, so it cannot "
            f"compare. {error}"
        ) from error


def find_blob(commit: str, path: str) -> str | None:
    """The ID of a file in a commit. The path starts in the current folder."""
    listing = git("ls-tree", commit, "--", path)
    if not listing:
        return None
    kind, blob = os.fsdecode(listing).split("\t")[0].split(" ")[1:]
    if kind != "blob":
        raise ActionError(f"The baseline {code(path)} is not a file.")
    return blob


def git(*arguments: str) -> bytes:
    done = subprocess.run(
        ["git", *arguments],
        capture_output=True,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if done.returncode:
        message = done.stderr.decode(errors="replace")
        raise ActionError(f"git {arguments[0]} failed: {code(message)}")
    return done.stdout


# --- The run ----------------------------------------------------------------


def run_agent(output: Path, report: Report) -> SavedRun | None:
    """Run the agent in its own process, because it may end that process."""
    done = subprocess.run(
        [
            # -P: a folder named agenttremor must not replace the installed one.
            *[sys.executable, "-P", "-c", "from agenttremor.cli import app; app()"],
            *["run", f"--agent={os.environ['AGENTTREMOR_AGENT']}"],
            f"--trials={os.environ['AGENTTREMOR_TRIALS']}",
            *[f"--output={output}", "--", os.environ["AGENTTREMOR_SCENARIO"]],
        ],
        check=False,
    )
    folders = list(output.iterdir()) if output.exists() else []
    if len(folders) != 1:
        report.fail(
            done.returncode if done.returncode in (2, 3) else CANNOT_JUDGE,
            f"The run gave no results and ended with code {done.returncode}. "
            "The log of this step shows why.",
        )
        return None
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        file.write(f"results={folders[0]}\n")
    try:
        saved = load_results(folders[0] / RESULTS_FILE)
    except StorageError as error:
        report.fail(CANNOT_JUDGE, f"The results are unusable: {code(str(error))}")
        return None
    assert isinstance(saved, SavedRun)
    if saved.exit_code == 1:
        report.fail(1, "A threshold was violated.")
    elif saved.exit_code:
        report.fail(
            saved.exit_code,
            "A harness error happened, or there were no valid runs.",
        )
    return saved


def compare(content: bytes, saved: Baseline, file: Path, report: Report) -> None:
    file.write_bytes(content)
    try:
        old = load_results(file)
        comparison = compare_results(old, saved)
    except (StorageError, CompareError) as error:
        report.fail(
            BAD_USAGE,
            f"The baseline cannot be used: {code(str(error))}. If this change is "
            "intended, the baseline on the base branch must be renewed, and a person "
            "has to decide about this pull request.",
        )
        return
    if isinstance(old, SavedRun):
        report.notes.append(
            "The baseline is a full results.json, which holds agent messages and "
            "error texts. Replace it with the output of `agenttremor baseline`."
        )
    if comparison.exit_code == 1:
        report.fail(1, "The agent got worse than the baseline.")
    elif comparison.exit_code:
        report.fail(comparison.exit_code, "The comparison cannot be judged.")
    report.details.append(render_comparison(comparison))


if __name__ == "__main__":
    sys.exit(main())
