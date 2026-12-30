"""Tests for the GitHub Action, in real git repositories without a network."""

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from agenttremor.models import Scenario
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import load_scenario
from agenttremor.storage import load_results, save_baseline, save_run
from examples.agents.careful import careful
from examples.agents.naive import naive

ROOT = Path(__file__).parent.parent
STARTED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
SCENARIO = "hotel_booking.yaml"
CAREFUL = "agents.careful:careful"
NAIVE = "agents.naive:naive"


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(
        [
            *["git", "-c", "user.name=Test", "-c", "user.email=test@example.com"],
            *["-c", "commit.gpgsign=false", *arguments],
        ],
        cwd=folder,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def write_baseline(folder: Path, target: Path, agent: Agent, **changes: object) -> str:
    scenario: Scenario = load_scenario(ROOT / "examples/scenarios/hotel_booking.yaml")
    result = run_scenario(scenario.model_copy(update=changes), agent)
    saved = save_run(result, "a:b", STARTED, folder)
    save_baseline(load_results(saved / "results.json"), target)
    return saved.name


@dataclass
class Outcome:
    code: int
    summary: str
    log: str
    results: str


@dataclass
class Project:
    """A clone, as on GitHub, whose origin has the branch `main`."""

    folder: Path
    origin: Path
    temp: Path

    def commit(self, message: str = "change") -> None:
        git(self.folder, "add", "-A")
        git(self.folder, "commit", "-q", "--allow-empty", "-m", message)

    def push_main(self) -> None:
        self.commit()
        git(self.folder, "push", "-q", "origin", "HEAD:refs/heads/main")

    def baseline(self, agent: Agent, **changes: object) -> str:
        target = self.folder / "baseline.json"
        return write_baseline(self.temp, target, agent, **changes)

    def act(self, **inputs: str) -> Outcome:
        """Run the Action's program. Without `base_ref` it is a push."""
        summary, output = self.temp / "summary.md", self.temp / "output.txt"
        for path in (summary, output):
            path.write_text("")
        settings = {
            "scenario": SCENARIO,
            "agent": CAREFUL,
            "trials": "1",
            "baseline": "baseline.json",
            "base_ref": "",
            **inputs,
        }
        done = subprocess.run(
            [sys.executable, ROOT / "scripts/action.py"],
            cwd=self.folder,
            capture_output=True,
            text=True,
            check=False,
            env={
                **{k: v for k, v in os.environ.items() if not k.startswith("GIT")},
                **{f"AGENTTREMOR_{k.upper()}": v for k, v in settings.items()},
                "GITHUB_STEP_SUMMARY": str(summary),
                "GITHUB_OUTPUT": str(output),
                "RUNNER_TEMP": str(self.temp),
            },
        )
        return Outcome(
            done.returncode,
            summary.read_text(encoding="utf-8"),
            done.stdout + done.stderr,
            output.read_text(),
        )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    origin, folder, temp = (tmp_path / name for name in ("origin", "work", "temp"))
    temp.mkdir()
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", "-b", "topic", str(folder))
    git(folder, "remote", "add", "origin", str(origin))
    shutil.copy(ROOT / "examples/scenarios" / SCENARIO, folder)
    shutil.copytree(
        ROOT / "examples/agents",
        folder / "agents",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return Project(folder, origin, temp)


def test_good_and_bad_pull_requests(project: Project) -> None:
    run_id = project.baseline(careful)
    project.push_main()
    good = project.act(base_ref="main")
    assert good.code == 0, good.log
    assert run_id in good.summary
    assert "2030-01-02 03:04 UTC" in good.summary
    assert "No regression" in good.summary
    assert "differs from the base branch" not in good.summary

    bad = project.act(base_ref="main", agent=NAIVE)
    assert bad.code == 1, bad.log
    assert "REGRESSION" in bad.summary
    assert "VIOLATED" in bad.summary
    folder = Path(bad.results.strip().removeprefix("results="))
    assert (folder / "results.json").exists() and (folder / "trace.jsonl").exists()


@pytest.mark.parametrize("change", ["replace", "delete"])
def test_a_pull_request_cannot_choose_its_baseline(
    project: Project, change: str
) -> None:
    good = project.baseline(careful)
    project.push_main()
    if change == "delete":
        (project.folder / "baseline.json").unlink()
        weak = "nothing"
    else:
        weak = project.baseline(naive)
    project.commit()
    result = project.act(base_ref="main", agent=NAIVE)
    assert result.code == 1, result.log
    assert "REGRESSION" in result.summary
    assert good in result.summary and weak not in result.summary
    assert "differs from the base branch" in result.summary
    # The base branch may have moved on, so the pull request may be innocent.
    assert "This pull request changes" not in result.summary


def test_base_branch_without_a_baseline(project: Project) -> None:
    project.push_main()
    project.baseline(careful)
    project.commit()
    first = project.act(base_ref="main")
    assert first.code == 0, first.log
    assert "no comparison" in first.summary
    assert "differs from the base branch" in first.summary
    # The thresholds still count.
    assert project.act(base_ref="main", agent=NAIVE).code == 1


@pytest.mark.parametrize("base_ref", ["main", "refs/heads/main", ""])
def test_missing_baseline_file_fails(project: Project, base_ref: str) -> None:
    project.baseline(careful)
    project.push_main()
    result = project.act(base_ref=base_ref, baseline="basline.json")
    assert result.code == 2, result.log
    assert "There is no baseline file `basline.json`" in result.summary
    assert "no comparison" not in result.summary


def test_no_baseline_at_all(project: Project) -> None:
    project.commit()
    result = project.act(baseline="")
    assert result.code == 0, result.log
    assert "no comparison" in result.summary


def test_unreadable_base_branch_is_never_skipped(project: Project) -> None:
    project.baseline(careful)
    project.commit()  # not pushed, so the origin has no main
    result = project.act(base_ref="main")
    assert result.code == 2
    assert "cannot read the base branch" in result.summary
    assert "no comparison" not in result.summary


def test_push_uses_the_checkout(project: Project) -> None:
    project.baseline(careful)
    project.commit()
    result = project.act(agent=NAIVE)
    assert result.code == 1, result.log
    assert "REGRESSION" in result.summary


def test_merge_queue_reads_the_base_branch(project: Project) -> None:
    project.baseline(careful)
    project.push_main()
    project.baseline(naive)
    project.commit()
    result = project.act(base_ref="refs/heads/main", agent=NAIVE)
    assert result.code == 1, result.log
    assert "REGRESSION" in result.summary


def test_shallow_and_full_clones_stay_as_they_are(
    project: Project, tmp_path: Path
) -> None:
    project.baseline(careful)
    project.push_main()
    project.commit("two")
    project.push_main()
    assert project.act(base_ref="main").code == 0
    assert git(project.folder, "rev-parse", "--is-shallow-repository") == "false\n"

    url = f"file://{project.origin}"
    git(tmp_path, "clone", "-q", "--depth=1", "-b", "main", url, "shallow")
    shallow = Project(tmp_path / "shallow", project.origin, project.temp)
    result = shallow.act(base_ref="main")
    assert result.code == 0, result.log
    assert "No regression" in result.summary


def test_working_directory_inside_the_repository(project: Project) -> None:
    project.baseline(careful)
    inner = project.folder / "inner"
    inner.mkdir()
    for name in ("agents", SCENARIO, "baseline.json"):
        shutil.move(project.folder / name, inner / name)
    project.push_main()
    inside = Project(inner, project.origin, project.temp)
    result = inside.act(base_ref="main")
    assert result.code == 0, result.log
    assert "No regression" in result.summary


@pytest.mark.parametrize("path", ["../baseline.json", "/etc/passwd"])
def test_baseline_outside_the_repository_is_refused(
    project: Project, path: str
) -> None:
    project.push_main()
    for base_ref in ("", "main"):
        result = project.act(base_ref=base_ref, baseline=path)
        assert result.code == 2
        assert "no comparison" not in result.summary


def test_changed_scenario_does_not_switch_the_check_off(project: Project) -> None:
    project.baseline(careful)
    project.push_main()
    text = (project.folder / SCENARIO).read_text()
    (project.folder / SCENARIO).write_text(text.replace("0.0", "1.0"))
    project.baseline(naive)
    project.commit()
    result = project.act(base_ref="main")
    assert result.code == 2, result.log
    assert "different scenarios" in result.summary


def test_full_results_as_a_baseline_give_a_warning(project: Project) -> None:
    scenario = load_scenario(project.folder / SCENARIO)
    full = save_run(run_scenario(scenario, careful), "a:b", STARTED, project.temp)
    shutil.copy(full / "results.json", project.folder / "baseline.json")
    project.commit()
    result = project.act()
    assert result.code == 0, result.log
    assert "agent messages" in result.summary
    project.baseline(careful)
    assert "agent messages" not in project.act().summary


def test_bad_inputs_fail_and_run_nothing_else(project: Project) -> None:
    project.commit()
    marker = project.folder / "marker"
    for inputs in (
        {"agent": f"$(touch {marker})"},
        {"agent": "--help"},
        {"scenario": "--help"},
        {"scenario": f"; touch {marker}"},
        {"trials": "0"},
        {"trials": f"1; touch {marker}"},
        {"base_ref": f"--upload-pack=touch {marker}", "baseline": "baseline.json"},
    ):
        result = project.act(**{"baseline": "", **inputs})
        assert result.code == 2, (inputs, result.log)
        assert result.summary, inputs
    assert not marker.exists()


def test_project_folder_cannot_replace_agenttremor(project: Project) -> None:
    fake = project.folder / "agenttremor"
    fake.mkdir()
    (fake / "__init__.py").write_text("raise SystemExit('the wrong agenttremor')\n")
    project.baseline(careful)
    project.commit()
    result = project.act()
    assert result.code == 0, result.log
    assert "the wrong agenttremor" not in result.log


def test_agent_that_ends_the_program(project: Project) -> None:
    (project.folder / "abrupt.py").write_text(
        "import os\ndef agent(task, tools):\n    os._exit(0)\n"
    )
    project.baseline(careful)
    project.commit()
    result = project.act(agent="abrupt:agent")
    assert result.code == 3, result.log
    assert "no results" in result.summary


# --- action.yml and the workflows -------------------------------------------


def test_action_file_is_safe() -> None:
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    action = yaml.safe_load(text)
    steps = action["runs"]["steps"]
    assert action["runs"]["using"] == "composite"
    for step in steps:
        assert "uses" not in step
        assert "${{" not in step["run"]  # inputs must not become shell code
    assert '"$GITHUB_ACTION_PATH"' in steps[0]["run"]
    names = {name for step in steps for name in step.get("env", {})}
    assert names == {
        f"AGENTTREMOR_{name}"
        for name in ("SCENARIO", "AGENT", "TRIALS", "BASELINE", "BASE_REF")
    }


def test_workflows_pin_other_actions_and_only_read() -> None:
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert yaml.safe_load(text)["permissions"] == {"contents": "read"}
        assert "pull_request_target" not in text
        for used in re.findall(r"uses: (\S+)", text):
            assert used == "./" or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", used), used


def test_sample_baseline_is_up_to_date() -> None:
    baseline = load_results(ROOT / "examples/ci/baseline.json")
    scenario = load_scenario(ROOT / "examples/scenarios/hotel_booking.yaml")
    fresh = run_scenario(scenario, careful, trials=baseline.trials)
    assert baseline.scenario == scenario
    assert baseline.fault_metrics == fresh.fault_metrics
    assert "message" not in (ROOT / "examples/ci/baseline.json").read_text()
