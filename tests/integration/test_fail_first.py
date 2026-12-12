"""Fail first (settings.fail_first, prat.engine.repro): on a card that reports a bug, PRAT runs
the builder's tests on the code from before its fix as it finishes, and hands the work back once
when they all pass there."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import add_card, git, make_engine, project_toml
from prat import store
from prat.config import Settings
from prat.db import Database, Project, Run
from prat.domain import CardStatus
from prat.journal import read_journal

pytestmark = pytest.mark.integration

# The project's tests: they fail only when the bug test is there and the fix is not.
TESTS = (
    "import pathlib, sys; "
    "t = pathlib.Path('tests/test_bug.py'); "
    "sys.exit(1 if t.exists() and 'REPRO' in t.read_text() and "
    "not pathlib.Path('fix.py').exists() else 0)"
)
FIX = {"op": "write", "path": "fix.py", "content": "FIXED = True\n"}
WEAK_TEST = {"op": "write", "path": "tests/test_bug.py", "content": "def test_x():\n    pass\n"}
REAL_TEST = {
    "op": "write",
    "path": "tests/test_bug.py",
    "content": "# REPRO\ndef test_x():\n    pass\n",
}
BUG = {"title": "Fix the total: it is wrong for empty carts", "goal": "The total is wrong."}


def events(db: Database, card_id: int) -> tuple[Run, list[Any]]:
    with db.session() as session:
        run = store.latest_run(session, store.get_card(session, card_id))
        assert run is not None and run.journal_path
        return run, list(read_journal(Path(run.journal_path)))


def repro(journal: list[Any]) -> list[str]:
    return [e.data["result"] for e in journal if e.kind == "verify.repro"]


async def test_a_test_that_passes_without_the_fix_goes_back_once(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    project = project_factory(project_toml=project_toml(test_code=TESTS))
    script = [FIX, WEAK_TEST, {"op": "finish"}, REAL_TEST, {"op": "finish", "message": "done"}]
    engine, runtime = make_engine(settings, db, script, race_builders=1, fail_first="bugs")
    card_id = add_card(db, project, **BUG)
    result = await engine.run_card(card_id)
    await engine.checkouts_set_up()
    assert result.card_status is CardStatus.REVIEW, result.reason
    run, journal = events(db, card_id)
    assert len(runtime.sessions) == 1
    assert repro(journal) == ["passes_before_fix", "fails_before_fix"]
    # The fix taken away for the check is back in the work handed over.
    assert git(Path(project.agent_path), "show", f"{run.branch}:fix.py") == "FIXED = True"


async def test_a_fix_with_no_test_is_asked_for_one(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    project = project_factory(project_toml=project_toml(test_code=TESTS))
    script = [FIX, {"op": "finish"}, REAL_TEST, {"op": "finish"}]
    engine, _ = make_engine(settings, db, script, race_builders=1, fail_first="bugs")
    card_id = add_card(db, project, **BUG)
    result = await engine.run_card(card_id)
    assert result.card_status is CardStatus.REVIEW, result.reason
    assert repro(events(db, card_id)[1]) == ["no_tests", "fails_before_fix"]


async def test_a_card_that_is_not_a_bug_report_is_not_checked(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    project = project_factory(project_toml=project_toml(test_code=TESTS))
    engine, _ = make_engine(
        settings, db, [FIX, WEAK_TEST, {"op": "finish"}], race_builders=1, fail_first="bugs"
    )
    card_id = add_card(db, project, title="Add a greeting page", goal="Say hello.")
    result = await engine.run_card(card_id)
    assert result.card_status is CardStatus.REVIEW, result.reason
    assert repro(events(db, card_id)[1]) == []


async def test_switched_off_nothing_is_checked(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    project = project_factory(project_toml=project_toml(test_code=TESTS))
    engine, _ = make_engine(settings, db, [FIX, WEAK_TEST, {"op": "finish"}], race_builders=1)
    card_id = add_card(db, project, **BUG)
    result = await engine.run_card(card_id)
    assert result.card_status is CardStatus.REVIEW, result.reason
    assert repro(events(db, card_id)[1]) == []
