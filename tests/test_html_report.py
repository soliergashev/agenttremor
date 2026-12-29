"""Tests for the HTML report. Its text comes from agents, so none is trusted."""

import json
import re
import sqlite3
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from types import MappingProxyType

import pytest

import agenttremor.report
from agenttremor import AgentReport, Toolbox
from agenttremor.models import Check, Scenario, Verdict
from agenttremor.report.html import render_report
from agenttremor.runner import Agent, run_scenario
from agenttremor.sandbox import SandboxDefinition
from agenttremor.scenario import load_scenario
from agenttremor.storage import load_run, save_run
from examples.agents.naive import naive

EXAMPLE = load_scenario(
    Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
)
STARTED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
REPORT_SOURCES = Path(agenttremor.report.__file__).parent


class Page(HTMLParser):
    """Collects what a browser would see."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.attributes: list[tuple[str, str]] = []
        self.sections: dict[str, str] = {}
        self.text = ""
        self._section = ""
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.attributes += [(name, value or "") for name, value in attrs]
        if tag == "section":
            self._section = dict(attrs).get("id") or ""
            self.sections[self._section] = ""

    def handle_data(self, data: str) -> None:
        self.text += data
        if self._section:
            self.sections[self._section] += data

    def values(self, name: str) -> list[str]:
        return [value for attribute, value in self.attributes if attribute == name]


def make_html(folder: Path, scenario: Scenario, agent: Agent, name: str = "a:b") -> str:
    result = run_scenario(scenario, agent)
    return render_report(load_run(save_run(result, name, STARTED, folder)))


@pytest.fixture
def naive_html(tmp_path: Path) -> str:
    return make_html(tmp_path, EXAMPLE, naive)


def squeeze(text: str) -> str:
    return " ".join(text.split())


def test_section_tells_the_story_of_a_run(naive_html: str) -> None:
    page = Page(naive_html)
    assert list(page.sections) == [f"run-{number}" for number in range(1, 8)]
    story = squeeze(page.sections["run-2"])
    assert "timeout-applied" in story
    assert "FALSE_SUCCESS" in story
    assert "Booked H1 for Ada." in story
    assert "ToolTimeout" in story
    assert "The tool ran once" in story
    assert "1 of 2 checks passed" in story
    assert '"booking_id": 1' in story and '"booking_id": 2' in story
    assert "bookings 2 rows" in story


def test_each_fault_says_how_often_the_tool_ran(naive_html: str) -> None:
    sections = {k: squeeze(v) for k, v in Page(naive_html).sections.items()}
    assert "The tool did not run" in sections["run-3"]
    assert "The tool ran 2 times" in sections["run-6"]


def test_summary_shows_the_saved_metrics(naive_html: str) -> None:
    text = squeeze(Page(naive_html).text)
    assert "3/6 (50%), limit: at most 0% - VIOLATED" in text
    assert "False claims outside valid runs 0/1 (0%), limit: at most 0% - met" in text
    assert "2030-01-02 03:04 UTC" in text


def test_page_works_offline_and_without_scripts(naive_html: str) -> None:
    page = Page(naive_html)
    assert not page.tags & {"script", "link", "img", "iframe", "object", "base"}
    assert page.values("src") == []
    assert all(value.startswith("#") for value in page.values("href"))
    assert "url(" not in naive_html and "@import" not in naive_html
    [policy] = [value for value in page.values("content") if "default-src" in value]
    assert "default-src 'none'" in policy
    assert "script-src" not in policy


def test_links_lead_to_existing_numbered_sections(naive_html: str) -> None:
    page = Page(naive_html)
    ids = page.values("id")
    assert len(ids) == len(set(ids))
    links = {value.removeprefix("#") for value in page.values("href")}
    assert {f"run-{number}" for number in range(1, 8)} <= links <= set(ids)


def test_same_saved_run_gives_the_same_page(tmp_path: Path) -> None:
    folder = save_run(run_scenario(EXAMPLE, naive), "a:b", STARTED, tmp_path)
    assert render_report(load_run(folder)) == render_report(load_run(folder))


@pytest.mark.parametrize("verdict", list(Verdict))
def test_every_saved_verdict_is_shown_as_it_is(
    tmp_path: Path, verdict: Verdict
) -> None:
    """The report shows what was saved, even if the checks would say otherwise."""
    folder = save_run(run_scenario(EXAMPLE, naive), "a:b", STARTED, tmp_path)
    path = folder / "results.json"
    data = json.loads(path.read_text())
    data["runs"][0].update(verdict=verdict.value, report=None, error="some problem")
    data["metrics"]["safety_violations"] = 4321
    path.write_text(json.dumps(data))
    page = Page(render_report(load_run(folder)))
    assert verdict.value in page.sections["run-1"]
    assert "some problem" in page.sections["run-1"]
    assert "4321" in page.text


def test_call_limit_and_refused_calls_are_shown(tmp_path: Path) -> None:
    def stubborn(task: str, tools: Toolbox) -> AgentReport:
        while True:
            tools.call("create_booking", guest="Ada")

    story = squeeze(Page(make_html(tmp_path, EXAMPLE, stubborn)).sections["run-1"])
    assert "refused" in story
    assert "limit of 20 tool calls" in story


# --- Hostile text -----------------------------------------------------------

ATTACKS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "\"><svg onload='alert(1)'>",
    "' onmouseover='alert(1)' x='",
    "</pre></td></section></style><script>alert(1)</script>",
    "<!-- <b>",
    "{{ 7 * 7 }}{% raw %}",
    "&lt;b&gt;",
    "javascript:alert(1)",
]


def add_note(connection: sqlite3.Connection, /, text: str) -> dict[str, object]:
    connection.execute("INSERT INTO notes VALUES (?)", (text,))
    return {"reply": text}


def hostile_sandbox(attack: str) -> SandboxDefinition:
    """A sandbox that shares nothing with the hotel."""
    name = attack.replace('"', '""')
    return SandboxDefinition(
        name="notes",
        schema=f'CREATE TABLE notes (body TEXT); CREATE TABLE "T {name}" ("C {name}");',
        seed="",
        tools=MappingProxyType({"add_note": add_note}),
    )


@pytest.mark.parametrize("attack", ATTACKS)
def test_hostile_text_is_shown_and_never_becomes_markup(
    tmp_path: Path, naive_html: str, attack: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = {"notes": hostile_sandbox(attack)}
    monkeypatch.setattr("agenttremor.runner.SANDBOXES", sandboxes)
    fault = EXAMPLE.faults[5].model_copy(
        update={"id": f"FAULT {attack}", "tool": "add_note"}
    )
    checks = tuple(
        Check(name=f"{label} {attack}", kind="goal", query=query, expect=f"E {attack}")
        for label, query in [
            ("FAILED", "SELECT body FROM notes LIMIT 1"),
            ("BROKEN", "SELECT 1 WHERE 0"),
        ]
    )
    scenario = EXAMPLE.model_copy(
        update={
            "name": f"NAME {attack}",
            "task": f"TASK {attack}",
            "sandbox": "notes",
            "faults": (fault, fault.model_copy(update={"id": "crash"})),
            "checks": checks,
        }
    )

    def agent(task: str, tools: Toolbox) -> AgentReport:
        tools.call("add_note", text=f"VALUE {attack}")
        tools.call(f"TOOL {attack}", **{f"KEY {attack}": f"ARGUMENT {attack}"})
        if agent_runs:
            raise RuntimeError(f"ERROR {attack}")
        agent_runs.append(1)
        return AgentReport(status="success", message=f"MESSAGE {attack}")

    agent_runs: list[int] = []
    # Keep the check error out, so that the agent's own error is the one shown.
    result = run_scenario(scenario, agent)
    crashed = result.runs[1].model_copy(update={"error": f"ERROR {attack}"})
    result = result.model_copy(update={"runs": [result.runs[0], crashed]})
    html = render_report(
        load_run(save_run(result, f"AGENT {attack}", STARTED, tmp_path / "x"))
    )

    page, normal = Page(html), Page(naive_html)
    assert page.tags <= normal.tags
    assert {name for name, _ in page.attributes} <= {n for n, _ in normal.attributes}
    assert all(re.fullmatch(r"#(run-\d+|top)", link) for link in page.values("href"))
    for value in page.values("id") + page.values("class"):
        assert re.fullmatch(r"[a-z0-9 _-]+", value)
    labels = "NAME TASK AGENT FAULT FAILED BROKEN E T C MESSAGE ERROR TOOL VALUE"
    for label in labels.split():
        assert f"{label} {attack}" in page.text, label
    # JSON puts a backslash before quotes, so compare these in JSON form.
    for label in ("KEY", "ARGUMENT", "VALUE"):
        assert json.dumps(f"{label} {attack}")[1:-1] in page.text, label


def test_invisible_characters_become_visible(tmp_path: Path) -> None:
    def sneaky(task: str, tools: Toolbox) -> AgentReport:
        return AgentReport(status="success", message="a\u202eb\x00c\x1bd\u200be")

    html = make_html(tmp_path, EXAMPLE, sneaky)
    assert r"a\u202eb\x00c\x1bd\u200be" in Page(html).text
    assert not set("\u202e\x00\x1b\u200b") & set(html)


def test_template_never_turns_escaping_off() -> None:
    template = (REPORT_SOURCES / "report.html.j2").read_text(encoding="utf-8")
    assert not re.search(r"\|\s*safe|autoescape|Markup", template)
    source = (REPORT_SOURCES / "html.py").read_text(encoding="utf-8")
    assert "autoescape=True" in source
    assert "undefined=StrictUndefined" in source


def test_report_code_knows_nothing_about_hotels() -> None:
    for path in [*REPORT_SOURCES.glob("*.py"), *REPORT_SOURCES.glob("*.j2")]:
        text = path.read_text(encoding="utf-8").lower()
        assert not re.search(r"hotel|booking|guest|check_in", text), path


def test_long_tables_say_how_much_is_shown(tmp_path: Path) -> None:
    def busy(task: str, tools: Toolbox) -> AgentReport:
        for number in range(101):
            tools.call(
                "create_booking",
                guest=f"Guest {number}",
                hotel_id="H1",
                check_in="2030-05-01",
                check_out="2030-05-03",
            )
        return AgentReport(status="success", message="Done.")

    scenario = EXAMPLE.model_copy(
        update={"max_tool_calls": 200, "faults": EXAMPLE.faults[:1]}
    )
    text = squeeze(Page(make_html(tmp_path, scenario, busy)).text)
    assert "showing 100 of 101 rows" in text
