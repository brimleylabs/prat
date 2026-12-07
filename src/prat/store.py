"""Small data-access helpers shared by the engine and the CLI.

Status changes go through the model validators (and so through the domain
state machines); these helpers add the audit event alongside each change.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from prat import paths
from prat.db import as_utc
from prat.db.models import Card, Client, Comment, Event, Project, Run
from prat.domain import (
    Autonomy,
    CardKind,
    CardStatus,
    CommentAuthor,
    Complexity,
    RunStatus,
)
from prat.projects import ProjectSpec, check_project_paths, slugify, validate_slug


class NotFound(LookupError):
    pass


def record_event(
    session: Session,
    kind: str,
    *,
    project_id: int | None = None,
    card_id: int | None = None,
    run_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> Event:
    event = Event(kind=kind, project_id=project_id, card_id=card_id, run_id=run_id, data=data or {})
    session.add(event)
    return event


# Clients ---------------------------------------------------------------------


def add_client(session: Session, name: str, slug: str | None = None) -> Client:
    name = name.strip()
    if not name:
        raise ValueError("client name must not be empty")
    if len(name) > 120:
        raise ValueError("client name is longer than 120 characters")
    slug = validate_slug(slug or slugify(name, 63))
    if session.scalars(select(Client).where(Client.slug == slug)).first() is not None:
        raise ValueError(f"client {slug!r} already exists")
    client = Client(slug=slug, name=name)
    session.add(client)
    session.flush()
    record_event(session, "client.added", data={"slug": slug, "name": name})
    return client


def get_client(session: Session, ref: str | int) -> Client:
    client: Client | None
    if isinstance(ref, int) or str(ref).isdigit():
        client = session.get(Client, int(ref))
    else:
        client = session.scalars(select(Client).where(Client.slug == ref)).first()
    if client is None:
        raise NotFound(f"no client {ref!r}")
    return client


def list_clients(session: Session) -> list[Client]:
    return list(session.scalars(select(Client).order_by(Client.name, Client.slug)))


def remove_client(session: Session, ref: str | int) -> tuple[str, int]:
    """Forget a client. Its projects stay, with no client. Returns the slug and how many
    projects were let go."""
    client = get_client(session, ref)
    released = len(client.projects)
    for project in client.projects:
        project.client = None
    session.delete(client)
    record_event(session, "client.removed", data={"slug": client.slug, "projects": released})
    return client.slug, released


def set_client_author(session: Session, client: Client, author: tuple[str, str] | None) -> None:
    """Commit agents' work on the client's projects as (name, email); None for the
    installation's author. Takes effect at each project's next run."""
    if author is not None:
        name, email = (part.strip() for part in author)
        if not name or not email:
            raise ValueError("a commit author needs both a name and an email")
        if len(name) > 200 or len(email) > 200:
            raise ValueError("the commit author's name and email must be 200 characters or fewer")
        if "@" not in email or any(c in name + email for c in "<>\n"):
            raise ValueError("give a plain name and an email address")
        author = (name, email)
    client.git_author_name, client.git_author_email = author or (None, None)
    record_event(
        session,
        "client.author",
        data={"slug": client.slug, "author": f"{author[0]} <{author[1]}>" if author else None},
    )


def set_project_client(session: Session, project: Project, client: Client | None) -> None:
    project.client = client
    record_event(
        session,
        "project.client",
        project_id=project.id,
        data={"client": client.slug if client else None},
    )


# Projects --------------------------------------------------------------------


def add_project(
    session: Session,
    *,
    slug: str,
    checkout_path: Path,
    agent_path: Path,
    spec: ProjectSpec,
    client: Client | None = None,
) -> Project:
    validate_slug(slug)
    checkout = paths.resolve(checkout_path)
    agent = paths.resolve(agent_path)
    check_project_paths(checkout, agent)
    for other in session.scalars(select(Project)):
        if other.slug == slug:
            raise ValueError(f"project {slug!r} already exists")
        for mine in (checkout, agent):
            for theirs in (other.checkout_path, other.agent_path):
                if paths.is_within(mine, theirs) or paths.is_within(theirs, mine):
                    raise ValueError(f"{mine} overlaps paths of project {other.slug!r}")
    project = Project(
        slug=slug,
        name=spec.name,
        checkout_path=str(checkout),
        agent_path=str(agent),
        default_branch=spec.default_branch,
        config=spec.model_dump(mode="json"),
        client=client,
    )
    session.add(project)
    session.flush()
    data = {"slug": slug, "client": client.slug} if client else {"slug": slug}
    record_event(session, "project.added", project_id=project.id, data=data)
    return project


def get_project(session: Session, ref: str | int) -> Project:
    project: Project | None
    if isinstance(ref, int) or str(ref).isdigit():
        project = session.get(Project, int(ref))
    else:
        project = session.scalars(select(Project).where(Project.slug == ref)).first()
    if project is None:
        raise NotFound(f"no project {ref!r}")
    return project


def list_projects(session: Session, client: Client | None = None) -> list[Project]:
    """All projects, or only one client's."""
    query = select(Project).order_by(Project.slug)
    if client is not None:
        query = query.where(Project.client_id == client.id)
    return list(session.scalars(query))


