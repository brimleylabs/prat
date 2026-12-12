"""The reviewer knows PRAT, not the builder, writes commit messages."""

from __future__ import annotations

from prat.engine.prompts import CRITIC_ROLE


def test_the_reviewer_is_told_prat_writes_commit_messages() -> None:
    assert "PRAT, not the author, writes the commit messages" in CRITIC_ROLE
