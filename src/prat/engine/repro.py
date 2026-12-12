"""Fail first: a fix comes with a test that fails without it (``fail_first`` setting).

For a card that reports a bug, PRAT takes the builder's work as it ends its turn, puts every file
that is not a test back as it was at the card's start, and runs the project's test gates. The
builder's new or changed tests should fail there: a test that passes on the code from before the
fix does not show the reported problem, so it cannot show the fix either. The worktree is put
back to the builder's work afterwards.

The check runs once per builder. What it finds goes back to the builder as feedback; a second
finding only tells the reviewer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from prat.changes import is_test_path
from prat.git import Git

# Words a bug report uses. Matched on the card's title and goal.
BUG_WORDS = re.compile(
    r"\b(bugs?|regressions?|broken|breaks|crash(es|ed)?|incorrect(ly)?|wrong(ly)?|"
    r"fix(es)?|faulty|errors?|fails?|failing|should (be|show|return|produce))\b",
    re.IGNORECASE,
)


def looks_like_bug(title: str, goal: str) -> bool:
    """Whether the card reads as a bug report."""
    return bool(BUG_WORDS.search(f"{title}\n{goal}"))


@dataclass(frozen=True)
class Split:
    tests: list[str]
    # Every other changed path, with whether it existed at the base.
    others: list[tuple[str, bool]]


def split_changes(worktree: Path, base: str, commit: str) -> Split:
    """The paths ``commit`` changes against ``base``: tests, and the rest."""
    git = Git(worktree)
    out = git.run("diff", "--name-status", "--no-renames", "-z", base, commit, check=False)
    fields = [f for f in out.stdout.split("\0") if f] if out.ok else []
    tests: list[str] = []
    others: list[tuple[str, bool]] = []
    for status, path in zip(fields[0::2], fields[1::2], strict=False):
        if is_test_path(path):
            if status != "D":
                tests.append(path)
        else:
            others.append((path, status != "A"))
    return Split(tests, others)


def revert_fix(worktree: Path, base: str, others: Iterable[tuple[str, bool]]) -> None:
    """Put every changed file that is not a test back as it was at ``base``."""
    git = Git(worktree)
    existed = [path for path, was in others if was]
    for path, was in others:
        if not was:
            (worktree / path).unlink(missing_ok=True)
    for start in range(0, len(existed), 50):
        git.run("restore", f"--source={base}", "--worktree", "--", *existed[start : start + 50])


def test_gates(gates: Sequence[str]) -> list[str]:
    """The gates that run tests: those named for tests, else every gate but setup."""
    named = [g for g in gates if "test" in g.lower()]
    return named or [g for g in gates if g != "setup"]


def no_tests_feedback() -> str:
    return (
        "Before you finish: this card reports a bug, and your work changes no test. Add a test "
        "that reproduces each reported problem: it must fail on the code as it was before your "
        "fix and pass with it. PRAT checks this by running your tests against the old code."
    )


def passed_feedback(tests: Sequence[str]) -> str:
    shown = ", ".join(tests[:10])
    return (
        "Before you finish: PRAT put every file you changed that is not a test back as it was "
        f"before your work and ran the tests, with your test changes ({shown}) kept. They all "
        "passed, so none of them reproduces the reported problem: they would pass with or "
        "without your fix. For each reported problem, add or change a test so it fails on the "
        "old code and passes on yours, run it against your fix, then finish again."
    )


def instruction() -> str:
    """The builder's instruction for a card that reports a bug."""
    return (
        "This card reports a bug. Before changing the code, write a test that reproduces each "
        "reported problem and run it to see it fail; then fix the code and see it pass. When you "
        "finish, PRAT runs your tests against the code as it was before your change and expects "
        "them to fail there."
    )
