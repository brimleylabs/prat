"""New projects in the web app: the idea form, the proposal page, changes, approval."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from prat import newproject, store
from prat.config import Settings
from prat.db import Database, Project
from web_support import make_web

sys.path.insert(0, str(Path(__file__).parents[1] / "unit"))
from test_newproject import proposal_json

pytestmark = pytest.mark.integration


def wait_status(settings: Settings, pid: str, status: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if newproject.get(settings.home, pid).status == status:
            return
        time.sleep(0.05)
    raise AssertionError(f"proposal is {newproject.get(settings.home, pid).status}")


def test_idea_to_created_project(
    settings: Settings, db: Database, project: Project, tmp_path: Path
) -> None:
    with make_web(
        settings, db, project, projects_dir=tmp_path / "projects", new_project_stack="Python"
    ) as web:
        assert "Start a new project" in web.client.get("/projects").text
        form = web.client.get("/newprojects/new").text
        assert "House stack" in form and "Python" in form

        short = web.post("/newprojects", {"title": "T", "idea": "short"})
        assert short.status_code == 422 and "sentence or two" in short.text

        web.scripts[0] = [{"op": "finish", "message": json.dumps(proposal_json())}]
        made = web.post(
            "/newprojects", {"title": "Tracker", "idea": "Track signups by source for the team."}
        )
        assert made.status_code == 303
        pid = made.headers["location"].rsplit("/", 1)[1]
        wait_status(web.settings, pid, "proposed")
        page = web.client.get(f"/newprojects/{pid}").text
        assert "Signup Tracker" in page and "Approve and create" in page
        assert "Which sources?" in page and "foundation: setup agent" in page
        assert "waiting for you" in web.client.get("/projects").text

        web.scripts[0] = [
            {
                "op": "finish",
                "message": json.dumps(proposal_json(name="Signup Ledger", slug="signup-ledger")),
            }
        ]
        web.post(f"/newprojects/{pid}/revise", {"feedback": "Call it Signup Ledger"})
        wait_status(web.settings, pid, "proposed")
        assert "revision 2" in web.client.get(f"/newprojects/{pid}").text

        done = web.post(f"/newprojects/{pid}/approve")
        assert (
            done.status_code == 303 and done.headers["location"] == "/board?project=signup-ledger"
        )
        proposal = newproject.get(web.settings.home, pid)
        assert proposal.status == "created"
        with db.session() as session:
            assert store.get_project(session, "signup-ledger").name == "Signup Ledger"
        assert "Open its board" in web.client.get(f"/newprojects/{pid}").text


def test_decline_and_csrf(settings: Settings, db: Database, project: Project) -> None:
    with make_web(settings, db, project) as web:
        p = newproject.start(
            web.settings.home, title="Tracker", idea="Track signups by source for the team."
        )
        assert web.post(f"/newprojects/{p.id}/decline", csrf=False).status_code == 403
        assert web.post(f"/newprojects/{p.id}/decline").status_code == 303
        assert newproject.get(web.settings.home, p.id).status == "declined"
        assert web.client.get("/newprojects/zzzzzzzz").status_code == 404
