"""A project's own sandbox image: the Dockerfile rules, the content tag, resolution, the build
steps (with docker replaced by a recorder) and the project file's [sandbox] settings."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from prat import sandbox
from prat.config import Settings
from prat.projects import ProjectFileError, SandboxSpec, parse_spec
from prat.sandbox import SandboxError, ecosystems, images

ALLOWED = list(images.DEFAULT_BASE_IMAGES)


# The rules ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reference",
    [
        "python:3.12-slim",
        "docker.io/library/golang:1.23-bookworm",
        "eclipse-temurin:21-jdk@sha256:" + "a" * 64,
        "mcr.microsoft.com/dotnet/sdk:8.0",
        "RUST:1.82",
    ],
)
def test_official_bases_are_allowed(reference: str) -> None:
    assert images.check_dockerfile(f"FROM {reference}\nRUN true\n", ALLOWED) == []


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("FROM someone/python:3.12\n", "not an allowed base image"),
        ("FROM evil.example.com/debian:12\n", "not an allowed base image"),
        ("ARG BASE=python\nFROM ${BASE}\n", "uses a variable"),
        ("FROM debian:12\nRUN --network=host curl x\n", "host's network"),
        ("FROM debian:12\nRUN --mount=type=secret,id=k cat /run/secrets/k\n", "secret"),
        ("FROM debian:12\nRUN --mount=type=ssh git clone x\n", "SSH agent"),
        ("FROM debian:12\nRUN --security=insecure true\n", "insecure"),
        ("FROM debian:12\nONBUILD RUN true\n", "ONBUILD"),
        ("FROM debian:12\nCOPY --from=attacker/tools:1 /x /x\n", "copies from attacker/tools:1"),
        ("RUN true\n", "no FROM line"),
    ],
)
def test_rules_refuse_with_a_plain_reason(text: str, words: str) -> None:
    problems = images.check_dockerfile(text, ALLOWED)
    assert any(words in p for p in problems), problems


def test_stages_continuations_and_comments() -> None:
    text = """\
# syntax=docker/dockerfile:1
FROM golang:1.23-bookworm AS build
RUN apt-get update \\
 # a comment in the middle of a continued line
 && apt-get install -y git
