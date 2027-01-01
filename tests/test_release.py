"""Tests for the release files. Nothing here uses the network."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

import agenttremor

ROOT = Path(__file__).parent.parent
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
VERSION = PROJECT["project"]["version"]
PRIVATE = ("CLAUDE.md", "PLAN.md", "M8_PLAN.md", "M9_PLAN.md")


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


# --- The same version everywhere --------------------------------------------


def test_version_is_the_same_everywhere() -> None:
    assert VERSION == "0.2.0"
    assert agenttremor.__version__ == VERSION
    headings = re.findall(r"^## (.+)$", read("CHANGELOG.md"), re.MULTILINE)
    assert headings[0] == VERSION
    assert re.findall(r"soliergashev/agenttremor@(\S+)", read("README.md")) == [
        f"v{VERSION}"
    ]
    baseline = json.loads(read("examples/ci/baseline.json"))
    assert baseline["agenttremor_version"] == VERSION
    for path in ("README.md", "CHANGELOG.md", "uv.lock"):
        assert "0.1.0.dev0" not in read(path)


# --- What PyPI shows and gets -----------------------------------------------


def test_metadata() -> None:
    project = PROJECT["project"]
    assert project["authors"] == [{"name": "Abdusoli Ergashev"}]  # no email
    assert "Development Status :: 3 - Alpha" in project["classifiers"]


def test_readme_has_no_relative_links() -> None:
    """They would be broken on PyPI."""
    targets = re.findall(r"\]\(([^)\s]+)", read("README.md"))
    assert targets
    for target in targets:
        assert target.startswith(("https://", "#")), target


def test_readme_says_that_ai_helped() -> None:
    line = "Built with AI assistance; design and review by the author."
    assert line in read("README.md").splitlines()


def test_private_files_stay_out_of_the_package() -> None:
    build = PROJECT["tool"]["hatch"]["build"]["targets"]
    assert build["wheel"]["packages"] == ["src/agenttremor"]
    included = build["sdist"]["only-include"]
    assert "." not in included
    assert not set(PRIVATE) & set(included)
    ignored = read(".gitignore").splitlines()
    assert {f"/{name}" for name in PRIVATE} <= set(ignored)
    # The package check looks into the files that were really built.
    assert "PLAN" in read("scripts/check_package.sh")


# --- The workflow -----------------------------------------------------------


@pytest.fixture(scope="module")
def jobs() -> dict[str, Any]:
    workflow = yaml.safe_load(read(".github/workflows/release.yml"))
    # YAML 1.1 reads the key `on` as true.
    assert set(workflow[True]) == {"release", "workflow_dispatch"}
    assert workflow[True]["release"] == {"types": ["published"]}
    found: dict[str, Any] = workflow["jobs"]
    return found


PUBLISH = {"testpypi": "workflow_dispatch", "pypi": "release"}


def test_only_the_publish_jobs_may_publish(jobs: dict[str, Any]) -> None:
    for name, job in jobs.items():
        if name not in PUBLISH:
            assert "permissions" not in job and "environment" not in job, name
            continue
        assert job["permissions"] == {"id-token": "write"}
        assert job["environment"] == name
        assert job["needs"] == "build"
        assert job["if"] == f"github.event_name == '{PUBLISH[name]}'"
        # They run no project code: they only fetch the built files and upload them.
        used = [step["uses"].split("@")[0] for step in job["steps"]]
        assert used == ["actions/download-artifact", "pypa/gh-action-pypi-publish"]


def test_uploads_never_skip_existing_files(jobs: dict[str, Any]) -> None:
    for name in PUBLISH:
        upload = jobs[name]["steps"][-1]
        assert not {"skip-existing", "skip_existing"} & set(upload.get("with", {}))
        assert "continue-on-error" not in upload
        assert "continue-on-error" not in jobs[name]
    assert "with" not in jobs["pypi"]["steps"][-1]  # PyPI is the default
    assert jobs["testpypi"]["steps"][-1]["with"] == {
        "repository-url": "https://test.pypi.org/legacy/"
    }


def test_inputs_never_become_shell_code(jobs: dict[str, Any]) -> None:
    for job in jobs.values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")


def test_build_checks_the_release_first(jobs: dict[str, Any]) -> None:
    steps = jobs["build"]["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0  # needed to find main
    commands = [step.get("run", "") for step in steps]
    order = [
        next(i for i, command in enumerate(commands) if text in command)
        for text in ("scripts/release.py", "pytest", "scripts/check_package.sh")
    ]
    assert order == sorted(order)


def test_published_version_is_installed_and_used(jobs: dict[str, Any]) -> None:
    for name, index in (("check-testpypi", "testpypi"), ("check-pypi", "pypi")):
        assert set(jobs[name]["needs"]) == {"build", index}
        assert "if" not in jobs[name]  # so it is skipped with its publish job
        command = jobs[name]["steps"][-1]["run"]
        assert command == f'bash scripts/check_published.sh {index} "$VERSION"'


def test_indexes_are_never_mixed() -> None:
    script = read("scripts/check_published.sh")
    assert "--extra-index-url" not in script
    # Only AgentTremor itself may come from TestPyPI.
    lines = [line for line in script.splitlines() if "test.pypi.org" in line]
    assert lines and all("--no-deps" in line for line in lines)
    assert "--extra-index-url" not in read("RELEASING.md")


# --- scripts/release.py -----------------------------------------------------


def git(folder: Path, *arguments: str) -> None:
    subprocess.run(
        [
            *["git", "-c", "user.name=Test", "-c", "user.email=test@example.com"],
            *["-c", "commit.gpgsign=false", *arguments],
        ],
        cwd=folder,
        capture_output=True,
        check=True,
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A clone whose `main` has been pushed."""
    folder = tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "origin")
    git(tmp_path, "init", "-q", "-b", "main", "work")
    (folder / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "one")
    git(folder, "remote", "add", "origin", str(tmp_path / "origin"))
    git(folder, "push", "-q", "origin", "main")
    return folder


