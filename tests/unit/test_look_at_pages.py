"""The builder's look_at_pages tool: screenshots it can open, or a plain answer when it cannot."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from prat.engine import agent_tools
from prat.engine.orchestrator import _copy_pictures


def _tool(ctx: agent_tools.ToolContext) -> agent_tools.PratTool:
    return next(t for t in agent_tools.build(ctx) if t.name == "look_at_pages")


def _ctx(tmp_path: Path, look: object = None) -> agent_tools.ToolContext:
    records: list[tuple[str, dict]] = []
    return agent_tools.ToolContext(
        home=tmp_path, project="app", card_id=1, run_id=1, agent="builder",
        record=lambda kind, data: records.append((kind, data)), live=lambda k, v: None,
        look_at_pages=look,  # type: ignore[arg-type]
    )  # fmt: skip


def test_without_screens_the_tool_says_so(tmp_path: Path) -> None:
    answer = asyncio.run(_tool(_ctx(tmp_path)).handler({}))
    assert "no [screens]" in answer


def test_the_tool_returns_what_the_look_found(tmp_path: Path) -> None:
    async def look() -> str:
        return "2 screenshots in .prat-screens/"

    assert asyncio.run(_tool(_ctx(tmp_path, look)).handler({})).startswith("2 screenshots")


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
