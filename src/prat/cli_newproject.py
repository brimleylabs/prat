"""Command line for new projects: an idea, the architect's proposal, approval, creation.

Registered on PRAT's main command (prat.cli) when it is imported, as ``prat newproject``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated

import typer
from rich.markdown import Markdown
from rich.markup import escape

from prat import newproject
from prat.cli import (
    RuntimeOption,
    ScriptOption,
    _database,
    _fail,
    _make_runtime,
    _table,
    app,
    console,
)

newproject_app = typer.Typer(
    no_args_is_help=True,
    help="New projects: describe an idea, review the architect's proposal, approve to create it.",
)
app.add_typer(newproject_app, name="newproject")


def _draft(ctx: typer.Context, proposal_id: str, runtime: str | None, script: object) -> None:
    with _database(ctx) as (settings, db):
        agent = _make_runtime(settings, runtime, script)  # type: ignore[arg-type]
        console.print("the architect is studying the ecosystem and drafting the proposal...")
        proposal = asyncio.run(newproject.draft_for(settings, db, agent, proposal_id))
    _print(proposal)


def _print(proposal: newproject.Proposal) -> None:
    console.print(
        f"[bold]{escape(proposal.name)}[/bold]  id {proposal.id}  [{proposal.status}]"
        f"  cost ${proposal.cost_usd:.2f}"
    )
    if proposal.error:
        console.print(f"[red]{escape(proposal.error)}[/red]")
    if proposal.proposal:
        console.print(Markdown(newproject.architecture_markdown(proposal)))
    if proposal.status == "proposed":
        console.print(
            f"\nApprove it with [bold]prat newproject approve {proposal.id}[/bold], or ask for "
            f'changes with [bold]prat newproject revise {proposal.id} "..."[/bold].'
        )
    if proposal.status == "created":
        console.print(f"\nProject [bold]{proposal.project}[/bold]; cards {proposal.cards}.")


@newproject_app.command("start")
def start(
    ctx: typer.Context,
    title: Annotated[str, typer.Argument(help="A short title for the idea.")],
    idea: Annotated[str, typer.Option("--idea", help="What it does, for whom, and why.")],
    users: Annotated[str, typer.Option(help="Who uses it.")] = "",
    constraints: Annotated[str, typer.Option(help="Anything it must or must not do.")] = "",
    client: Annotated[str | None, typer.Option(help="The client it is for.")] = None,
    draft: Annotated[
        bool, typer.Option("--draft/--no-draft", help="Draft the proposal now.")
    ] = True,
    runtime: RuntimeOption = None,
    script: ScriptOption = None,
) -> None:
    """Describe an idea; the architect proposes how to build it."""
    with _database(ctx) as (settings, _db):
        try:
            proposal = newproject.start(
                settings.home,
                title=title,
                idea=idea,
                users=users,
                constraints=constraints,
                client=client,
            )
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    console.print(f"idea recorded as proposal {proposal.id}")
    if draft:
        _draft(ctx, proposal.id, runtime, script)


@newproject_app.command("list")
def list_(ctx: typer.Context) -> None:
    """Every new-project proposal, newest first."""
    with _database(ctx) as (settings, _db):
        rows = newproject.all_proposals(settings.home)
    if not rows:
        console.print("no new-project proposals")
        return
    table = _table("id", "name", "status", "project", "cost", "updated")
    for p in rows:
        table.add_row(
            p.id,
            escape(p.name),
            p.status,
            p.project or "",
            f"${p.cost_usd:.2f}",
            datetime.fromtimestamp(p.updated_at).strftime("%Y-%m-%d %H:%M"),
        )
    console.print(table)


@newproject_app.command("show")
def show(
    ctx: typer.Context,
    proposal_id: str,
    plain: Annotated[
        bool, typer.Option("--plain", help="Status and the proposal as plain text, for a thread.")
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Status, project, cards and milestones as JSON (each milestone filed as the card "
            "at the same position), for tools.",
        ),
    ] = False,
) -> None:
    """A proposal: the architecture, status and what happened."""
    with _database(ctx) as (settings, _db):
        try:
            proposal = newproject.get(settings.home, proposal_id)
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    if as_json:
        import json

        plan = proposal.proposal or {}
        typer.echo(
            json.dumps(
                {
                    "id": proposal.id,
                    "status": proposal.status,
                    "name": proposal.name,
                    "slug": proposal.slug,
                    "project": proposal.project,
                    "cards": proposal.cards,
                    "milestones": [
                        {
                            k: m.get(k)
                            for k in ("title", "goal", "acceptance_criteria", "depends_on")
                        }
                        for m in plan.get("milestones") or []
                    ],
                }
            )
        )
        return
    if plain:
        typer.echo(f"status: {proposal.status}")
        typer.echo(f"project: {proposal.project or ''}")
        typer.echo(f"cards: {' '.join(str(c) for c in proposal.cards)}")
        typer.echo(f"error: {proposal.error}")
        typer.echo("")
        typer.echo(newproject.plain_text(proposal) if proposal.proposal else "")
        return
    _print(proposal)
    for h in proposal.history:
        when = datetime.fromtimestamp(h["at"]).strftime("%m-%d %H:%M")
        console.print(f"  {when} {h['by']}: {h['kind']}: {escape(h['text'][:200])}")


@newproject_app.command("revise")
def revise(
    ctx: typer.Context,
    proposal_id: str,
    feedback: Annotated[str, typer.Argument(help="What should change.")],
    runtime: RuntimeOption = None,
    script: ScriptOption = None,
) -> None:
    """Ask for changes; the architect revises the proposal."""
    with _database(ctx) as (settings, _db):
        try:
            newproject.ask_for_changes(settings.home, proposal_id, feedback)
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    _draft(ctx, proposal_id, runtime, script)


@newproject_app.command("redraft")
def redraft(
    ctx: typer.Context, proposal_id: str, runtime: RuntimeOption = None, script: ScriptOption = None
) -> None:
    """Draft a proposal again after it failed."""
    with _database(ctx) as (settings, _db):
        try:
            newproject.retry(settings.home, proposal_id)
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    _draft(ctx, proposal_id, runtime, script)


@newproject_app.command("approve")
def approve(
    ctx: typer.Context,
    proposal_id: str,
    onto: Annotated[
        str | None,
        typer.Option(
            help="File the cards onto this existing project (its repository and hosting were "
            "set up first) instead of creating a new repository."
        ),
    ] = None,
) -> None:
    """Approve a proposal: create the repository, register the project and file its cards."""
    with _database(ctx) as (settings, db):
        try:
            proposal = newproject.create_for(settings, db, proposal_id, onto=onto)
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    if proposal.status != "created":
        raise _fail(proposal.error or f"the proposal is {proposal.status}")
    _print(proposal)
    console.print("The foundation card is ready; the others wait for the cards they depend on.")


@newproject_app.command("decline")
def decline(
    ctx: typer.Context,
    proposal_id: str,
    note: Annotated[str, typer.Option(help="Why, for the record.")] = "",
) -> None:
    """Decline a proposal; nothing is created."""
    with _database(ctx) as (settings, _db):
        try:
            newproject.decline(settings.home, proposal_id, note)
        except newproject.NewProjectError as exc:
            raise _fail(str(exc)) from exc
    console.print(f"declined {proposal_id}")