def remove_project(session: Session, ref: str | int) -> tuple[str, Path, Path]:
    """Forget a project: its cards, runs and records go with it (foreign keys cascade).
    Refused while one of its cards is running. Returns the slug, checkout and agent clone,
    which the caller decides about; nothing on disk is touched here."""
    project = get_project(session, ref)
    busy = session.scalars(
        select(Card.id).where(Card.project_id == project.id, Card.status == CardStatus.RUNNING)
    ).first()
    if busy is not None:
        raise ValueError(f"card {busy} of {project.slug} is running; stop it first")
    found = (project.slug, Path(project.checkout_path), Path(project.agent_path))
    session.execute(delete(Project).where(Project.id == project.id))
    record_event(session, "project.removed", data={"slug": project.slug})
    return found


# Cards -----------------------------------------------------------------------


def add_card(
    session: Session,
    project: Project,
    *,
    title: str,
    goal: str = "",
    acceptance_criteria: str = "",
    complexity: Complexity = Complexity.MEDIUM,
    ready: bool = False,
    autonomy: Autonomy | None = None,
    budget_usd: float | None = None,
    kind: CardKind = CardKind.CHANGE,
) -> Card:
    if not title.strip():
        raise ValueError("card title must not be empty")
    card = Card(
        project=project,
        title=title.strip(),
        goal=goal,
        acceptance_criteria=acceptance_criteria,
        complexity=complexity,
        kind=kind,
        status=CardStatus.READY if ready else CardStatus.DRAFT,
        autonomy=autonomy,
        budget_usd=budget_usd,
    )
    session.add(card)
    session.flush()
    record_event(
        session,
        "card.added",
        project_id=project.id,
        card_id=card.id,
        data={"status": str(card.status)},
    )
    return card


def get_card(session: Session, card_id: int) -> Card:
    card = session.get(Card, card_id)
    if card is None:
        raise NotFound(f"no card {card_id}")
    return card


def list_cards(
    session: Session, project: Project | None = None, client: Client | None = None
) -> list[Card]:
    query = select(Card).order_by(Card.id)
    if project is not None:
        query = query.where(Card.project_id == project.id)
    elif client is not None:
        query = query.join(Project).where(Project.client_id == client.id)
    return list(session.scalars(query))


def set_card_status(
    session: Session, card: Card, status: CardStatus, reason: str | None = None
) -> None:
    previous = card.status
    card.status = status  # validated against the card state machine
    card.status_reason = reason
    record_event(
        session,
        "card.status",
        project_id=card.project_id,
        card_id=card.id,
        data={"from": str(previous), "to": str(status), "reason": reason},
    )


def set_run_status(
    session: Session, run: Run, status: RunStatus, reason: str | None = None
) -> None:
    previous = run.status
    run.status = status  # validated against the run state machine
    if reason is not None:
        run.reason = reason
    record_event(
        session,
        "run.status",
        card_id=run.card_id,
        run_id=run.id,
        data={"from": str(previous), "to": str(status), "reason": reason},
    )


