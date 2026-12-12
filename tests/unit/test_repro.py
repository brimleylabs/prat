"""Which cards read as bug reports, and which gates run tests (prat.engine.repro)."""

from __future__ import annotations

from prat.engine import repro
from prat.engine.prompts import CRITIC_ROLE


def test_bug_reports_are_recognised() -> None:
    assert repro.looks_like_bug("Three regressions: cursor column", "")
    assert repro.looks_like_bug("Totals", "The total is wrong for empty carts.")
    assert repro.looks_like_bug("Export", "It should show 0.5 kB.")
    assert not repro.looks_like_bug("Add a greeting page", "Say hello on the home page.")
    assert not repro.looks_like_bug("Prefix tables", "Rename the prefix of every table.")


def test_test_gates_prefers_gates_named_for_tests() -> None:
    assert repro.test_gates(["setup", "lint", "test"]) == ["test"]
    assert repro.test_gates(["setup", "check"]) == ["check"]


def test_the_reviewer_is_told_prat_writes_commit_messages() -> None:
    assert "PRAT, not the author, writes the commit messages" in CRITIC_ROLE
