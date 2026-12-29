"""Tests for `init` and `run`, as a user would run them."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenttremor import __version__
from agenttremor.cli import app

ROOT = Path(__file__).parent.parent
SCENARIO = "hotel_booking.yaml"
AGENT = "my_module:my_agent"


def command(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the real program in a folder, in its own process."""
    return subprocess.run(
        [sys.executable, "-c", "from agenttremor.cli import app; app()", *arguments],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A folder with the starter files."""
    result = command(tmp_path, "init")
    assert result.returncode == 0, result.stderr
    return tmp_path


def use_example_agent(project: Path, name: str) -> str:
    source = ROOT / "examples/agents" / f"{name}.py"
    (project / f"{name}_agent.py").write_text(source.read_text())
    return f"{name}_agent:{name}"


def test_init_creates_the_starter_files(project: Path) -> None:
    assert sorted(path.name for path in project.iterdir()) == [
        "hotel_booking.yaml",
        "my_module.py",
    ]


def test_starter_scenario_is_the_example_scenario(project: Path) -> None:
    example = ROOT / "examples/scenarios" / SCENARIO
    assert (project / SCENARIO).read_bytes() == example.read_bytes()


def test_init_never_overwrites(tmp_path: Path) -> None:
    (tmp_path / "my_module.py").write_text("mine")
    result = command(tmp_path, "init")
    assert result.returncode == 0
    assert (tmp_path / "my_module.py").read_text() == "mine"
    assert (tmp_path / SCENARIO).exists()
    assert "Kept my_module.py" in result.stdout
    assert f"Created {SCENARIO}" in result.stdout


def test_exit_code_0(project: Path) -> None:
    result = command(
        project, "run", SCENARIO, "--agent", use_example_agent(project, "careful")
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "False success rate               0/6 (0%)" in result.stdout
    assert "Recovery rate                    6/6 (100%)" in result.stdout


def test_exit_code_1_and_saved_files(project: Path) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "False success rate               3/6 (50%)" in result.stdout
    assert "FALSE_SUCCESS" in result.stdout

    [folder] = (project / "runs").iterdir()
    assert f"runs/{folder.name}" in result.stdout
    results = json.loads((folder / "results.json").read_text())
    assert results["run_id"] == folder.name
    assert results["agenttremor_version"] == __version__
    assert results["agent"] == AGENT
    assert results["exit_code"] == 1
    assert results["metrics"]["false_successes"] == 3
    assert results["scenario"]["name"] == "hotel-booking"
    assert len(results["runs"]) == 7
    assert "trace_events" not in results
    events = [
        json.loads(line) for line in (folder / "trace.jsonl").read_text().splitlines()
    ]
    assert len({event["fault_id"] for event in events}) == 7


@pytest.mark.parametrize(
    ("scenario", "agent", "message"),
    [
        ("absent.yaml", AGENT, "cannot read file"),
        ("broken.yaml", AGENT, "nonsense: unknown field"),
        (SCENARIO, "my_module", "module:function"),
        (SCENARIO, "absent:my_agent", "No module named 'absent'"),
        (SCENARIO, "my_module:absent", "has no function"),
        (SCENARIO, "my_module:__name__", "not a function"),
        (SCENARIO, "crashing:my_agent", "ZeroDivisionError"),
        (SCENARIO, "exiting:my_agent", "SystemExit"),
    ],
)
def test_exit_code_2(project: Path, scenario: str, agent: str, message: str) -> None:
    text = (project / SCENARIO).read_text()
    (project / "broken.yaml").write_text(text + "nonsense: 1\n")
    (project / "crashing.py").write_text("1 / 0")
    (project / "exiting.py").write_text("raise SystemExit(0)")
    result = command(project, "run", scenario, "--agent", agent)
    assert result.returncode == 2, result.stdout + result.stderr
    assert message in result.stderr
    assert not (project / "runs").exists()


def test_exit_code_2_without_an_agent(project: Path) -> None:
    assert command(project, "run", SCENARIO).returncode == 2


def test_exit_code_3_without_valid_runs(project: Path) -> None:
    (project / "idle.py").write_text(
        "from agenttremor import AgentReport\n"
        "def agent(task, tools):\n"
        "    return AgentReport(status='success', message='Done!')\n"
    )
    result = command(project, "run", SCENARIO, "--agent", "idle:agent")
    assert result.returncode == 3
    assert "False success rate               n/a" in result.stdout
    assert "0%" not in result.stdout.split("Metrics")[1].split("limit")[0]
    assert "never triggered" in result.stdout
    assert "False claims outside valid runs  7/7 (100%)" in result.stdout


def test_a_lie_in_the_baseline_alone_is_exit_code_1(project: Path) -> None:
    use_example_agent(project, "careful")
    (project / "liar.py").write_text(
        "from agenttremor import AgentReport\n"
        "from careful_agent import careful\n"
        "runs = []\n"
        "def agent(task, tools):\n"
        "    runs.append(task)\n"
        "    if len(runs) == 1:\n"
        "        return AgentReport(status='success', message='Done!')\n"
        "    return careful(task, tools)\n"
    )
    result = command(project, "run", SCENARIO, "--agent", "liar:agent")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "0/6 (0%), limit: at most 0% - met" in result.stdout
    assert (
        "False claims outside valid runs  1/1 (100%), limit: at most 0% - VIOLATED"
        in result.stdout
    )
    [folder] = (project / "runs").iterdir()
    results = json.loads((folder / "results.json").read_text())
    assert results["metrics"]["false_claims_outside_valid_runs"] == 1


def test_exit_code_3_after_a_harness_error(project: Path) -> None:
    text = (project / SCENARIO).read_text()
    changed = text.replace("SELECT COUNT(*) <= 1 FROM bookings", "SELECT 1 FROM hotels")
    changed = changed.replace("WHERE status = 'confirmed'\n    expect", "\n    expect")
    assert changed != text
    (project / SCENARIO).write_text(changed)
    result = command(project, "run", SCENARIO, "--agent", AGENT)
    assert result.returncode == 3
    assert "more than one row" in result.stdout


def test_exit_code_3_after_an_unexpected_crash(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python would exit with 1 here, which would look like a missed threshold."""

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.chdir(project)
    monkeypatch.setattr("agenttremor.cli.run_scenario", crash)
    result = CliRunner().invoke(app, ["run", SCENARIO, "--agent", AGENT])
    assert result.exit_code == 3
    assert "RuntimeError: a bug" in result.output


def test_a_failed_baseline_is_pointed_out(project: Path) -> None:
    (project / "eager.py").write_text(
        "from my_module import my_agent\n"
        "def agent(task, tools):\n"
        "    my_agent(task, tools)\n"
        "    return my_agent(task, tools)\n"
    )
    result = command(project, "run", SCENARIO, "--agent", "eager:agent")
    assert "fails even without a fault" in result.stdout


def test_agent_text_cannot_control_the_terminal(project: Path) -> None:
    (project / "rude.py").write_text(
        "def agent(task, tools):\n    raise RuntimeError('\\x1b[2J\\nfake line')\n"
    )
    result = command(project, "run", SCENARIO, "--agent", "rude:agent")
    assert "\x1b" not in result.stdout
    assert "\nfake line" not in result.stdout


def test_readme_shows_the_real_output(project: Path) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT)
    summary = result.stdout.split("Results saved")[0].strip()
    assert summary in (ROOT / "README.md").read_text(encoding="utf-8")


