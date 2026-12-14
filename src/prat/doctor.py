"""Find work whose recorded state disagrees with what is happening, and repair what is safe.

PRAT's cards live in three records at once: this database, the hub (when a card is linked) and the
server's own queue. Each one was right by itself during the 2026-12-13 training run while the
combination was wrong: a reviewer's send-back cancelled in the queue while the hub still said
"building", a rework nothing queued, a hub card left on "sent_back" through a whole rework. Nobody
compared the records, so the work waited until a person noticed.

`diagnose` compares them and names each disagreement with what would repair it. `repair` applies
only repairs that cannot lose work: a card cancelled by the queue right after its run succeeded goes
back to rework. Everything else is reported for the server (which queues ready and rework cards on
its own) or a person to act on. A supervising agent can run `prat doctor --json` on a timer and
escalate what it cannot fix.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update

from prat import store
from prat.db import Card, Database, HubCard
from prat.domain import CardStatus, RunStatus

# How long a card may wait in a state before it counts as stuck.
QUEUED_GRACE = timedelta(minutes=5)
HUB_GRACE = timedelta(minutes=3)
# The hub status each local status should have reached (prat.hub.sync.HUB_STATUS).
HUB_EXPECTED = {
    CardStatus.RUNNING: "building",
    CardStatus.REVIEW: "in_review",
    CardStatus.REWORK: "sent_back",
    CardStatus.DONE: "merged",
}
# A cancel the queue applied to a card whose run had just finished (prat.engine.orchestrator).
QUEUE_CANCEL_REASON = "cancelled in queue"
RESTORED_REASON = "restored by prat doctor: the queue cancelled it right after its run finished"


@dataclass
class Finding:
    kind: str
    card_id: int
    detail: str
    repair: str
    hub_card_id: str | None = None
    safe_to_repair: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def diagnose(db: Database, stale_run_seconds: float, now: datetime | None = None) -> list[Finding]:
    """Every disagreement between a card's status, its runs and its hub record."""
    now = now or datetime.now(UTC)
    found: list[Finding] = []
    stale = timedelta(seconds=max(stale_run_seconds, 1.0) * 3)
    with db.session() as session:
        hub_of = {h.card_id: h for h in session.scalars(select(HubCard))}
        for card in session.scalars(select(Card)):
            hub = hub_of.get(card.id)
            hub_id = hub.hub_card_id if hub is not None else None
            updated = _utc(card.updated_at) or now
            latest = store.latest_run(session, card)
            running = latest is not None and latest.status == RunStatus.RUNNING
            if (
                card.status in (CardStatus.READY, CardStatus.REWORK)
                and card.hold_reason is None
                and card.parent_id is None
                and not running
                and now - updated > QUEUED_GRACE
            ):
                found.append(
                    Finding(
                        "queued_idle",
                        card.id,
                        f"{card.status} for {_minutes(now - updated)} with no run started",
                        "the server queues it on its next sweep; if it stays, restart the server",
                        hub_id,
                    )
                )
            if running and latest is not None:
                beat = _utc(latest.heartbeat_at)
                if beat is None or now - beat > stale:
                    found.append(
                        Finding(
                            "stale_run",
                            card.id,
                            f"run {latest.id} is running with no heartbeat for "
                            f"{_minutes(now - beat) if beat else 'ever'}",
                            "the server recovers it as an interrupted run; "
                            "if it stays, restart the server",
                            hub_id,
                        )
                    )
            if (
                card.status == CardStatus.CANCELLED
                and card.status_reason == QUEUE_CANCEL_REASON
                and latest is not None
                and latest.status == RunStatus.SUCCEEDED
            ):
                found.append(
                    Finding(
                        "cancelled_after_run",
                        card.id,
                        f"cancelled in the queue just after run {latest.id} succeeded",
                        "restore it to rework so its reviewer's send-back is built "
                        "(prat doctor --fix)",
                        hub_id,
                        safe_to_repair=True,
                    )
                )
            if hub is not None and hub.state == "linked" and hub.claimed:
                expected = HUB_EXPECTED.get(card.status)
                if expected and hub.reported != expected and now - updated > HUB_GRACE:
                    found.append(
                        Finding(
                            "hub_drift",
                            card.id,
                            f"local {card.status}, hub last told {hub.reported or 'nothing'} "
                            f"(expected {expected}) for {_minutes(now - updated)}",
                            "the hub sync reports it on its next pass; "
                            "if it stays, read the sync's problems",
                            hub_id,
                        )
                    )
    return found


def repair(db: Database, findings: list[Finding]) -> list[Finding]:
    """Apply the repairs that cannot lose work. Returns the findings repaired."""
    done = []
    for finding in findings:
        if not finding.safe_to_repair or finding.kind != "cancelled_after_run":
            continue
        with db.session() as session:
            # Cancelled is final in the card state machine; this one was never meant to be, so the
            # row is moved back directly and the move recorded as its own event.
            moved = session.execute(  # type: ignore[attr-defined]
                update(Card)
                .where(
                    Card.id == finding.card_id,
                    Card.status == CardStatus.CANCELLED,
                    Card.status_reason == QUEUE_CANCEL_REASON,
                )
                .values(status=CardStatus.REWORK, status_reason=RESTORED_REASON)
            ).rowcount
            if moved:
                card = store.get_card(session, finding.card_id)
                store.record_event(
                    session,
                    "card.restored",
                    project_id=card.project_id,
                    card_id=card.id,
                    data={"from": "cancelled", "to": "rework", "by": "prat doctor"},
                )
                done.append(finding)
    return done


def _minutes(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"
