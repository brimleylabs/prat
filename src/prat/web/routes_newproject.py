"""Web pages for new projects: the idea form, the proposal under review, and its decisions.

The architect runs in the background; the proposal page refreshes itself while it drafts.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from prat import newproject, store
from prat.web.app import render, web_context
from prat.web.routes_actions import _flash, _go, _submit, _text

log = logging.getLogger(__name__)
router = APIRouter()
# Background drafts, kept so they are not collected while they run.
_drafts: set[asyncio.Task[Any]] = set()


def _draft_in_background(request: Request, proposal_id: str) -> None:
    ctx = web_context(request)
    task = asyncio.create_task(
        newproject.draft_for(ctx.settings, ctx.db, ctx.engine.runtime, proposal_id)
    )
    _drafts.add(task)

    def done(t: asyncio.Task[Any]) -> None:
        _drafts.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("new-project draft failed", exc_info=t.exception())

    task.add_done_callback(done)


def _get(request: Request, proposal_id: str) -> newproject.Proposal:
    try:
        return newproject.get(web_context(request).settings.home, proposal_id)
    except newproject.NewProjectError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/newprojects/new")
async def new_form(request: Request) -> Response:
    ctx = web_context(request)
    with ctx.db.session() as session:
        clients = [{"slug": c.slug, "name": c.name} for c in store.list_clients(session)]
    return render(
        request,
        "newproject_new.html",
        {
            "form": {},
            "errors": {},
            "clients": clients,
            "house_stack": ctx.settings.new_project_stack,
        },
        nav="projects",
    )


@router.post("/newprojects")
async def start(request: Request) -> Response:
    ctx = web_context(request)
    form = await request.form()
    values = {k: _text(form, k) for k in ("title", "idea", "users", "constraints", "client")}
    try:
        proposal = newproject.start(
            ctx.settings.home,
            title=values["title"],
            idea=values["idea"],
            users=values["users"],
            constraints=values["constraints"],
            client=values["client"] or None,
        )
    except newproject.NewProjectError as exc:
        with ctx.db.session() as session:
            clients = [{"slug": c.slug, "name": c.name} for c in store.list_clients(session)]
        return render(
            request,
            "newproject_new.html",
            {
                "form": values,
                "errors": {"idea": str(exc)},
                "clients": clients,
                "house_stack": ctx.settings.new_project_stack,
            },
            status_code=422,
            nav="projects",
        )
    _draft_in_background(request, proposal.id)
    return _go(request, f"/newprojects/{proposal.id}")


@router.get("/newprojects/{proposal_id}")
async def show(request: Request, proposal_id: str) -> Response:
    proposal = _get(request, proposal_id)
    context = {
        "p": proposal,
        "plan": proposal.proposal,
        "feedback": [h for h in proposal.history if h["kind"] == "feedback"],
        "architecture": newproject.architecture_markdown(proposal) if proposal.proposal else "",
        "remote": web_context(request).settings.new_project_remote,
    }
    return render(request, "newproject.html", context, nav="projects")


@router.post("/newprojects/{proposal_id}/revise")
async def revise(request: Request, proposal_id: str) -> Response:
    ctx = web_context(request)
    form = await request.form()
    try:
        newproject.ask_for_changes(ctx.settings.home, proposal_id, _text(form, "feedback"))
    except newproject.NewProjectError as exc:
        _flash(request, str(exc), "bad")
        return _go(request, f"/newprojects/{proposal_id}")
    _draft_in_background(request, proposal_id)
    return _go(request, f"/newprojects/{proposal_id}")


@router.post("/newprojects/{proposal_id}/retry")
async def retry(request: Request, proposal_id: str) -> Response:
    ctx = web_context(request)
    try:
        newproject.retry(ctx.settings.home, proposal_id)
    except newproject.NewProjectError as exc:
        _flash(request, str(exc), "bad")
        return _go(request, f"/newprojects/{proposal_id}")
    _draft_in_background(request, proposal_id)
    return _go(request, f"/newprojects/{proposal_id}")


@router.post("/newprojects/{proposal_id}/approve")
async def approve(request: Request, proposal_id: str) -> Response:
    ctx = web_context(request)
    try:
        proposal = await asyncio.to_thread(newproject.create_for, ctx.settings, ctx.db, proposal_id)
    except newproject.NewProjectError as exc:
        _flash(request, str(exc), "bad")
        return _go(request, f"/newprojects/{proposal_id}")
    if proposal.status != "created":
        _flash(request, proposal.error or f"The proposal is {proposal.status}.", "bad")
        return _go(request, f"/newprojects/{proposal_id}")
    _submit(ctx, proposal.cards[0])
    _flash(
        request,
        f"{proposal.name} created with {len(proposal.cards)} cards. The foundation card is "
        "building the skeleton now; the others start as the cards they depend on land.",
        "ok",
    )
    return _go(request, f"/board?project={proposal.project}")


@router.post("/newprojects/{proposal_id}/decline")
async def decline(request: Request, proposal_id: str) -> Response:
    ctx = web_context(request)
    form = await request.form()
    try:
        newproject.decline(ctx.settings.home, proposal_id, _text(form, "note"))
    except newproject.NewProjectError as exc:
        _flash(request, str(exc), "bad")
        return _go(request, f"/newprojects/{proposal_id}")
    _flash(request, "Declined. Nothing was created.", "info")
    return _go(request, "/projects")
