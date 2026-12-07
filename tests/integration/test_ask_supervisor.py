"""An agent asks its supervisor during a run and gets the answer back in the same run."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from conftest import add_card, make_engine
from prat import store
from prat.cli import app
from prat.config import Settings
from prat.db import Database, Project

pytestmark = pytest.mark.integration


def ctx_for(engine: Any, card_id: int, journal: list[Any]) -> Any:
    return SimpleNamespace(
        card_id=card_id,
        run_id=None,
        journal=SimpleNamespace(append=lambda k, d: journal.append((k, d))),
    )


async def test_a_question_waits_for_its_answer_and_returns_it(
    settings: Settings, db: Database, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.question_wait_seconds = 30
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, [])
    journal: list[Any] = []

    async def supervisor() -> None:
        for _ in range(100):
            with db.session() as session:
                waiting = store.open_questions(session)
                if waiting:
                    store.answer_question(
                        session,
                        waiting[0].id,
                        "orders.status is one of new, paid, refunded",
                        by="supervisor",
                    )
                    session.commit()
                    return
            await asyncio.sleep(0.05)

    import prat.engine.orchestrator as orch

    monkeypatch.setattr(orch, "QUESTION_POLL_SECONDS", 0.05)
    answer, _ = await asyncio.gather(
        engine._ask_and_wait(
            ctx_for(engine, card_id, journal),
            "What values does orders.status take?",
            "to validate the filter",
        ),
        supervisor(),
    )
    assert answer.startswith("Answer from your supervisor") and "refunded" in answer
    assert [k for k, _ in journal] == ["question.asked", "question.answered"]
    with db.session() as session:
        assert store.open_questions(session) == []


async def test_no_answer_in_time_lets_the_agent_carry_on(
    settings: Settings, db: Database, project: Project
) -> None:
    import prat.engine.orchestrator as orch

    orch.QUESTION_POLL_SECONDS = 0.01
    settings.question_wait_seconds = 0.05
    card_id = add_card(db, project)
    engine, _ = make_engine(settings, db, [])
    answer = await engine._ask_and_wait(
        ctx_for(engine, card_id, []), "How big is the table?", "to page it"
    )
    assert answer.startswith("No answer yet") and "next run" in answer


def test_the_cli_lists_open_questions_and_answers_them(
    settings: Settings, db: Database, project: Project
) -> None:
    card_id = add_card(db, project)
    with db.session() as session:
        q = store.ask_question(
            session,
            store.get_card(session, card_id),
            "Which ESP sends ADD?",
            why="routing",
            agent="builder",
            run_id=None,
        )
        qid = q.id
        session.commit()
    runner = CliRunner()
    listed = runner.invoke(app, ["--home", str(settings.home), "card", "questions", "--json"])
    assert listed.exit_code == 0, listed.output
    row = json.loads(listed.output.strip().splitlines()[0])
    assert row["id"] == qid and row["why"] == "routing" and row["project"] == project.slug
    done = runner.invoke(
        app, ["--home", str(settings.home), "card", "answer", str(qid), "Mailchimp"]
    )
    assert done.exit_code == 0, done.output
    again = runner.invoke(app, ["--home", str(settings.home), "card", "answer", str(qid), "twice"])
    assert again.exit_code != 0 and "already answered" in again.output
    with db.session() as session:
        assert store.answer_to(session, qid).body == "Mailchimp"
        assert "Mailchimp" in (
            store.rework_feedback(session, store.get_card(session, card_id)) or ""
        )
