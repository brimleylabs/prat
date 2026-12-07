"""Command line for the optional link to a PRAT Hub: ``prat hub ...``.

Registered on PRAT's main command (prat.cli) when it is imported.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer
from rich.markup import escape
from sqlalchemy import select

from prat import store
from prat.cli import _database, _fail, _make_runtime, _settings, _table, app, console
from prat.config import HubLink
from prat.db.models import HubCard
from prat.hub import links, sync
from prat.hub.client import HubError
from prat.hub.triage import propose

hub_app = typer.Typer(no_args_is_help=True, help="The optional link to a PRAT Hub.")
app.add_typer(hub_app, name="hub")


@hub_app.command("status")
def hub_status(ctx: typer.Context) -> None:
    """The link: its settings (never the token), the sync job and the linked projects."""
    settings = _settings(ctx)
    hub = settings.hub
    _, why = sync.job_state(settings)
    console.print(f"url: {escape(hub.url or '(not set)')}")
    token = hub.token_file
    present = token is not None and token.is_file()
    console.print(
        f"token file: {escape(str(token)) if token else '(not set)'}"
        f"{'' if token is None else (' (found)' if present else ' (missing)')}"
    )
    console.print(f"sync job: {escape(why)}")
    if not hub.link:
        console.print("linked projects: none (nothing is sent or received)")
        return
    with _database(ctx) as (_, db), db.session() as session:
        table = _table("Project", "Hub workspace", "Hub project", "Auto-ready", "Cards", "Held")
        for link in hub.link:
            rows = session.scalars(
                select(HubCard).where(
                    HubCard.workspace == link.workspace, HubCard.hub_project == link.hub_project
                )
            ).all()
            table.add_row(
                link.project, link.workspace, link.hub_project, "yes" if link.auto_ready else "no",
                str(len(rows)), str(sum(r.state == sync.HELD for r in rows)),
            )  # fmt: skip
        console.print(table)


@hub_app.command("link")
def hub_link(
    ctx: typer.Context,
    project: Annotated[str, typer.Argument(help="The local project's slug.")],
    workspace: Annotated[str, typer.Option("--workspace", help="The hub workspace.")],
    hub_project: Annotated[str, typer.Option("--hub-project", help="The hub project slug.")],
    auto_ready: Annotated[
        bool, typer.Option("--auto-ready", help="New cards start ready, not draft.")
    ] = False,
) -> None:
    """Allow a project to exchange cards with the hub (adds a [[hub.link]] to config.toml)."""
    settings = _settings(ctx)
    with _database(ctx) as (_, db), db.session() as session:
        try:
            store.get_project(session, project)
        except store.NotFound as exc:
            raise _fail(str(exc)) from exc
    link = HubLink(
        project=project, workspace=workspace, hub_project=hub_project, auto_ready=auto_ready
    )
    links.add_link(settings.config_file, link)
    console.print(f"linked {escape(project)} to {escape(workspace)}/{escape(hub_project)}")


@hub_app.command("unlink")
def hub_unlink(
    ctx: typer.Context, project: Annotated[str, typer.Argument(help="The local project.")]
) -> None:
    """Stop exchanging anything for a project. Its cards stay and are no longer reported."""
    settings = _settings(ctx)
    if not links.remove_link(settings.config_file, project):
        raise _fail(f"project {project!r} is not linked")
    console.print(f"unlinked {escape(project)}")


@hub_app.command("sync")
def hub_sync(
    ctx: typer.Context,
    runtime: Annotated[str | None, typer.Option(help="Runtime for triage passes.")] = None,
) -> None:
    """One sync pass now: pull work, report progress, answer triage."""
    settings = _settings(ctx)
    try:
        client = sync.make_client(settings)
    except HubError as exc:
        raise _fail(str(exc)) from exc

    async def run() -> sync.SyncReport:
        async def triage(task: dict) -> object:  # type: ignore[type-arg]
            return await propose(
                _make_runtime(settings, runtime, None), settings.home, task,
                model=settings.models.get("planner"),
            )  # fmt: skip

        with _database(ctx) as (_, db):
            return await sync.sync_once(settings, db, client, propose=triage)

    try:
        report = asyncio.run(run())
    finally:
        client.close()
    console.print(escape(report.summary()))
    for problem in report.problems:
        console.print(f"[yellow]{escape(problem)}[/yellow]")
    if report.problems:
        raise typer.Exit(1)


@hub_app.command("adopt")
def hub_adopt(
    ctx: typer.Context,
    card: Annotated[int, typer.Argument(help="The local card id.")],
    hub_card: Annotated[str, typer.Argument(help="The hub card's id.")],
    number: Annotated[
        int | None, typer.Option(help="The hub card's number in its workspace.")
    ] = None,
) -> None:
    """Link a card that already exists here to a hub card made for it (for example the cards
    an approved new-project design filed, given hub records afterwards). The hub card is then
    claimed and kept up to date like any other; no second local card is made."""
    settings = _settings(ctx)
    with _database(ctx) as (_, db), db.session() as session:
        try:
            local = store.get_card(session, card)
        except store.NotFound as exc:
            raise _fail(str(exc)) from exc
        link = sync.link_for_local(settings, local.project.slug)
        if link is None:
            raise _fail(f"project {local.project.slug!r} is not linked to the hub (prat hub link)")
        if session.scalars(select(HubCard).where(HubCard.card_id == local.id)).first():
            raise _fail(f"card {card} is already linked to a hub card")
        if session.scalars(select(HubCard).where(HubCard.hub_card_id == hub_card)).first():
            raise _fail(f"hub card {hub_card} is already linked to a card here")
        session.add(
            HubCard(
                card_id=local.id,
                hub_card_id=hub_card,
                workspace=link.workspace,
                hub_project=link.hub_project,
                number=number,
            )
        )
        session.commit()
    console.print(f"card {card} adopted hub card {escape(hub_card)}")


@hub_app.command("approvals")
def hub_approvals(
    ctx: typer.Context, card: Annotated[int, typer.Argument(help="The local card id.")]
) -> None:
    """The hub's approvals of a card, and whether each is for the commit it was merged as."""
    settings = _settings(ctx)
    try:
        client = sync.make_client(settings)
    except HubError as exc:
        raise _fail(str(exc)) from exc
    try:
        with _database(ctx) as (_, db):
            merged, found = sync.approvals(settings, db, client, card)
    except HubError as exc:
        raise _fail(str(exc)) from exc
    finally:
        client.close()
    console.print(f"merged locally as: {escape(merged) if merged else 'not merged yet'}")
    if not found:
        console.print("the hub has no approvals for this card")
        return
    table = _table("Kind", "Commit", "Approved by", "At", "Matches merged commit")
    for a in found:
        verdict = "yes" if a["match"] else ("NO: differs" if merged else "no: not merged")
        table.add_row(
            str(a.get("kind")), str(a.get("commit_sha")), str(a.get("approved_by")),
            str(a.get("at")), verdict,
        )  # fmt: skip
    console.print(table)
