"""New projects: idea, the architect's proposal, changes, approval, repository, cards."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from prat import newproject, store
from prat.config import Settings
from prat.db import Database, Project
from prat.domain import CardKind, CardStatus
from prat.runtime import FakeRuntime


def proposal_json(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "Signup Tracker",
        "slug": "signup-tracker",
        "summary": "Tracks newsletter signups by source.",
        "users": "The audience team.",
        "stack": {
            "language": "Python 3.12",
            "framework": "FastAPI",
            "database": "PostgreSQL",
            "frontend": "Jinja and HTMX",
            "hosting": "One VM",
            "reason": "The house stack.",
        },
        "ecosystem_fit": "Built like the other web apps.",
        "components": [{"name": "web", "responsibility": "pages and API"}],
        "data": [{"name": "signups", "fields": "id, email, source", "notes": ""}],
        "integrations": [{"system": "crm", "direction": "reads", "how": "its export API"}],
        "diagram": "```mermaid\nflowchart LR\n  web --> db\n```",
        "risks": ["source attribution is fuzzy"],
        "open_questions": [{"question": "Which sources?", "assumption": "all of them"}],
        "milestones": [
            {
                "title": "Foundation",
                "goal": "FastAPI skeleton with a health page.",
                "acceptance_criteria": "health answers",
                "complexity": "low",
            },
            {
                "title": "Signup import",
                "goal": "Import signups.",
                "complexity": "medium",
                "depends_on": [],
            },
            {
                "title": "Reports",
                "goal": "Source reports.",
                "complexity": "high",
                "depends_on": [1, 7],
            },
        ],
    }
    data.update(changes)
    return data


def test_parse_normalises_and_links_milestones_to_the_foundation() -> None:
    parsed = newproject.parse_proposal("Here you go:\n" + json.dumps(proposal_json()) + "\nDone.")
    assert parsed["slug"] == "signup-tracker"
    assert parsed["diagram"] == "flowchart LR\n  web --> db"
    deps = [m["depends_on"] for m in parsed["milestones"]]
    # Every later milestone depends on the foundation; forward or unknown indexes are dropped.
    assert deps == [[], [0], [0, 1]]


@pytest.mark.parametrize(
    "bad",
    [
        "no json at all",
        json.dumps(proposal_json(milestones=[{"title": "One", "goal": "only one"}])),
        json.dumps(proposal_json(name="", slug="")),
        json.dumps(
            proposal_json(milestones=[{"title": "A", "goal": ""}, {"title": "B", "goal": "x"}])
        ),
    ],
)
def test_parse_refuses_unusable_proposals(bad: str) -> None:
    with pytest.raises(newproject.NewProjectError):
        newproject.parse_proposal(bad)


def test_start_needs_a_real_description(settings: Settings) -> None:
    with pytest.raises(newproject.NewProjectError):
        newproject.start(settings.home, title="X", idea="too short")
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    assert p.status == "drafting" and newproject.get(settings.home, p.id).title == "Tracker"
    with pytest.raises(newproject.NewProjectError):
        newproject.get(settings.home, "../../etc")


def test_ecosystem_text_names_the_house_stack_and_neighbours(
    settings: Settings, db: Database, project: Any
) -> None:
    with db.session() as session:
        neighbours = newproject.ecosystem(store.list_projects(session))
    text = newproject.ecosystem_text(neighbours, "Python with FastAPI")
    assert "Python with FastAPI" in text and project.slug in text


def run_draft(settings: Settings, db: Database, pid: str, reply: dict[str, Any] | str) -> Any:
    text = reply if isinstance(reply, str) else json.dumps(reply)
    runtime = FakeRuntime([{"op": "finish", "message": text}], state_dir=settings.home / "fake")
    return asyncio.run(newproject.draft_for(settings, db, runtime, pid))


def test_draft_revise_and_create(settings: Settings, db: Database, tmp_path: Path) -> None:
    settings.new_project_build = "milestones"  # a card per milestone
    settings.projects_dir = tmp_path / "projects"
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, "I could not decide")
    assert p.status == "failed" and p.error
    p = newproject.retry(settings.home, p.id)
    p = run_draft(settings, db, p.id, proposal_json())
    assert p.status == "proposed" and p.slug == "signup-tracker"

    p = newproject.ask_for_changes(settings.home, p.id, "Call it Signup Ledger")
    assert "Call it Signup Ledger" in newproject.architect_prompt(p)
    p = run_draft(settings, db, p.id, proposal_json(name="Signup Ledger", slug="signup-ledger"))
    assert p.status == "proposed" and p.slug == "signup-ledger"

    p = newproject.create_for(settings, db, p.id)
    assert p.status == "created", p.error
    repo = settings.projects_dir / "signup-ledger"
    architecture = (repo / "docs" / "ARCHITECTURE.md").read_text()
    assert "```mermaid" in architecture and "Signup import" in architecture
    assert ".venv/" in (repo / ".gitignore").read_text()
    log = subprocess.run(
        ["git", "-C", str(repo), "log", "--format=%ae %s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert log.startswith("agent@prat.invalid Signup Ledger: the approved architecture")
    with db.session() as session:
        project = store.get_project(session, "signup-ledger")
        cards = {c.id: c for c in store.list_cards(session, project)}
        foundation, imports, reports = (cards[i] for i in p.cards)
        assert foundation.kind is CardKind.SETUP and foundation.status is CardStatus.READY
        assert "docs/ARCHITECTURE.md" in foundation.goal and "FastAPI skeleton" in foundation.goal
        assert imports.depends_on == [foundation.id] and imports.kind is CardKind.CHANGE
        assert reports.depends_on == [foundation.id, imports.id]
        assert reports.kind is CardKind.EPIC

    with pytest.raises(newproject.NewProjectError):
        newproject.create_for(settings, db, p.id)  # created once only


def test_create_failure_returns_to_proposed_with_the_reason(
    settings: Settings, db: Database, tmp_path: Path
) -> None:
    settings.projects_dir = tmp_path / "projects"
    settings.new_project_remote = ["false"]
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, proposal_json())
    p = newproject.create_for(settings, db, p.id)
    assert p.status == "proposed" and "making its remote failed" in p.error
    with db.session() as session, pytest.raises(store.NotFound):
        store.get_project(session, "signup-tracker")


def test_decline(settings: Settings) -> None:
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    assert newproject.decline(settings.home, p.id, "not now").status == "declined"


def test_plain_text_reads_without_tables_or_diagram(settings: Settings, db: Database) -> None:
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, proposal_json())
    text = newproject.plain_text(p)
    assert "Stack: language Python 3.12, framework FastAPI" in text
    assert "3. Reports: Source reports. (after 1, 2)" in text
    assert "Which sources? Assumed meanwhile: all of them" in text
    assert "|" not in text and "flowchart" not in text


def test_approve_onto_an_existing_project_files_cards_and_creates_nothing(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    settings.new_project_build = "milestones"  # a card per milestone
    settings.projects_dir = tmp_path / "projects"
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, proposal_json())
    with pytest.raises(newproject.NewProjectError, match="no project 'nope'"):
        newproject.create_for(settings, db, p.id, onto="nope")
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    assert p.status == "created" and p.project == project.slug, p.error
    assert not (settings.projects_dir / "signup-tracker").exists()
    with db.session() as session:
        cards = {
            c.id: c for c in store.list_cards(session, store.get_project(session, project.slug))
        }
        foundation = cards[p.cards[0]]
        assert foundation.kind is CardKind.SETUP
        assert "already exists" in foundation.goal and "```mermaid" in foundation.goal
        assert cards[p.cards[1]].depends_on == [foundation.id]
        with pytest.raises(store.NotFound):
            store.get_project(session, "signup-tracker")


def test_show_json_lines_milestones_up_with_cards(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    import json as jsonlib

    from typer.testing import CliRunner

    from prat.cli import app

    settings.new_project_build = "milestones"  # a card per milestone
    settings.projects_dir = tmp_path / "projects"
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, proposal_json())
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    result = CliRunner().invoke(
        app, ["--home", str(settings.home), "newproject", "show", p.id, "--json"]
    )
    assert result.exit_code == 0, result.output
    shown = jsonlib.loads(result.output)
    assert shown["project"] == project.slug and shown["cards"] == p.cards
    assert len(shown["milestones"]) == len(p.cards) and shown["milestones"][1]["depends_on"] == [0]


def test_the_researcher_briefs_the_architect_and_only_it_has_the_web(
    settings: Settings, db: Database, tmp_path: Path
) -> None:
    from prat.runtime import WEB_TOOLS
    from prat.runtime.fake import FakeScript

    settings.projects_dir = tmp_path / "projects"
    seen: list[Any] = []

    def script(task: Any) -> FakeScript:
        seen.append(task)
        if task.metadata.get("role") == "researcher":
            return FakeScript.parse(
                [{"op": "finish", "message": "Animation: GSAP 3.13, no-charge license."}]
            )
        return FakeScript.parse([{"op": "finish", "message": json.dumps(proposal_json())}])

    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = asyncio.run(newproject.draft_for(settings, db, FakeRuntime(script), p.id))
    assert p.status == "proposed" and "GSAP 3.13" in p.research
    researcher, architect = seen
    assert set(researcher.allowed_tools) >= WEB_TOOLS and not WEB_TOOLS & set(
        architect.allowed_tools
    )
    assert "GSAP 3.13" in architect.prompt and "vendored as files" in architect.prompt
    # Research runs once per proposal: a revision reuses it.
    p = newproject.ask_for_changes(settings.home, p.id, "Call it Signup Ledger")
    asyncio.run(newproject.draft_for(settings, db, FakeRuntime(script), p.id))
    assert [t.metadata.get("role") for t in seen[2:]] == ["architect"]


def test_research_that_fails_never_stops_the_draft(
    settings: Settings, db: Database, tmp_path: Path
) -> None:
    from prat.runtime.fake import FakeScript

    settings.projects_dir = tmp_path / "projects"

    def script(task: Any) -> FakeScript:
        if task.metadata.get("role") == "researcher":
            raise RuntimeError("the web is down")
        return FakeScript.parse([{"op": "finish", "message": json.dumps(proposal_json())}])

    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = asyncio.run(newproject.draft_for(settings, db, FakeRuntime(script), p.id))
    assert p.status == "proposed" and p.research == ""
    assert any(h["kind"] == "warning" and "research" in h["text"] for h in p.history)


def test_design_direction_and_pages_reach_the_document_and_every_card(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    settings.new_project_build = "milestones"  # a card per milestone
    settings.projects_dir = tmp_path / "projects"
    reply = proposal_json()
    reply["design"] = {"direction": "Warm paper and ink", "palette": "cream #f6f1e7, ink #1d1b16",
                       "type": "Fraunces and Inter", "motion": "soft, purposeful"}  # fmt: skip
    reply["pages"] = ["/", "/planes/dart", "not-a-path"]
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, reply)
    assert p.proposal["pages"] == ["/", "/planes/dart"]
    doc = newproject.architecture_markdown(p)
    assert "## Design direction" in doc and "Warm paper and ink" in doc and "`/planes/dart`" in doc
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    with db.session() as session:
        cards = {
            c.id: c for c in store.list_cards(session, store.get_project(session, project.slug))
        }
        foundation, later = cards[p.cards[0]], cards[p.cards[1]]
        assert "[screens]" in foundation.goal and "/planes/dart" in foundation.goal
        assert "Warm paper and ink" in later.goal


def test_a_new_project_starts_with_the_template_projects_skills(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    from prat.crew import project_skills

    settings.projects_dir = tmp_path / "projects"
    for name in ("frontend-design", "animate", "template-only"):
        folder = project_skills(settings.home, "template") / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
    settings.new_project_skills_from = "template"
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, proposal_json())
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    got = sorted(x.name for x in project_skills(settings.home, project.slug).iterdir())
    assert got == ["animate", "frontend-design"]
    assert any(h["kind"] == "skills" for h in p.history)


def test_by_default_one_agent_builds_the_whole_first_version(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    from prat.domain import CardKind

    settings.projects_dir = tmp_path / "projects"
    settings.new_project_build_budget_usd = 25.0
    reply = proposal_json()
    reply["design"] = {"direction": "Warm paper and ink"}
    reply["pages"] = ["/", "/planes/dart"]
    p = newproject.start(
        settings.home, title="Tracker", idea="Track signups by source for the team."
    )
    p = run_draft(settings, db, p.id, reply)
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    assert p.status == "created" and len(p.cards) == 1, p.error
    with db.session() as session:
        card = store.get_card(session, p.cards[0])
        assert card.kind is CardKind.SETUP and card.budget_usd == 25.0 and card.parent_id is None
        assert "start to finish" in card.title
        for m in p.proposal["milestones"]:
            assert m["title"] in card.goal
        assert "report_progress" in card.goal and "[screens]" in card.goal
        assert "Warm paper and ink" in card.goal
        assert (
            newproject.MULTI_CARD_SCOPE not in card.goal
        )  # it would contradict "build every milestone"


def test_the_single_build_runs_contracts_first_then_parts_in_parallel() -> None:
    goal = newproject.SINGLE_GOAL
    assert "docs/CONTRACTS.md" in goal and "`builder` helper" in goal
    assert (
        goal.index("Foundation and contracts")
        < goal.index("Parts in parallel")
        < goal.index("Integrate and check")
    )


def test_the_build_card_carries_the_request_word_for_word(
    settings: Settings, db: Database, project: Project
) -> None:
    """The milestones are the architect's summary; a Logbook card said "Appendix A exactly" and
    left the table out. The request itself now ends the card, so nothing it spells out is lost."""
    idea = (
        "Track the car's services.\n\n## Appendix A\n| Item | Miles |\n|---|---|\n"
        "| Timing belt | 90,000 |\n\nExcept when an item is not applicable: never show it as due."
    )
    settings.new_project_build = "single"
    p = newproject.start(settings.home, title="Logbook", idea=idea, constraints="SQLite only")
    p = run_draft(settings, db, p.id, proposal_json())
    p = newproject.create_for(settings, db, p.id, onto=project.slug)
    with db.session() as session:
        goal = store.get_card(session, p.cards[0]).goal
    tail = goal[goal.index("## The request, word for word") :]
    assert "| Timing belt | 90,000 |" in tail and "never show it as due" in tail
    assert "Constraints: SQLite only" in tail and "copied from here exactly" in tail
