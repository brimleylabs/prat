"""A project's own sandbox image with real docker: built from the project's Dockerfile, verified,
and used for the project's commands; an image without what PRAT needs is refused untagged.

Needs docker and the network (base images are pulled); skipped otherwise. On macOS run with a base
temporary folder inside your home folder, for example:

    pytest tests/integration/test_sandbox_images_docker.py --basetemp ~/.cache/prat-pytest
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from prat import sandbox
from prat.config import Settings
from prat.projects import SandboxSpec
from prat.sandbox import SandboxError, images
from prat.verification import run_command

pytestmark = pytest.mark.integration

LUA = """\
FROM alpine:3.20
RUN apk add --no-cache git socat lua5.4
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    if not sandbox.supported():
        pytest.skip("the sandbox runs on macOS and Linux only")
    try:
        ok = subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        pytest.skip("docker is not available")
    if sandbox.check("docker", "prat-sandbox:1") is not None:
        pytest.skip("PRAT's image is needed for the relays: prat sandbox build")
    if sys.platform == "darwin" and not tmp_path.is_relative_to(Path.home()):
        pytest.skip("on macOS run with --basetemp inside your home folder")
    return tmp_path


def project(root: Path, dockerfile: str) -> Path:
    work = root / "work"
    (work / ".prat" / "sandbox").mkdir(parents=True)
    (work / ".prat" / "sandbox" / "Dockerfile").write_text(dockerfile)
    (work / "hello.lua").write_text('print("hello from " .. _VERSION)\n')
    return work


def remove(tag: str) -> None:
    subprocess.run(["docker", "image", "rm", "-f", tag], capture_output=True, check=False)


def test_a_project_image_is_built_checked_and_runs_the_projects_commands(root: Path) -> None:
    work = project(root, LUA)
    settings = Settings(home=root / "home", sandbox="docker")
    spec = SandboxSpec(check=["lua5.4 -v"])
    tag = images.context_of(work / ".prat" / "sandbox" / "Dockerfile", spec.check).tag
    try:
        box = sandbox.for_settings(
            settings, name="lua-card-1", workdir=work, network=False, spec=spec
        )
        assert box is not None and box.image == tag
        log = root / "run.log"
        code, timed_out, _, error = run_command(
            ["lua5.4", "hello.lua"], work, timeout=60, log_path=log, sandbox=box
        )
        assert (code, timed_out, error or None) == (0, False, None), log.read_text()
        assert "hello from Lua 5.4" in log.read_text()
        home = subprocess.run(
            ["docker", "run", "--rm", "--entrypoint", "sh", tag, "-c", "echo $HOME; ls -ld ~"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        assert home.startswith("/home/prat") and "drwxrwxrwt" in home  # PRAT's layer
        box.cleanup()
        # Unchanged: found, not built again.
        dockerfile = work / ".prat" / "sandbox" / "Dockerfile"
        assert images.build(settings, dockerfile, checks=spec.check) == tag
    finally:
        remove(tag)


def test_an_image_without_what_prat_needs_is_refused_untagged(root: Path) -> None:
    work = project(root, "FROM alpine:3.20\nRUN apk add --no-cache git\n")
    settings = Settings(home=root / "home", sandbox="docker")
    dockerfile = work / ".prat" / "sandbox" / "Dockerfile"
    tag = images.context_of(dockerfile).tag
    try:
        with pytest.raises(SandboxError, match="lacks socat"):
            images.build(settings, dockerfile, source=".prat/sandbox/Dockerfile")
        assert not images.exists("docker", tag)
        assert not images.exists("docker", tag + "-candidate")
    finally:
        remove(tag)


def test_a_failing_build_reports_the_end_of_its_log(root: Path) -> None:
    work = project(root, "FROM alpine:3.20\nRUN echo about-to-fail && exit 7\n")
    settings = Settings(home=root / "home", sandbox="docker")
    with pytest.raises(SandboxError) as caught:
        images.build(settings, work / ".prat" / "sandbox" / "Dockerfile", source="x")
    assert "building x failed" in str(caught.value) and "about-to-fail" in str(caught.value)


LUA_TOML = """
name = "acme-api"
default_branch = "main"
autonomy = "medium"

[commands]
test = ["lua5.4", "hello.lua"]

[verify]
gates = ["test"]
timeout_seconds = 120

[sandbox]
check = ["lua5.4 -v"]
"""


async def test_a_cards_gates_run_in_the_projects_own_image(
    root: Path, settings: Settings, db: object, project_factory: object
) -> None:
    from conftest import add_card, make_engine
    from prat.domain import CardStatus
    from prat.runtime import FakeScript

    files = {".prat/sandbox/Dockerfile": LUA, "hello.lua": 'print("hello from " .. _VERSION)\n'}
    project = project_factory(project_toml=LUA_TOML, files=files)  # type: ignore[operator]
    card_id = add_card(db, project)  # type: ignore[arg-type]
    script = [
        {"op": "write", "path": "hello.lua", "content": 'print("changed by the card")\n'},
        {"op": "finish", "message": "changed the greeting"},
    ]
    engine, _ = make_engine(
        settings, db, FakeScript.parse(script), sandbox="docker", sandbox_image="prat-sandbox:1"
    )
    tag = images.context_of(
        Path(project.checkout_path) / ".prat" / "sandbox" / "Dockerfile", ["lua5.4 -v"]
    ).tag
    try:
        result = await engine.run_card(card_id)
        # The gate runs lua5.4, which PRAT's own image does not have: it passed in the project's.
        assert result.card_status is CardStatus.REVIEW, result
        assert images.exists("docker", tag)
    finally:
        remove(tag)
