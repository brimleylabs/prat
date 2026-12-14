"""The sync between a local PRAT and a PRAT Hub.

Only projects listed in ``[[hub.link]]`` take part, and that is decided in one place:
:func:`link_for_hub` for cards coming in and :func:`link_for_local` for everything going out.
A project that is not listed never sends or receives anything. Nothing here changes how a card
is built, gated, reviewed, merged or pushed: the hub's cards become local cards (draft, so a
person still decides to run them), and their progress is reported back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from prat import store
from prat.config import HubLink, Settings, load_settings
from prat.db import Database
from prat.db.models import Event, HubCard
from prat.domain import CardStatus, StepName
from prat.hub.client import HubClient, HubError, read_token

log = logging.getLogger(__name__)

HELD = "held_elsewhere"
LINKED = "linked"
# The hub cancelled the card (it answers 410): stopped here, never reported again.
CANCELLED = "cancelled"
GONE = 410
# A status change the hub refused (409) is often "not yet" (merged waits for a person's
# approval) and sometimes "never" (the hub sent the card back): either way it is reported once
# and tried again quietly every REFUSED_RETRY_SECONDS, never every pass.
REFUSED_RETRY_SECONDS = 120
HELD_RETRY_SECONDS = 600
_held_tried: dict[int, float] = {}
_refused: dict[tuple[str, str], float] = {}
# Local card state -> the hub status reported for it.
HUB_STATUS = {
    CardStatus.RUNNING: "building",
    CardStatus.REVIEW: "in_review",
    CardStatus.REWORK: "sent_back",
    CardStatus.DONE: "merged",
}
# A status the hub should have seen just before it, when a card moved faster than a sync.
PRECEDING = {"in_review": "building", "merged": "in_review"}
# Hub statuses after a build is handed in; building again from one passes through sent_back.
REVIEWED = ("in_review", "ready_for_preview", "previewing")
CLAIMING = (CardStatus.RUNNING, CardStatus.REVIEW, CardStatus.REWORK)
MIN_LEASE = 120


@dataclass
class SyncReport:
    created: int = 0
    claimed: int = 0
    held: int = 0
    heartbeats: int = 0
    events: int = 0
    packets: int = 0
    triaged: int = 0
    ignored: int = 0
    # Local ids of cards created ready by this pass: the server queues them at once.
    ready: list[int] = field(default_factory=list)
    # Local ids of cards a person asked to build again on the hub (they are in ``ready`` too).
    resumed: list[int] = field(default_factory=list)
    # Local ids of cards cancelled on the hub: the server stops and cancels them here.
    cancelled: list[int] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    note: str = ""

    def summary(self) -> str:
        if self.note:
            return self.note
        parts = [
            f"{n} {label}"
            for n, label in (
                (self.created, "new cards"),
                (self.claimed, "claimed"),
                (self.held, "held elsewhere"),
                (self.heartbeats, "heartbeats"),
                (self.events, "status events"),
                (self.packets, "packets"),
                (self.triaged, "triaged"),
                (self.ignored, "from unlinked projects, ignored"),
            )
            if n
        ]
        return ", ".join(parts) or "nothing to do"


# The allowlist -----------------------------------------------------------------------------


def link_for_hub(settings: Settings, workspace: str, hub_project: str) -> HubLink | None:
    for link in settings.hub.link:
        if link.workspace == workspace and link.hub_project == hub_project:
            return link
    return None


def link_for_local(settings: Settings, project_slug: str) -> HubLink | None:
    for link in settings.hub.link:
        if link.project == project_slug:
            return link
    return None


def job_state(settings: Settings) -> tuple[bool, str]:
    """Whether the sync job runs under ``prat serve``, and the reason when it does not."""
    hub = settings.hub
    if not hub.enabled:
        return False, "off: [hub] enabled = false"
    if not hub.url or hub.token_file is None:
        return False, "not running: [hub] url and token_file are not both set"
    if hub.sync_seconds is None:
        return False, "not running: [hub] sync_seconds is not set"
    if not hub.link:
        return False, "not running: no [[hub.link]] project is listed"
    return True, f"runs every {hub.sync_seconds:g} seconds"


_links_seen: dict[str, float] = {}


def refresh_links(settings: Settings) -> bool:
    """Take in ``[[hub.link]]`` changes made since the server started (``prat hub link`` and
    ``unlink`` edit config.toml), so a project linked while cards run is synced without a
    restart (Hearth, 2026-12-08, waited for an idle restart behind another build). Only an edit
    of config.toml counts: the first pass notes the file's time, a later pass that sees it change
    reads the links again and replaces the list in place, so everything holding these settings
    sees them. A file that cannot be read keeps the links as they are. Returns whether they
    changed."""
    path = settings.home / "config.toml"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return False
    key = str(path)
    seen = _links_seen.setdefault(key, mtime)
    if mtime == seen:
        return False
    _links_seen[key] = mtime
    try:
        fresh = load_settings(settings.home).hub.link
    except Exception as exc:
        log.warning("hub sync: config.toml could not be read again, links unchanged: %s", exc)
        return False
    if [link.model_dump() for link in fresh] == [link.model_dump() for link in settings.hub.link]:
        return False
    before = {link.project for link in settings.hub.link}
    settings.hub.link[:] = fresh
    after = {link.project for link in fresh}
    log.info(
        "hub sync: links now %s (added %s, removed %s)",
        sorted(after),
        sorted(after - before),
        sorted(before - after),
    )
    return True


def make_client(settings: Settings) -> HubClient:
    if not settings.hub.url:
        raise HubError("[hub] url is not set")
    return HubClient(settings.hub.url, read_token(settings.hub.token_file))


# One pass ----------------------------------------------------------------------------------


def _criteria_text(raw: Any) -> str:
    if isinstance(raw, list):
        return "\n".join(f"- {item}" for item in raw if str(item).strip())
    return str(raw or "")


def _pull(settings: Settings, db: Database, client: HubClient, report: SyncReport) -> list[Any]:
    work = client.work()
    for item in work.get("cards") or []:
        if not isinstance(item, dict):
            continue
        link = link_for_hub(settings, str(item.get("workspace")), str(item.get("project")))
        if link is None:
            report.ignored += 1
            continue
        hub_id = str(item.get("id"))
        with db.session() as session:
            if session.scalars(select(HubCard).where(HubCard.hub_card_id == hub_id)).first():
                continue
            try:
                project = store.get_project(session, link.project)
                card = store.add_card(
                    session,
                    project,
                    title=str(item.get("title") or "Hub card")[:200],
                    goal=str(item.get("goal") or ""),
                    acceptance_criteria=_criteria_text(item.get("criteria")),
                    ready=link.auto_ready,
                )
            except (store.NotFound, ValueError) as exc:
                report.problems.append(f"hub card {hub_id}: {exc}")
                continue
            number = item.get("number")
            session.add(
                HubCard(
                    card_id=card.id,
                    hub_card_id=hub_id,
                    workspace=link.workspace,
                    hub_project=link.hub_project,
                    number=number if isinstance(number, int) else None,
                )
            )
            report.created += 1
            if link.auto_ready:
                report.ready.append(card.id)
    for hub_card_id in work.get("resume") or []:
        _resume(db, client, str(hub_card_id), report)
    return [t for t in work.get("triage") or [] if isinstance(t, dict)]


# Local states a resume request puts back in the queue; the run continues from the saved work.
RESUMABLE = (CardStatus.FAILED, CardStatus.BLOCKED, CardStatus.READY, CardStatus.REWORK)


def _resume(db: Database, client: HubClient, hub_card_id: str, report: SyncReport) -> None:
    """A person asked on the hub to build this card again (its run failed or stalled): queue it
    and tell the hub, which clears the request."""
    with db.session() as session:
        hub = session.scalars(select(HubCard).where(HubCard.hub_card_id == hub_card_id)).first()
        if hub is None:
            return
        card = store.get_card(session, hub.card_id)
        if card.status in RESUMABLE:
            if card.status in (CardStatus.FAILED, CardStatus.BLOCKED):
                # Notes people (or the supervisor) added since the last run go to the next one:
                # only a rework run is given them (store.rework_feedback).
                again = (
                    CardStatus.REWORK
                    if store.human_comments_since_last_run(session, card)
                    else CardStatus.READY
                )
                store.set_card_status(session, card, again, "resumed from the hub")
                session.commit()
            report.ready.append(card.id)
            report.resumed.append(card.id)
            note = "queued again"
        else:
            note = f"not queued: the card is {card.status} here"
    client.resumed(hub_card_id, note)


def _packet(session: Any, hub: HubCard) -> dict[str, Any] | None:
    card = store.get_card(session, hub.card_id)
    run = store.latest_run(session, card)
    if run is None or not run.head_commit:
        return None
    gates: list[dict[str, Any]] = []
    for step in run.steps:
        if step.name == StepName.VERIFY:
            gates = [
                {
                    "name": str(g.get("name") or ""),
                    "passed": bool(g.get("passed")),
                    "exit_code": g.get("exit_code"),
                }
                for g in (step.detail or {}).get("gates") or []
                if isinstance(g, dict)
            ]
    verdict = store.latest_verdict(session, card)
    lesson = next(
        (c.body for c in reversed(card.comments) if c.kind == "lesson"),
        "",
    )
    return {
        "commit_sha": run.head_commit,
        "gates": gates,
        "verdict": str((verdict.data or {}).get("verdict") or "") if verdict else "",
        "criteria": [line.lstrip("- ").strip() for line in card.acceptance_criteria.splitlines()],
        "lesson": lesson,
        "diff_summary": card.summary or run.summary or "",
    }


def _stopped(card: Any, reason: str) -> dict[str, Any]:
    """Live progress for a card whose run stopped: why, and how to start it again."""
    out = _progress(card) or {}
    out["step"] = "stopped"
    out["note"] = " ".join(
        f"Stopped: {reason or 'the run failed'}. Resume the card to build it again.".split()
    )[:500]
    return out


def _progress(card: Any) -> dict[str, Any] | None:
    """What the card's latest run is doing now, for the hub: the builder's own report_progress
    (phase, done of total), the running step and the cost so far."""
    runs = sorted(card.runs, key=lambda r: r.id)
    if not runs:
        return None
    run = runs[-1]
    live = run.live or {}
    reported = live.get("progress") if isinstance(live.get("progress"), dict) else {}
    step = next((str(s.name) for s in run.steps if str(s.status) == "running"), "")
    out: dict[str, Any] = {"step": step[:40], "cost_usd": round(float(run.cost_usd or 0), 2)}
    # What the agent is doing this minute: its task in progress, else its latest thought.
    tasks = [t for t in live.get("tasks") or [] if isinstance(t, dict)]
    doing = next((str(t.get("subject")) for t in tasks if t.get("status") == "in_progress"), "")
    if not doing and isinstance(live.get("thought"), str):
        doing = live["thought"]
    if doing:
        out["note"] = " ".join(doing.split())[:500]
    if tasks:
        out["tasks_done"] = sum(1 for t in tasks if t.get("status") == "completed")
        out["tasks_total"] = len(tasks)
    if reported:
        out["phase"] = str(reported.get("phase") or "")[:200]
        for key in ("done", "total"):
            value = reported.get(key)
            if isinstance(value, int | float) and 0 <= value <= 1000:
                out[key] = int(value)
    return out


def _cancelled_on_hub(db: Database, hub_id: int, report: SyncReport) -> None:
    """The hub cancelled this card: stop reporting it, and have the server cancel it here."""
    with db.session() as session:
        hub = session.get(HubCard, hub_id)
        if hub is None:
            return
        hub.state = CANCELLED
        card = store.get_card(session, hub.card_id)
        if card.status not in (CardStatus.DONE, CardStatus.CANCELLED):
            report.cancelled.append(card.id)
        session.commit()


def _push_card(
    settings: Settings, db: Database, client: HubClient, hub_id: int, report: SyncReport
) -> None:
    lease = max(MIN_LEASE, int(3 * (settings.hub.sync_seconds or 0)))
    with db.session() as session:
        hub = session.get(HubCard, hub_id)
        if hub is None:
            return
        card = store.get_card(session, hub.card_id)
        # The one place outgoing traffic is allowed: the card's project must still be listed.
        if link_for_local(settings, card.project.slug) is None:
            return
        if hub.state == HELD:
            # Held by another runner when we tried: ask again now and then, since that lease may
            # have lapsed (it used to stay held, and silent, for good).
            last = _held_tried.get(hub.id, -HELD_RETRY_SECONDS)
            if time.monotonic() - last < HELD_RETRY_SECONDS:
                return
            _held_tried[hub.id] = time.monotonic()
            hub.state, hub.claimed = LINKED, False
        if hub.state != LINKED:
            return
        status, reason = card.status, card.status_reason or ""
        # A card adopted after it finished here (prat hub adopt) is claimed too, so its hub card
        # can be walked to merged like the rest.
        if (
            status in CLAIMING or (status == CardStatus.DONE and hub.reported is None)
        ) and not hub.claimed:
            if not client.claim(hub.hub_card_id, lease):
                hub.state = HELD
                _held_tried[hub.id] = time.monotonic()
                report.held += 1
                return
            hub.claimed = True
            report.claimed += 1
            session.commit()
        if not hub.claimed:
            return
        wanted = HUB_STATUS.get(status)
        if wanted and wanted != hub.reported:
            for to_status in _path(hub.reported, wanted):
                key = (hub.hub_card_id, to_status)
                if (
                    time.monotonic() - _refused.get(key, -REFUSED_RETRY_SECONDS)
                    < REFUSED_RETRY_SECONDS
                ):
                    return  # refused a moment ago: wait before asking again
                try:
                    client.event(hub.hub_card_id, to_status, reason if to_status == wanted else "")
                except HubError as exc:
                    if exc.status != 409:
                        raise
                    if key not in _refused:
                        report.problems.append(
                            f"hub card {hub.hub_card_id}: the hub refused {hub.reported or 'start'}"
                            f" -> {to_status} (local status {status}); trying again every "
                            f"{REFUSED_RETRY_SECONDS} s without logging"
                        )
                    _refused[key] = time.monotonic()
                    return
                _refused.pop(key, None)
                hub.reported = to_status
                report.events += 1
                session.commit()
        # Heartbeats after the status: a card built again after a send-back is still sent_back on
        # the hub until "building" is posted, and a heartbeat before that answered 409 and stopped
        # the pass, so the hub showed sent_back and stale progress for the whole rework (card 65).
        if status == CardStatus.RUNNING:
            client.heartbeat(hub.hub_card_id, lease, _progress(card))
            report.heartbeats += 1
        elif status in (CardStatus.FAILED, CardStatus.BLOCKED) and hub.reported == "building":
            # The hub has no "failed": say so in the card's live progress, so nobody reads a
            # stopped card as still building. Sent while it stays stopped (a few bytes a sync).
            client.heartbeat(hub.hub_card_id, lease, _stopped(card, reason))
            report.heartbeats += 1
        if status == CardStatus.REVIEW:
            packet = _packet(session, hub)
            if packet is not None and packet["commit_sha"] != hub.packet_commit:
                client.packet(hub.hub_card_id, packet)
                hub.packet_commit = packet["commit_sha"]
                report.packets += 1


def _path(reported: str | None, wanted: str) -> list[str]:
    """The hub statuses to post, in order, to move a card from ``reported`` to ``wanted``: a
    card that moved faster than a sync (or came back from sent_back) passes through each status
    the hub expects before it, e.g. sent_back -> building -> in_review -> merged."""
    if wanted == "building" and reported in REVIEWED:
        # Built again after review (a rework run): the hub card goes back through sent_back.
        return ["sent_back", "building"]
    path = [wanted]
    current = wanted
    while (before := PRECEDING.get(current)) is not None and before != reported:
        path.insert(0, before)
        current = before
    return path


def push_all(settings: Settings, db: Database, client: HubClient, report: SyncReport) -> None:
    with db.session() as session:
        ids = list(session.scalars(select(HubCard.id).order_by(HubCard.id)))
    for hub_id in ids:
        try:
            _push_card(settings, db, client, hub_id, report)
        except HubError as exc:
            if exc.status == GONE:
                _cancelled_on_hub(db, hub_id, report)
                continue
            report.problems.append(f"hub card row {hub_id}: {exc}")


def _sync_blocking(
    settings: Settings, db: Database, client: HubClient, report: SyncReport
) -> list[Any]:
    tasks = _pull(settings, db, client, report)
    push_all(settings, db, client, report)
    return tasks


Propose = Callable[[dict[str, Any]], Any]


async def sync_once(
    settings: Settings,
    db: Database,
    client: HubClient,
    *,
    propose: Propose | None = None,
) -> SyncReport:
    """One pass: pull work, create draft cards, report progress, answer triage.

    With no project listed nothing is requested at all. ``propose`` runs a triage pass for a
    task and returns ``(outcome, payload)`` or None; without it triage tasks wait.
    """
    report = SyncReport()
    if not settings.hub.link:
        report.note = "no [[hub.link]] project is listed: nothing was requested"
        return report
    try:
        tasks = await asyncio.to_thread(_sync_blocking, settings, db, client, report)
    except HubError as exc:
        report.problems.append(str(exc))
        return report
    workspaces = {link.workspace for link in settings.hub.link}
    for task in tasks:
        if propose is None or str(task.get("workspace")) not in workspaces:
            continue
        try:
            proposal = await propose(task)
            if proposal is None:
                report.problems.append(f"request {task.get('request_id')}: no usable proposal")
                continue
            outcome, payload = proposal
            await asyncio.to_thread(client.triage, str(task.get("request_id")), outcome, payload)
            report.triaged += 1
        except HubError as exc:
            report.problems.append(f"request {task.get('request_id')}: {exc}")
    return report


async def watch(
    settings: Settings,
    db: Database,
    stop: asyncio.Event,
    *,
    propose: Propose | None = None,
    client_factory: Callable[[Settings], HubClient] = make_client,
    on_ready: Callable[[list[int]], None] | None = None,
    on_cancel: Callable[[list[int]], None] | None = None,
) -> None:
    """The server's sync loop; started only when :func:`job_state` says it runs.

    ``on_ready`` gets the cards a pass created ready, so the server can queue them at once
    instead of waiting for its ready-card sweep (which leaves young cards alone for a while).
    """
    every = settings.hub.sync_seconds or 60.0
    while not stop.is_set():
        refresh_links(settings)
        try:
            client = client_factory(settings)
            try:
                report = await sync_once(settings, db, client, propose=propose)
            finally:
                client.close()
            for problem in report.problems:
                log.warning("hub sync: %s", problem)
            if on_ready is not None and report.ready:
                on_ready(report.ready)
            if on_cancel is not None and report.cancelled:
                on_cancel(report.cancelled)
        except HubError as exc:
            log.warning("hub sync: %s", exc)
        except Exception:
            log.exception("hub sync failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=every)


def start(
    settings: Settings,
    db: Database,
    stop: asyncio.Event,
    *,
    propose: Propose | None = None,
    client_factory: Callable[[Settings], HubClient] = make_client,
    on_ready: Callable[[list[int]], None] | None = None,
    on_cancel: Callable[[list[int]], None] | None = None,
) -> asyncio.Task[None] | None:
    """Start the loop under ``prat serve``, or return None (and do nothing) when it is off."""
    if not job_state(settings)[0]:
        return None
    return asyncio.create_task(
        watch(
            settings,
            db,
            stop,
            propose=propose,
            client_factory=client_factory,
            on_ready=on_ready,
            on_cancel=on_cancel,
        )
    )


# Approvals ---------------------------------------------------------------------------------


def merged_commit(db: Database, card_id: int) -> str | None:
    with db.session() as session:
        event = session.scalars(
            select(Event)
            .where(Event.kind == "card.merged", Event.card_id == card_id)
            .order_by(Event.id.desc())
        ).first()
        return str((event.data or {}).get("commit") or "") or None if event else None


def same_commit(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    if len(a) < 7 or len(b) < 7:
        return False
    return a.startswith(b) or b.startswith(a)


def approvals(
    settings: Settings, db: Database, client: HubClient, card_id: int
) -> tuple[str | None, list[dict[str, Any]]]:
    """The hub's approvals of a local card, each marked ``match`` against the commit the card
    was merged as locally. Returns (merged commit or None, approvals)."""
    with db.session() as session:
        hub = session.scalars(select(HubCard).where(HubCard.card_id == card_id)).first()
        if hub is None:
            raise HubError(f"card {card_id} did not come from a hub")
        slug = store.get_card(session, card_id).project.slug
        hub_card_id = hub.hub_card_id
    if link_for_local(settings, slug) is None:
        raise HubError(f"project {slug!r} is not linked to the hub")
    merged = merged_commit(db, card_id)
    found = []
    for item in client.approvals(hub_card_id):
        sha = str(item.get("commit_sha") or "")
        found.append({**item, "match": bool(merged and sha and same_commit(sha, merged))})
    return merged, found
