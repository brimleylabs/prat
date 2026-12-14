"""A reviewer's send-back on a card that was queued (submit, as the server does) runs again."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from conftest import WRITE_GREET, add_card, make_engine, project_toml
from prat import store
from prat.config import Settings
from prat.db import Database, Project
from prat.domain import CardStatus
from prat.engine import FakeReviewer
from prat.engine.interfaces import ReviewRequest, ReviewResult, Verdict


class OnceNotMet(FakeReviewer):
    async def review(self, request: ReviewRequest) -> ReviewResult:
        self.verdict = Verdict.NOT_MET if not self.requests else Verdict.MET
        self.fix_list = ["fix the greeting"] if not self.requests else []
        return await super().review(request)


async def test_a_queued_card_the_reviewer_sends_back_is_run_again_not_cancelled(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    settings.auto_reworks = 2
    project = project_factory(project_toml=project_toml(test_code="import sys; sys.exit(0)"))
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, WRITE_GREET * 3, reviewer=OnceNotMet())
    await engine.submit(card_id)
    for _ in range(600):
        if not engine.scheduled_cards() and not engine._setups:
            break
        await asyncio.sleep(0.05)
    with db.session() as session:
        card = store.get_card(session, card_id)
        assert card.status is CardStatus.REVIEW, (card.status, card.status_reason)
        assert len(card.runs) == 2


async def test_a_cancel_after_the_run_started_never_marks_the_card_cancelled_in_queue(
    settings: Settings, db: Database, project_factory: Callable[..., Project]
) -> None:
    """Card 63, 2026-12-13: a cancel landing as the finished run let go turned the card it had
    just sent back into "cancelled in queue", so the rework never ran."""
    import pytest

    project = project_factory(project_toml=project_toml(test_code="import sys; sys.exit(0)"))
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, WRITE_GREET)

    async def drive_then_cancelled(run_id: int, cid: int) -> None:
        with db.session() as session:
            store.set_card_status(
                session, store.get_card(session, cid), CardStatus.REWORK, "sent back"
            )
        raise asyncio.CancelledError

    engine._drive = drive_then_cancelled  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        await engine.run_card(card_id)
    with db.session() as session:
        assert store.get_card(session, card_id).status is CardStatus.REWORK