def add_comment(
    session: Session,
    card: Card,
    body: str,
    *,
    author: CommentAuthor = CommentAuthor.HUMAN,
    kind: str = "note",
    run_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> Comment:
    comment = Comment(card=card, body=body, author=author, kind=kind, run_id=run_id, data=data)
    session.add(comment)
    session.flush()
    return comment


def latest_human_comment(session: Session, card: Card) -> str | None:
    query = (
        select(Comment)
        .where(Comment.card_id == card.id, Comment.author == CommentAuthor.HUMAN)
        .order_by(Comment.id.desc())
    )
    comment = session.scalars(query).first()
    return comment.body if comment else None


def human_comments_since_last_run(session: Session, card: Card) -> list[Comment]:
    """Human comments posted after the latest run was created (all if no run yet)."""
    run = latest_run(session, card)
    query = (
        select(Comment)
        .where(Comment.card_id == card.id, Comment.author == CommentAuthor.HUMAN)
        .order_by(Comment.id)
    )
    comments = list(session.scalars(query))
    if run is None:
        return comments
    started = as_utc(run.created_at)
    return [c for c in comments if started is None or (as_utc(c.created_at) or started) >= started]


def latest_verdict(session: Session, card: Card) -> Comment | None:
    query = (
        select(Comment)
        .where(
            Comment.card_id == card.id,
            Comment.author == CommentAuthor.REVIEWER,
            Comment.kind == "verdict",
        )
        .order_by(Comment.id.desc())
    )
    return session.scalars(query).first()


def rework_feedback(session: Session, card: Card) -> str | None:
    """What the next run of a reworked card is told: new human comments plus the
    previous reviewer verdict."""
    parts: list[str] = []
    human = human_comments_since_last_run(session, card)
    if human:
        parts.append("From a person reviewing the card:\n" + "\n\n".join(c.body for c in human))
    verdict = latest_verdict(session, card)
    if verdict is not None:
        parts.append("From the previous automated review:\n" + verdict.body)
    auto = _notes_since_last_run(session, card, "auto_rework")
    if auto:
        parts.append("From PRAT, which sent the card back:\n" + auto[-1].body)
    swarm = _swarm_notes_since_last_run(session, card)
    if swarm:
        parts.append("From PRAT, merging your work into the epic:\n" + swarm[-1].body)
    return "\n\n".join(parts) or None


def auto_reworks_since_person(session: Session, card: Card) -> int:
    """How many times PRAT sent the card back itself since a person last commented on it."""
    comments = sorted(card.comments, key=lambda c: c.id)
    last_person = max((c.id for c in comments if c.author == CommentAuthor.HUMAN), default=0)
    return sum(1 for c in comments if c.kind == "auto_rework" and c.id > last_person)


def _swarm_notes_since_last_run(session: Session, card: Card) -> list[Comment]:
    return _notes_since_last_run(session, card, "swarm_conflict")


def _notes_since_last_run(session: Session, card: Card, kind: str) -> list[Comment]:
    run = latest_run(session, card)
    query = (
        select(Comment).where(Comment.card_id == card.id, Comment.kind == kind).order_by(Comment.id)
    )
    comments = list(session.scalars(query))
    if run is None:
        return comments
    started = as_utc(run.created_at)
    return [c for c in comments if started is None or (as_utc(c.created_at) or started) >= started]


def latest_run(session: Session, card: Card) -> Run | None:
    query = select(Run).where(Run.card_id == card.id).order_by(Run.id.desc())
    return session.scalars(query).first()


def events_for_card(session: Session, card: Card) -> list[Event]:
    query = select(Event).where(Event.card_id == card.id).order_by(Event.id)
    return list(session.scalars(query))


# Questions an agent asks during a run (ask_supervisor), answered by a supervisor or a person


def ask_question(
    session: Session, card: Card, question: str, *, why: str, agent: str, run_id: int | None
) -> Comment:
    data = {"status": "open", "why": why.strip(), "agent": agent}
    return add_comment(
        session, card, question.strip(), author=CommentAuthor.SYSTEM, kind="question",
        run_id=run_id, data=data,
    )  # fmt: skip


def open_questions(session: Session) -> list[Comment]:
    """Every question still waiting for an answer, oldest first."""
    rows = session.scalars(select(Comment).where(Comment.kind == "question").order_by(Comment.id))
    return [c for c in rows if (c.data or {}).get("status") == "open"]


def answer_question(session: Session, question_id: int, answer: str, *, by: str) -> Comment:
    question = session.get(Comment, question_id)
    if question is None or question.kind != "question":
        raise NotFound(f"no question {question_id}")
    if (question.data or {}).get("status") != "open":
        raise ValueError(f"question {question_id} is already answered")
    if not answer.strip():
        raise ValueError("the answer is empty")
    question.data = {**(question.data or {}), "status": "answered", "answered_by": by}
    return add_comment(
        session, question.card, answer.strip(), author=CommentAuthor.HUMAN, kind="answer",
        run_id=question.run_id, data={"question": question_id, "by": by},
    )  # fmt: skip


def answer_to(session: Session, question_id: int) -> Comment | None:
    rows = session.scalars(
        select(Comment).where(Comment.kind == "answer").order_by(Comment.id.desc())
    )
    return next((c for c in rows if (c.data or {}).get("question") == question_id), None)