FROM debian:bookworm-slim
COPY --from=build /usr/local/go /usr/local/go
COPY --from=0 /etc/hosts /tmp/hosts
"""
    assert images.check_dockerfile(text, ALLOWED) == []
    assert images.check_dockerfile("FROM build\n", ALLOWED)  # a stage name only counts after AS


def test_the_installation_chooses_the_bases() -> None:
    assert images.check_dockerfile("FROM debian:12\n", ["python"])
    assert images.check_dockerfile("FROM ghcr.io/acme/base:1\n", ["ghcr.io/acme/*"]) == []


# The content tag ---------------------------------------------------------------------------


def write(folder: Path, text: str = "FROM debian:12\n", **files: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Dockerfile").write_text(text)
    for name, body in files.items():
        (folder / name).write_text(body)
    return folder / "Dockerfile"


def test_the_tag_follows_the_folder_and_the_checks(tmp_path: Path) -> None:
    dockerfile = write(tmp_path / "a", extra="1")
    first = images.context_of(dockerfile).tag
    assert first == images.context_of(dockerfile).tag
    assert first.startswith(images.REPOSITORY + ":")
    assert images.context_of(dockerfile, ["java -version"]).tag != first
    (tmp_path / "a" / "extra").write_text("2")
    assert images.context_of(dockerfile).tag != first


@pytest.mark.skipif(not sandbox.supported(), reason="symbolic links need privileges on Windows")
def test_links_and_huge_folders_are_refused(tmp_path: Path, monkeypatch: Any) -> None:
    dockerfile = write(tmp_path / "a")
    (tmp_path / "a" / "link").symlink_to(tmp_path)
    with pytest.raises(SandboxError, match="symbolic link"):
        images.context_of(dockerfile)
    (tmp_path / "a" / "link").unlink()
    monkeypatch.setattr(images, "MAX_CONTEXT_FILES", 1)
    (tmp_path / "a" / "more").write_text("x")
    with pytest.raises(SandboxError, match="keep only what the image needs"):
        images.context_of(dockerfile)


# Resolution ---------------------------------------------------------------------------------


def settings_at(tmp_path: Path, **over: Any) -> Settings:
    return Settings(home=tmp_path / "home", sandbox="docker", **over)


def test_without_a_dockerfile_the_installation_image_is_used(tmp_path: Path) -> None:
    got = images.resolve(settings_at(tmp_path), SandboxSpec(ecosystems=["rust"]), tmp_path)
    assert got.image is None and "crates.io" in got.egress
    got = images.resolve(settings_at(tmp_path), SandboxSpec(image="php:8.3-cli"), tmp_path)
    assert got.image == "php:8.3-cli"
    closed = settings_at(tmp_path, sandbox_project_egress="none")
    assert images.resolve(closed, SandboxSpec(ecosystems=["rust"]), tmp_path).egress == ()


@pytest.mark.skipif(not sandbox.supported(), reason="symbolic links need privileges on Windows")
def test_a_named_dockerfile_must_exist_and_stay_inside(tmp_path: Path) -> None:
    with pytest.raises(SandboxError, match="not there"):
        images.resolve(settings_at(tmp_path), SandboxSpec(dockerfile="ops/Dockerfile"), tmp_path)
    (tmp_path / "ops").symlink_to(tmp_path.parent)
    (tmp_path.parent / "Dockerfile").write_text("FROM debian:12\n")
    with pytest.raises(SandboxError, match="outside the repository"):
        images.dockerfile_of(SandboxSpec(dockerfile="ops/Dockerfile"), tmp_path)


def test_the_default_dockerfile_is_built(tmp_path: Path, monkeypatch: Any) -> None:
    write(tmp_path / ".prat" / "sandbox")
    seen: dict[str, Any] = {}

    def fake_build(settings: Settings, dockerfile: Path, **kw: Any) -> str:
        seen.update(kw, dockerfile=dockerfile)
        return "prat-project-sandbox:abc"

    monkeypatch.setattr(images, "build", fake_build)
    got = images.resolve(settings_at(tmp_path), SandboxSpec(check=["java -version"]), tmp_path)
    assert got.image == "prat-project-sandbox:abc" and got.source == ".prat/sandbox/Dockerfile"
    assert seen["checks"] == ["java -version"]
    with pytest.raises(SandboxError, match="does not build project images"):
        images.resolve(settings_at(tmp_path, sandbox_project_images=False), SandboxSpec(), tmp_path)


def test_for_settings_uses_the_project_image_and_adds_its_registries(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        images, "resolve", lambda s, spec, w: images.Resolved("img:1", ("crates.io",), "x")
    )
    monkeypatch.setattr(sandbox, "check", lambda docker, image: None)
    box = sandbox.for_settings(
        settings_at(tmp_path, sandbox_egress=["pypi.org", "crates.io"]),
        name="p-card-1",
        workdir=tmp_path,
        network=False,
        spec=SandboxSpec(ecosystems=["rust"]),
    )
    assert box is not None and box.image == "img:1"
    assert box.egress == ("pypi.org", "crates.io")


# The project file -----------------------------------------------------------------------------


def test_project_file_sandbox_settings() -> None:
    spec = parse_spec(
        'name = "x"\n[sandbox]\necosystems = ["java-maven"]\ncheck = ["java -version"]\n'
    )
    assert spec.sandbox.ecosystems == ["java-maven"] and spec.sandbox.check == ["java -version"]
    for bad in (
        '[sandbox]\necosystems = ["cobol"]\n',
        '[sandbox]\nimage = "php:8.3"\ndockerfile = "Dockerfile"\n',
        '[sandbox]\ndockerfile = "../Dockerfile"\n',
        '[sandbox]\ndockerfile = "/etc/Dockerfile"\n',
    ):
        with pytest.raises(ProjectFileError):
            parse_spec('name = "x"\n' + bad)


def test_every_ecosystem_has_hosts_the_proxy_accepts() -> None:
    from prat.sandbox.egress import HOST_RE

    for name, hosts in ecosystems.ECOSYSTEMS.items():
        assert hosts, name
        assert all(HOST_RE.match(h) for h in hosts), name
    assert ecosystems.hosts(["php", "swift"]).count("github.com") == 1


# Building, with docker recorded ---------------------------------------------------------------

posix_only = pytest.mark.skipif(
    not sandbox.supported(), reason="the sandbox runs on macOS and Linux"
)


@pytest.fixture(autouse=True)
def _buildkit(monkeypatch: Any) -> None:
    monkeypatch.setattr(images, "buildkit", lambda docker: True)


class Docker:
    """Answers docker commands from a script and records them."""

    def __init__(self, *, has: set[str] | None = None, missing: str = "", fail: str = "") -> None:
        self.images = set(has or ())
        self.missing, self.fail = missing, fail
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        args = argv[1:]
        self.calls.append(args)
        out, code = "", 0
        if args[:2] == ["image", "inspect"]:
            code = 0 if args[-1] in self.images else 1
        elif args[0] == "build":
            if self.fail and self.fail in " ".join(args):
                code = 1
            else:
                self.images.add(args[args.index("-t") + 1])
        elif args[0] == "run":
            script = args[-1]
            if "command -v" in script:
                out = f"missing:{self.missing}\n" if self.missing else ""
            elif self.fail and self.fail in script:
                code = 3
        elif args[0] == "tag":
            self.images.add(args[2])
        elif args[:2] == ["image", "rm"]:
            self.images.discard(args[2])
        return subprocess.CompletedProcess(argv, code, out, "")


@posix_only
def test_a_build_checks_layers_verifies_then_tags(tmp_path: Path, monkeypatch: Any) -> None:
    docker = Docker()
    monkeypatch.setattr(subprocess, "run", docker)
    dockerfile = write(tmp_path / "ctx")
    settings = settings_at(tmp_path)
    tag = images.build(settings, dockerfile, checks=["java -version"], source="x")
    assert tag == images.context_of(dockerfile, ["java -version"]).tag and tag in docker.images
    kinds = [c[0] if c[0] != "image" else " ".join(c[:2]) for c in docker.calls]
    assert kinds.count("build") == 2 and "tag" in kinds
    layer = next(c for c in docker.calls if c[0] == "build" and "--network" in c)
    assert layer[layer.index("--network") + 1] == "none"
    assert not any(t.endswith(("-base", "-candidate")) for t in docker.images)
    docker.calls.clear()
    assert images.build(settings, dockerfile, checks=["java -version"]) == tag
    assert [c[0] for c in docker.calls] == ["image"]  # found, nothing built


@posix_only
def test_a_missing_tool_or_check_leaves_no_tag(tmp_path: Path, monkeypatch: Any) -> None:
    settings = settings_at(tmp_path)
    for docker, words in (
        (Docker(missing="socat"), "lacks socat"),
        (Docker(fail="java -version"), "check `java -version` failed"),
    ):
        monkeypatch.setattr(subprocess, "run", docker)
        dockerfile = write(tmp_path / words.split()[0], f"FROM debian:12\n# {words}\n")
        with pytest.raises(SandboxError, match=words.replace("`", ".")):
            images.build(settings, dockerfile, checks=["java -version"], source="x")
        assert not any(t.startswith(images.REPOSITORY) for t in docker.images)


@posix_only
def test_a_failed_build_is_remembered_briefly(tmp_path: Path, monkeypatch: Any) -> None:
    docker = Docker(fail="-f")
    monkeypatch.setattr(subprocess, "run", docker)
    dockerfile = write(tmp_path / "ctx")
    settings = settings_at(tmp_path)
    with pytest.raises(SandboxError, match="end of the build log"):
        images.build(settings, dockerfile)
    builds = len([c for c in docker.calls if c[0] == "build"])
    with pytest.raises(SandboxError):
        images.build(settings, dockerfile)
    assert len([c for c in docker.calls if c[0] == "build"]) == builds  # not tried again yet
    docker.fail = ""
    assert images.build(settings, dockerfile, force=True).startswith(images.REPOSITORY)


@posix_only
def test_refused_files_never_reach_docker(tmp_path: Path, monkeypatch: Any) -> None:
    docker = Docker()
    monkeypatch.setattr(subprocess, "run", docker)
    dockerfile = write(tmp_path / "ctx", "FROM someone/thing:1\n")
    with pytest.raises(SandboxError, match="cannot be built"):
        images.build(settings_at(tmp_path), dockerfile)
    assert docker.calls == []


def test_racing_builders_of_one_card_get_their_own_sandbox_names(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A sandbox's cleanup removes every container with its name: two worktrees of one card
    sharing a name meant one builder finishing killed the other's gates (exit 137)."""
    from types import SimpleNamespace

    from prat.engine import orchestrator

    names: list[str] = []
    monkeypatch.setattr(
        orchestrator, "sandbox_for", lambda settings, **kw: names.append(kw["name"])
    )
    owner = SimpleNamespace(settings=settings_at(tmp_path))
    spec = parse_spec('name = "x"\n')
    for folder in ("card-22", "card-22-rival-b", "elsewhere"):
        ctx = SimpleNamespace(
            project_slug="planes", card_id=22, worktree_path=tmp_path / folder,
            is_setup=False, project_spec=spec,
        )  # fmt: skip
        orchestrator.Engine._sandbox(owner, ctx, {}, spec)  # type: ignore[arg-type]
    assert names == ["planes-card-22", "planes-card-22-rival-b", "planes-card-22-elsewhere"]
