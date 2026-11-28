"""Editing ``[[hub.link]]`` blocks in config.toml, leaving the rest of the file as it is."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from prat.config import HubLink

HEADER = "[[hub.link]]"


def _blocks(lines: list[str]) -> list[tuple[int, int, str]]:
    """(start, end, project) of each [[hub.link]] block; end is exclusive."""
    found = []
    for i, line in enumerate(lines):
        if line.strip() != HEADER:
            continue
        end = next(
            (j for j in range(i + 1, len(lines)) if lines[j].lstrip().startswith("[")), len(lines)
        )
        try:
            project = str(tomllib.loads("".join(lines[i + 1 : end])).get("project") or "")
        except tomllib.TOMLDecodeError:
            project = ""
        found.append((i, end, project))
    return found


def remove_link(config_file: Path, project: str) -> bool:
    """Drop the link for ``project``; False when there was none."""
    try:
        lines = config_file.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return False
    hits = [b for b in _blocks(lines) if b[2] == project]
    for start, end, _ in reversed(hits):
        del lines[start:end]
    if hits:
        config_file.write_text("".join(lines), encoding="utf-8")
    return bool(hits)


def add_link(config_file: Path, link: HubLink) -> None:
    """Add (or replace) the link for ``link.project``."""
    remove_link(config_file, link.project)
    try:
        text = config_file.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if text and not text.endswith("\n"):
        text += "\n"
    block = [HEADER]
    for key, value in link.model_dump().items():
        block.append(
            f"{key} = {json.dumps(value) if isinstance(value, str) else str(value).lower()}"
        )
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(
        text + ("\n" if text else "") + "\n".join(block) + "\n", encoding="utf-8"
    )