def check(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ROOT / "scripts/release.py", *arguments],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )


def test_release_from_main(project: Path) -> None:
    done = check(project, "release", "v1.2.3")
    assert (done.returncode, done.stdout) == (0, "1.2.3\n"), done.stderr
    # main may have moved on since the tag.
    git(project, "commit", "-q", "--allow-empty", "-m", "two")
    git(project, "push", "-q", "origin", "main")
    git(project, "checkout", "-q", "HEAD~1")
    assert check(project, "release", "v1.2.3").returncode == 0


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2.4", "v1.2.3rc1", "v1.2.3\n", "", "-h"])
def test_release_with_a_wrong_tag(project: Path, tag: str) -> None:
    done = check(project, "release", tag)
    assert done.returncode == 1
    assert done.stdout == ""
    assert "does not match" in done.stderr


def test_release_of_a_commit_that_is_not_on_main(project: Path) -> None:
    git(project, "checkout", "-q", "-b", "topic")
    git(project, "commit", "-q", "--allow-empty", "-m", "not merged")
    git(project, "push", "-q", "origin", "topic")
    done = check(project, "release", "v1.2.3")
    assert done.returncode == 1
    assert done.stdout == ""
    assert "not on main" in done.stderr


def test_release_stops_if_main_cannot_be_read(project: Path) -> None:
    git(project, "remote", "set-url", "origin", str(project / "missing"))
    done = check(project, "release", "v1.2.3")
    assert done.returncode == 1
    assert done.stdout == ""
    assert "cannot read main" in done.stderr


def test_rehearsal_versions(project: Path) -> None:
    for good in ("1.2.3rc1", "1.2.3rc12"):
        done = check(project, "rehearsal", good)
        assert (done.returncode, done.stdout) == (0, f"{good}\n")
    for bad in ("1.2.3", "1.2.4rc1", "1x2.3rc1", "1.2.3rc0", "1.2.3rc1\nx=y", ""):
        done = check(project, "rehearsal", bad)
        assert done.returncode == 1, bad
        assert done.stdout == ""


# --- The checklist ----------------------------------------------------------


def test_checklist_covers_the_risky_steps() -> None:
    text = " ".join(read("RELEASING.md").split())
    for needed in (
        "0.2.0rc1",
        "0.2.0rc2",
        "`v*`",
        "Prevent self-review",
        "--no-deps",
        "the only reason",
        "different AgentTremor versions",
    ):
        assert needed in text, needed


def test_checklist_names_every_dependency() -> None:
    needs = " ".join(f'"{need}"' for need in PROJECT["project"]["dependencies"])
    assert f"pip install {needs}\n" in read("RELEASING.md")