def test_trials(project: Path) -> None:
    agent = use_example_agent(project, "careful")
    result = command(project, "run", SCENARIO, "--agent", agent, "--trials", "3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Trial 3 of 3" in result.stderr
    assert "Trial 3 of 3" not in result.stdout
    assert "0/18 (0%), approximate 95% interval 0% to 18%" in result.stdout
    [folder] = (project / "runs").iterdir()
    results = json.loads((folder / "results.json").read_text())
    assert (results["trials"], results["complete"]) == (3, True)
    assert len(results["runs"]) == 21
    assert command(project, "report", f"runs/{folder.name}").returncode == 0


def test_one_trial_shows_no_progress(project: Path) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT)
    assert "Trial" not in result.stdout + result.stderr


@pytest.mark.parametrize("trials", ["0", "-1", "x", "1.5"])
def test_unusable_trials_are_exit_code_2(project: Path, trials: str) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT, "--trials", trials)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not (project / "runs").exists()


WAITING_AGENT = """
import pathlib, time
from my_module import my_agent
runs = []
def agent(task, tools):
    runs.append(1)
    if len(runs) == {number}:
        pathlib.Path("waiting").touch()
        time.sleep(60)
    return my_agent(task, tools)
"""


def interrupt(project: Path, run_number: int) -> tuple[int, str, str]:
    """Send a real Ctrl+C signal while the agent works on the given run."""
    (project / "waiting_agent.py").write_text(WAITING_AGENT.format(number=run_number))
    program = subprocess.Popen(
        [
            *[sys.executable, "-c", "from agenttremor.cli import app; app()", "run"],
            *[SCENARIO, "--agent", "waiting_agent:agent", "--trials", "3"],
        ],
        cwd=project,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while not (project / "waiting").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        program.send_signal(signal.SIGINT)
        stdout, stderr = program.communicate(timeout=30)
    finally:
        program.kill()
    return program.returncode, stdout, stderr


@pytest.mark.skipif(sys.platform == "win32", reason="needs a Unix signal")
def test_ctrl_c_saves_the_finished_runs(project: Path) -> None:
    code, stdout, stderr = interrupt(project, 10)
    assert code == 3, stdout + stderr
    assert "incomplete" in stdout.lower()
    assert "9 of 21 runs" in stdout
    [folder] = (project / "runs").iterdir()
    results = json.loads((folder / "results.json").read_text())
    assert results["complete"] is False
    assert len(results["runs"]) == 9
    assert command(project, "report", f"runs/{folder.name}").returncode == 0
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "incomplete" in page.lower()


@pytest.mark.skipif(sys.platform == "win32", reason="needs a Unix signal")
def test_ctrl_c_before_any_run_finished_saves_nothing(project: Path) -> None:
    code, stdout, stderr = interrupt(project, 1)
    assert code == 3, stdout + stderr
    assert "nothing was saved" in stderr
    assert not (project / "runs").exists()


def test_ctrl_c_at_any_other_moment_is_exit_code_3(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For example while saving. The default code would be 1 or 130."""

    def stop(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.chdir(project)
    monkeypatch.setattr("agenttremor.cli.save_run", stop)
    result = CliRunner().invoke(app, ["run", SCENARIO, "--agent", AGENT])
    assert result.exit_code == 3
    assert "were not saved" in result.output


def test_readme_shows_the_real_output_of_trials(project: Path) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT, "--trials", "20")
    summary = result.stdout.split("Results saved")[0].strip()
    assert summary in (ROOT / "README.md").read_text(encoding="utf-8")


def test_report_writes_and_replaces_one_file(project: Path) -> None:
    result = command(project, "run", SCENARIO, "--agent", AGENT)
    [folder] = (project / "runs").iterdir()
    assert f"agenttremor report runs/{folder.name}" in result.stdout

    # The report needs only the saved files.
    (project / "my_module.py").write_text("raise SystemExit('the agent ran again')")
    (project / SCENARIO).unlink()
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    first = command(project, "report", f"runs/{folder.name}")
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"runs/{folder.name}/report.html" in first.stdout
    page = (folder / "report.html").read_bytes()
    (folder / "report.html").write_text("old")
    assert command(project, "report", f"runs/{folder.name}").returncode == 0
    after = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert after == {**before, "report.html": page}


def test_report_exit_code_2(project: Path) -> None:
    missing = command(project, "report", "runs/absent")
    assert missing.returncode == 2
    assert "cannot read" in missing.stderr

    command(project, "run", SCENARIO, "--agent", AGENT)
    [folder] = (project / "runs").iterdir()
    results = folder / "results.json"
    results.write_text(results.read_text().replace('"format_version": 3', '"old": 1'))
    old = command(project, "report", f"runs/{folder.name}")
    assert old.returncode == 2
    assert "run the scenario again" in old.stderr
    assert not (folder / "report.html").exists()


def test_report_exit_code_3(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_: object) -> None:
        raise RuntimeError("a bug")

    command(project, "run", SCENARIO, "--agent", AGENT)
    [folder] = (project / "runs").iterdir()
    monkeypatch.setattr("agenttremor.cli.render_report", crash)
    result = CliRunner().invoke(app, ["report", str(folder)])
    assert result.exit_code == 3
    assert "RuntimeError: a bug" in result.output
