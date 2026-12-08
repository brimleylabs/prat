"""The builder's look_at_pages tool: screenshots it can open, or a plain answer when it cannot."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

from prat.engine import agent_tools
from prat.engine.orchestrator import _copy_pictures
from prat.runtime.base import PratTool


def _tool(ctx: agent_tools.ToolContext) -> PratTool:
    return next(t for t in agent_tools.build(ctx) if t.name == "look_at_pages")


def _call(tool: PratTool, args: dict[str, Any]) -> str:
    async def go() -> str:
        return await tool.handler(args)

    return asyncio.run(go())


def _ctx(tmp_path: Path, look: object = None) -> agent_tools.ToolContext:
    records: list[tuple[str, dict[str, Any]]] = []
    return agent_tools.ToolContext(
        home=tmp_path, project="app", card_id=1, run_id=1, agent="builder",
        record=lambda kind, data: records.append((kind, data)), live=lambda k, v: None,
        look_at_pages=look,  # type: ignore[arg-type]
    )  # fmt: skip


def test_without_screens_the_tool_says_so(tmp_path: Path) -> None:
    answer = _call(_tool(_ctx(tmp_path)), {})
    assert "no [screens]" in answer


def test_the_tool_returns_what_the_look_found(tmp_path: Path) -> None:
    asked: list[str] = []

    async def look(pages: str) -> str:
        asked.append(pages)
        return "2 screenshots in .prat-screens/"

    assert _call(_tool(_ctx(tmp_path, look)), {}).startswith("2 screenshots")
    _call(_tool(_ctx(tmp_path, look)), {"pages": "/beds/1"})
    assert asked == ["", "/beds/1"]


def test_a_builder_adds_pages_to_its_cards_screen_checks(tmp_path: Path) -> None:
    from prat.engine.orchestrator import Engine
    from prat.projects import ProjectSpec

    engine = Engine.__new__(Engine)
    engine._extra_pages = {}
    engine.settings = type("S", (), {"home": tmp_path})()
    assert engine._add_screen_pages(7, "/beds/1, not-a-path, /beds/2") == ["/beds/1", "/beds/2"]
    spec = ProjectSpec.model_validate(
        {"name": "s", "screens": {"environment": "app", "pages": ["/", "/beds/1"]}}
    )
    assert engine._with_extra_pages(spec, 7).screens.pages == ["/", "/beds/1", "/beds/2"]
    assert engine._with_extra_pages(spec, 8).screens.pages == ["/", "/beds/1"]
    restarted = Engine.__new__(Engine)
    restarted._extra_pages = {}
    restarted.settings = engine.settings
    assert restarted._with_extra_pages(spec, 7).screens.pages == ["/", "/beds/1", "/beds/2"]


def test_pictures_land_in_the_worktree_and_stay_out_of_git(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    shots = tmp_path / "shots" / "nested"
    shots.mkdir(parents=True)
    (shots / "home-390.png").write_bytes(b"\x89PNG")
    names = _copy_pictures(tmp_path / "shots", work / ".prat-screens", work)
    assert names == ["home-390.png"] and (work / ".prat-screens" / "home-390.png").exists()
    status = subprocess.run(["git", "-C", str(work), "status", "--porcelain"],
                            capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert status == ""


def test_reporting_a_finished_milestone_saves_a_checkpoint(tmp_path: Path) -> None:
    saved: list[str] = []

    async def checkpoint(phase: str) -> str:
        saved.append(phase)
        return "PRAT saved your work so far (abc1234)."

    ctx = _ctx(tmp_path)
    ctx.checkpoint = checkpoint
    tool = next(t for t in agent_tools.build(ctx) if t.name == "report_progress")
    answer = _call(tool, {"phase": "Core experience", "done": 2, "total": 5})
    assert saved == ["Core experience"] and "saved your work" in answer
    _call(tool, {"phase": "starting", "done": 0, "total": 5})
    assert saved == ["Core experience"]  # nothing finished yet: no checkpoint


def test_the_details_checklist_reaches_the_reviewer() -> None:
    from prat.engine import screencheck

    assert screencheck.DETAILS in screencheck.TASTE and "62%" in screencheck.DETAILS


def test_the_cards_whole_text_is_in_the_worktree_and_out_of_git(tmp_path: Path) -> None:
    from prat.engine.orchestrator import CARD_FILE, _write_card_file

    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    goal = "Build Renew.\n\n## Appendix A: the seed catalog\n- Toll pass: about $25.00 monthly"
    _write_card_file(work, "Renew", goal, "- totals per cycle", "Use the brief's catalog")
    (work / ".prat-logs").mkdir()
    (work / ".prat-logs" / "npm-cache.tgz").write_bytes(b"x" * 100)  # downloads an agent left
    text = (work / CARD_FILE).read_text()
    assert "Toll pass: about $25.00 monthly" in text and "- totals per cycle" in text
    assert "Use the brief's catalog" in text
    status = subprocess.run(["git", "-C", str(work), "status", "--porcelain"],
                            capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert status == ""


def test_builders_are_pointed_at_the_card_and_told_to_copy_its_data() -> None:
    from prat import crew
    from prat.engine.prompts import CARD_FILE_RULE

    assert ".prat-card.md" in CARD_FILE_RULE and "copied exactly" in CARD_FILE_RULE
    assert ".prat-card.md" in crew.HELPER_PROMPTS["builder"][1]


def test_ask_supervisor_passes_the_question_on_and_returns_the_answer(tmp_path: Path) -> None:
    asked: list[tuple[str, str]] = []

    async def ask(question: str, why: str) -> str:
        asked.append((question, why))
        return "Answer from your supervisor:\n\n42 rows"

    ctx = _ctx(tmp_path)
    tool = next(t for t in agent_tools.build(ctx) if t.name == "ask_supervisor")
    assert "Nobody supervises" in _call(tool, {"question": "How many?", "why": "to page"})
    ctx.ask = ask
    assert "Give the question" in _call(tool, {"question": "How many?"})
    assert _call(tool, {"question": "How many?", "why": "to page"}).endswith("42 rows")
    assert asked == [("How many?", "to page")]
