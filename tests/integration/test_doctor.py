"""prat doctor: cards whose status, runs and hub record disagree (training run, 2026-12-13)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from conftest import WRITE_GREET, add_card, make_engine
from prat import doctor, store
from prat.config import Settings
from prat.db import Card, Database, HubCard, Project
from prat.domain import CardStatus

OLD = datetime.now(UTC) - timedelta(minutes=30)


def age(db: Database, card_id: int, **values: object) -> None:
    with db.session() as session:
        session.execute(update(Card).where(Card.id == card_id).values(updated_at=OLD, **values))


def kinds(db: Database, settings: Settings) -> dict[int, str]:
    return {f.card_id: f.kind for f in doctor.diagnose(db, settings.stale_run_seconds)}


async def test_a_ready_card_nothing_started_is_queued_idle(
    settings: Settings, db: Database, project: Project
) -> None:
    card_id = add_card(db, project)
    assert kinds(db, settings) == {}  # just made: may be about to start
    age(db, card_id)
    assert kinds(db, settings) == {card_id: "queued_idle"}


async def test_a_card_the_queue_cancelled_after_its_run_is_restored_to_rework(
    settings: Settings, db: Database, project: Project
) -> None:
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, WRITE_GREET)
    await engine.run_card(card_id)
    age(db, card_id, status=CardStatus.CANCELLED, status_reason=doctor.QUEUE_CANCEL_REASON)
    findings = doctor.diagnose(db, settings.stale_run_seconds)
    assert [(f.kind, f.safe_to_repair) for f in findings] == [("cancelled_after_run", True)]
    assert [f.card_id for f in doctor.repair(db, findings)] == [card_id]
    with db.session() as session:
        card = store.get_card(session, card_id)
        assert card.status is CardStatus.REWORK and card.status_reason == doctor.RESTORED_REASON
    assert doctor.repair(db, findings) == []  # already restored: not moved twice


async def test_a_person_cancelling_a_card_is_left_alone(
    settings: Settings, db: Database, project: Project
) -> None:
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, WRITE_GREET)
    await engine.run_card(card_id)
    age(db, card_id, status=CardStatus.CANCELLED, status_reason="cancelled")
    assert kinds(db, settings) == {}


async def test_a_hub_card_left_behind_the_local_status_is_drift(
    settings: Settings, db: Database, project: Project
) -> None:
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, WRITE_GREET)
    await engine.run_card(card_id)  # now in review here
    with db.session() as session:
        hub = HubCard(card_id=card_id, hub_card_id="hc-1", workspace="w", hub_project="p")
        hub.state, hub.claimed, hub.reported = "linked", True, "sent_back"
        session.add(hub)
    age(db, card_id)
    found = doctor.diagnose(db, settings.stale_run_seconds)
    assert [(f.kind, f.hub_card_id) for f in found] == [("hub_drift", "hc-1")]
    assert "expected in_review" in found[0].detail
