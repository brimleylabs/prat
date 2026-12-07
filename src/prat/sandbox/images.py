"""A project's own sandbox image, built by PRAT from the project's Dockerfile.

PRAT's default image carries Python, Node and common build tools. A project that needs something
else (Java, C, Rust, Go, PHP, .NET, anything that runs on Linux) keeps a Dockerfile in its
repository, by default ``.prat/sandbox/Dockerfile``; the setup agent writes it once it knows the
stack. PRAT, never the agent, builds it:

1. **Check.** Every ``FROM`` names an allowed base image (``sandbox_base_images``: official
   language and distribution images by default) or an earlier stage; no build step asks for host
   networking, secrets, SSH agents or insecure mode; no ``ONBUILD``; the file and its folder stay
   small. A file that breaks a rule is refused with every reason, before anything runs.
2. **Name by content.** The tag is a hash of the Dockerfile's folder (the build context), the
   project's smoke checks and PRAT's own layer, so an unchanged file is never built twice and a
   changed one always is. Builds of the same tag wait on one lock.
3. **Build** with the folder as context and the network on (installs need it), under a time
   limit, logging to ``$PRAT_HOME/sandbox/builds/<hash>.log``. The build gets no secrets and no
   files outside that folder.
4. **Add PRAT's layer** (no network): a writable ``/home/prat``, ``HOME``, and git trusting the
   mounted worktree, so every image behaves like PRAT's own.
5. **Verify** before the tag exists: the image runs ``sh``, has ``git`` and ``socat`` (PRAT's
   relays need them), and passes the project's ``[sandbox] check`` commands, each in a container
   with no network and no capabilities. Only then is the final tag written, so a broken image is
   never picked up; a failed build is remembered briefly so a loop of gates does not rebuild it.

Cards run their commands in the resulting image exactly as in PRAT's own (prat.sandbox). A failure
reaches the card as a failed gate with the reason and the end of the build log, so the setup agent
can fix its Dockerfile and try again.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from prat.sandbox import DOCKER_TIMEOUT_SECONDS, SandboxError
from prat.sandbox.ecosystems import DEFAULT_BASE_IMAGES as DEFAULT_BASE_IMAGES

if TYPE_CHECKING:
    from prat.config import Settings
    from prat.projects import SandboxSpec

DEFAULT_DOCKERFILE = ".prat/sandbox/Dockerfile"
REPOSITORY = "prat-project-sandbox"
LABEL_HASH = "prat.sandbox.hash"
LABEL_SOURCE = "prat.sandbox.source"
# Bumped whenever PRAT's layer or the checks change, so every image is rebuilt with them.
LAYER_VERSION = "1"
MAX_DOCKERFILE_BYTES = 64_000
MAX_CONTEXT_BYTES = 200_000_000
MAX_CONTEXT_FILES = 5000
FAILED_MEMORY_SECONDS = 120
CHECK_TIMEOUT_SECONDS = 180
LOG_TAIL_LINES = 40


PRAT_LAYER = """\
FROM {base}
USER root
RUN mkdir -p /home/prat && chmod 1777 /home/prat \\
 && if command -v git >/dev/null 2>&1; then git config --system --add safe.directory '*'; fi
ENV HOME=/home/prat
WORKDIR /home/prat
"""

REQUIRED_TOOLS = ("sh", "git", "socat")


# Checking a Dockerfile -----------------------------------------------------------------------


def _instructions(text: str) -> Iterator[tuple[int, str, str]]:
    """(line number, instruction in upper case, the rest) for each instruction, with line
    continuations joined and comments dropped."""
    buffer, start = "", 0
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not buffer and (not line.strip() or line.lstrip().startswith("#")):
            continue
        if buffer and line.lstrip().startswith("#"):
            continue  # a comment inside a continued instruction
        if not buffer:
            start = number
        if line.endswith("\\"):
            buffer += line[:-1] + " "
            continue
        buffer += line
        word, _, rest = buffer.strip().partition(" ")
        yield start, word.upper(), rest.strip()
        buffer = ""
    if buffer.strip():
        word, _, rest = buffer.strip().partition(" ")
        yield start, word.upper(), rest.strip()


def image_name(reference: str) -> str:
    """``reference`` without its tag or digest, with Docker Hub's defaults removed:
    ``docker.io/library/python:3.12-slim`` -> ``python``."""
    name = reference.split("@", 1)[0].lower()
    slash = name.rfind("/")
    colon = name.rfind(":")
    if colon > slash:
        name = name[:colon]
    for prefix in ("docker.io/", "index.docker.io/", "registry-1.docker.io/"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
    if name.startswith("library/"):
        name = name[len("library/") :]
    return name


def base_allowed(reference: str, allowed: Sequence[str]) -> bool:
    name = image_name(reference)
    for entry in allowed:
        entry = entry.strip().lower()
        if entry.endswith("/*"):
            if name.startswith(entry[:-1]):
                return True
        elif name == image_name(entry):
            return True
    return False


_RUN_FORBIDDEN = (
    (re.compile(r"--network[= ]+host\b", re.I), "a RUN step asks for the host's network"),
    (re.compile(r"--mount=\S*type=(secret|ssh)\b", re.I),
     "a RUN step asks for a secret or an SSH agent"),
    (re.compile(r"--security[= ]+insecure\b", re.I), "a RUN step asks for insecure mode"),
    (re.compile(r"--device\b", re.I), "a RUN step asks for a device"),
)  # fmt: skip


def check_dockerfile(text: str, allowed: Sequence[str]) -> list[str]:
    """Every rule ``text`` breaks, in plain words; empty when it may be built."""
    problems: list[str] = []
    if len(text.encode("utf-8")) > MAX_DOCKERFILE_BYTES:
        problems.append(f"the Dockerfile is over {MAX_DOCKERFILE_BYTES // 1000} kB")
    stages: set[str] = set()
    froms = 0
    for line, word, rest in _instructions(text):
        where = f"line {line}"
        if word == "FROM":
            froms += 1
            parts = [p for p in rest.split() if not p.startswith("--")]
            if not parts:
                problems.append(f"{where}: FROM names no image")
                continue
            reference = parts[0]
            if "$" in reference:
                problems.append(f"{where}: FROM uses a variable ({reference}); name the image")
            elif reference.lower() not in stages and not base_allowed(reference, allowed):
                problems.append(
                    f"{where}: {reference} is not an allowed base image; allowed: "
                    + ", ".join(allowed)
                )
            if len(parts) >= 3 and parts[1].upper() == "AS":
                stages.add(parts[2].lower())
        elif word == "RUN":
            for pattern, reason in _RUN_FORBIDDEN:
                if pattern.search(rest):
                    problems.append(f"{where}: {reason}")
        elif word == "ONBUILD":
            problems.append(f"{where}: ONBUILD is not used in sandbox images")
        elif word in ("ADD", "COPY"):
            source = re.search(r"--from=(\S+)", rest)
            if source is not None:
                ref = source.group(1)
                known = ref.isdigit() or ref.lower() in stages or base_allowed(ref, allowed)
                if not known:
                    problems.append(f"{where}: copies from {ref}, which is not an allowed image")
    if froms == 0:
        problems.append("the Dockerfile has no FROM line")
    return problems


# The build context and the tag -----------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    dockerfile: Path
    folder: Path
    files: tuple[Path, ...]
    digest: str

    @property
    def tag(self) -> str:
        return f"{REPOSITORY}:{self.digest[:16]}"


def context_of(dockerfile: Path, checks: Sequence[str] = ()) -> Context:
    """The build context (the Dockerfile's folder) and its content hash."""
    folder = dockerfile.parent
    files: list[Path] = []
    total = 0
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise SandboxError(
                f"the sandbox folder {folder.name}/ holds a symbolic link ({path.name})"
            )
        if not path.is_file():
            continue
        files.append(path)
        total += path.stat().st_size
        if len(files) > MAX_CONTEXT_FILES or total > MAX_CONTEXT_BYTES:
            raise SandboxError(
                f"the sandbox folder holds more than {MAX_CONTEXT_FILES} files or "
                f"{MAX_CONTEXT_BYTES // 1_000_000} MB; keep only what the image needs there"
            )
    digest = hashlib.sha256()
    digest.update(f"prat-layer {LAYER_VERSION}\n{PRAT_LAYER}\n".encode())
    digest.update(("checks\n" + "\n".join(checks) + "\n").encode())
    for path in files:
        digest.update(f"{path.relative_to(folder).as_posix()}\n".encode())
        digest.update(path.read_bytes())
        digest.update(b"\n")
    return Context(dockerfile, folder, tuple(files), digest.hexdigest())


# Docker -----------------------------------------------------------------------------------


_BUILDKIT: dict[str, bool] = {}


def buildkit(docker: str) -> bool:
    """Whether this docker can build with BuildKit (the buildx plugin). Without it PRAT uses the
    classic builder, which builds the same Dockerfiles (asked once per process)."""
    if docker not in _BUILDKIT:
        try:
            done = subprocess.run([docker, "buildx", "version"], capture_output=True, text=True,
                                  timeout=DOCKER_TIMEOUT_SECONDS, check=False)  # fmt: skip
            _BUILDKIT[docker] = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _BUILDKIT[docker] = False
    return _BUILDKIT[docker]


def _build_args(docker: str) -> list[str]:
    return ["build", "--progress", "plain"] if buildkit(docker) else ["build"]


def _run(docker: str, args: Sequence[str], *, timeout: float, stdin: str | None = None,
         log: Path | None = None) -> subprocess.CompletedProcess[str]:  # fmt: skip
    env = {**os.environ, "DOCKER_BUILDKIT": "1" if buildkit(docker) else "0"}
    try:
        done = subprocess.run(
            [docker, *args], input=stdin, capture_output=True, text=True, timeout=timeout,
            check=False, env=env,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        if log is not None:
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"\n$ docker {' '.join(args[:2])}\ntimed out after {timeout:.0f} s\n")
        raise SandboxError(f"docker {args[0]} timed out after {timeout:.0f} seconds") from exc
    except OSError as exc:
        raise SandboxError(f"docker is not available: {exc}") from exc
    if log is not None:
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"\n$ docker {' '.join(args)}\n{done.stdout}{done.stderr}")
    return done


def exists(docker: str, tag: str) -> bool:
    done = _run(
        docker, ["image", "inspect", "--format", "{{.Id}}", tag], timeout=DOCKER_TIMEOUT_SECONDS
    )
    return done.returncode == 0


def _tail(log: Path) -> str:
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-LOG_TAIL_LINES:])


if sys.platform == "win32":  # the sandbox never runs here (prat.sandbox.supported)

    def _lock(path: Path) -> contextlib.AbstractContextManager[None]:
        raise SandboxError("container images are built on macOS and Linux only")

else:
    import fcntl

    @contextlib.contextmanager
    def _lock(path: Path) -> Iterator[None]:
        """One build of a tag at a time, across processes (a POSIX file lock)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _probe(
    docker: str, image: str, script: str, timeout: float
) -> subprocess.CompletedProcess[str]:
    return _run(
        docker,
        ["run", "--rm", "--network", "none", "--cap-drop", "ALL", "--security-opt",
         "no-new-privileges", "--pids-limit", "512", "--entrypoint", "sh", image, "-c", script],
        timeout=timeout,
    )  # fmt: skip


def build(settings: Settings, dockerfile: Path, *, checks: Sequence[str] = (),
          source: str = "", force: bool = False) -> str:  # fmt: skip
    """The tag of the verified image for ``dockerfile``, building it when needed."""
    from prat.sandbox import supported

    if not supported():
        raise SandboxError("the sandbox runs on macOS and Linux only")
    docker = settings.docker_path
    try:
        text = dockerfile.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SandboxError(f"cannot read {source or dockerfile}: {exc}") from exc
    problems = check_dockerfile(text, settings.sandbox_base_images)
    if problems:
        raise SandboxError(f"{source or dockerfile.name} cannot be built: " + "; ".join(problems))
    ctx = context_of(dockerfile, checks)
    if not force and exists(docker, ctx.tag):
        return ctx.tag
    builds = settings.home / "sandbox" / "builds"
    builds.mkdir(parents=True, exist_ok=True)
    log, failed = builds / f"{ctx.digest[:16]}.log", builds / f"{ctx.digest[:16]}.failed"
    with _lock(builds / f"{ctx.digest[:16]}.lock"):
        if not force and exists(docker, ctx.tag):
            return ctx.tag
        if (
            not force
            and failed.exists()
            and time.time() - failed.stat().st_mtime < FAILED_MEMORY_SECONDS
        ):
            raise SandboxError(failed.read_text(encoding="utf-8"))
        log.write_text(
            f"PRAT sandbox image {ctx.tag} from {source or dockerfile}\n", encoding="utf-8"
        )
        try:
            tag = _build(settings, ctx, checks, source, log)
        except SandboxError as exc:
            message = f"{exc}\n\nThe end of the build log ({log}):\n{_tail(log)}"
            failed.write_text(message, encoding="utf-8")
            raise SandboxError(message) from exc
        failed.unlink(missing_ok=True)
        return tag


def _build(settings: Settings, ctx: Context, checks: Sequence[str], source: str, log: Path) -> str:
    docker, short = settings.docker_path, ctx.digest[:16]
    base, candidate = f"{REPOSITORY}:{short}-base", f"{REPOSITORY}:{short}-candidate"
    labels = ["--label", f"{LABEL_HASH}={ctx.digest}", "--label", f"{LABEL_SOURCE}={source[:200]}"]
    timeout = float(settings.sandbox_build_timeout_seconds)
    started = time.monotonic()
    done = _run(docker, [*_build_args(docker), "-f", str(ctx.dockerfile), "-t", base,
                         *labels, str(ctx.folder)], timeout=timeout, log=log)  # fmt: skip
    if done.returncode != 0:
        raise SandboxError(f"building {source or 'the sandbox image'} failed")
    remaining = max(60.0, timeout - (time.monotonic() - started))
    done = _run(docker, [*_build_args(docker), "--network", "none", "-t", candidate,
                         *labels, "-"], timeout=remaining, stdin=PRAT_LAYER.format(base=base),
                log=log)  # fmt: skip
    _run(docker, ["image", "rm", base], timeout=DOCKER_TIMEOUT_SECONDS)
    if done.returncode != 0:
        raise SandboxError("adding PRAT's layer to the image failed")
    try:
        script = "; ".join(
            f"command -v {t} >/dev/null 2>&1 || echo missing:{t}" for t in REQUIRED_TOOLS
        )
        probe = _probe(docker, candidate, script, CHECK_TIMEOUT_SECONDS)
        if probe.returncode != 0:
            raise SandboxError(
                f"the image does not start a shell: {(probe.stderr or probe.stdout).strip()[-300:]}"
            )
        missing = re.findall(r"missing:(\S+)", probe.stdout)
        if missing:
            raise SandboxError(
                "the image lacks " + ", ".join(missing) + " (every sandbox image needs sh, git and "
                "socat: install them in the Dockerfile, e.g. apt-get install -y git socat)"
            )
        for command in checks:
            result = _probe(docker, candidate, command, CHECK_TIMEOUT_SECONDS)
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"\n$ check: {command}\n{result.stdout}{result.stderr}")
            if result.returncode != 0:
                raise SandboxError(
                    f"the image's check `{command}` failed (exit {result.returncode})"
                )
        tagged = _run(docker, ["tag", candidate, ctx.tag], timeout=DOCKER_TIMEOUT_SECONDS)
        if tagged.returncode != 0:
            raise SandboxError(f"tagging the image failed: {tagged.stderr.strip()}")
    finally:
        _run(docker, ["image", "rm", candidate], timeout=DOCKER_TIMEOUT_SECONDS)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"\nready: {ctx.tag}\n")
    return ctx.tag


# Resolving a project's image ---------------------------------------------------------------


@dataclass(frozen=True)
class Resolved:
    image: str | None  # None: the installation's image
    egress: tuple[str, ...]
    source: str  # where the image came from, in words


def dockerfile_of(spec: SandboxSpec | None, workdir: Path) -> Path | None:
    """The project's Dockerfile in ``workdir``: the one its project file names, else the
    default path when it exists. Raises when a named one is missing."""
    named = spec.dockerfile if spec is not None else None
    path = workdir / (named or DEFAULT_DOCKERFILE)
    if path.is_file():
        resolved = path.resolve()
        if not resolved.is_relative_to(workdir.resolve()):
            raise SandboxError(f"{named or DEFAULT_DOCKERFILE} points outside the repository")
        return path
    if named:
        raise SandboxError(
            f"the project file names {named} as its sandbox Dockerfile, but it is not there"
        )
    return None


def resolve(settings: Settings, spec: SandboxSpec | None, workdir: Path | None) -> Resolved:
    """The image and the extra egress hosts for a project's containers in ``workdir``."""
    from prat.sandbox.ecosystems import hosts

    egress: tuple[str, ...] = ()
    if spec is not None and settings.sandbox_project_egress == "ecosystems":
        egress = hosts(spec.ecosystems)
    dockerfile = dockerfile_of(spec, workdir) if workdir is not None else None
    if dockerfile is not None:
        relative = (
            dockerfile.relative_to(workdir).as_posix() if workdir is not None else dockerfile.name
        )
        if not settings.sandbox_project_images:
            raise SandboxError(
                f"this project has {relative}, but this installation does not build project images "
                "(sandbox_project_images = false)"
            )
        checks = list(spec.check) if spec is not None else []
        return Resolved(
            build(settings, dockerfile, checks=checks, source=relative), egress, relative
        )
    if spec is not None and spec.image:
        return Resolved(spec.image, egress, f"image {spec.image}")
    return Resolved(None, egress, f"PRAT's image {settings.sandbox_image}")


# Listing and pruning -----------------------------------------------------------------------


@dataclass(frozen=True)
class Built:
    tag: str
    digest: str
    source: str
    created: str
    size: str


def built_images(docker: str) -> list[Built]:
    args = ["image", "ls", "--filter", f"label={LABEL_HASH}", "--format", "{{json .}}"]
    done = _run(docker, args, timeout=DOCKER_TIMEOUT_SECONDS)
    if done.returncode != 0:
        raise SandboxError(f"docker image ls failed: {done.stderr.strip()}")
    out: list[Built] = []
    for line in done.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        tag = f"{row.get('Repository')}:{row.get('Tag')}"
        if row.get("Repository") != REPOSITORY or tag.endswith(("-base", "-candidate")):
            continue
        labels = _labels(docker, tag)
        out.append(Built(tag, labels.get(LABEL_HASH, ""), labels.get(LABEL_SOURCE, ""),
                         str(row.get("CreatedAt", "")), str(row.get("Size", ""))))  # fmt: skip
    return out


def _labels(docker: str, tag: str) -> dict[str, str]:
    done = _run(docker, ["image", "inspect", "--format", "{{json .Config.Labels}}", tag],
                timeout=DOCKER_TIMEOUT_SECONDS)  # fmt: skip
    try:
        return json.loads(done.stdout) or {}
    except ValueError:
        return {}


def prune(docker: str, keep: set[str], *, dry_run: bool = False) -> list[str]:
    """Remove PRAT's project images whose tag is not in ``keep``. Returns the tags removed (or that
    would be). Never touches any other image."""
    gone: list[str] = []
    for image in built_images(docker):
        if image.tag in keep or not image.tag.startswith(f"{REPOSITORY}:"):
            continue
        if not dry_run:
            _run(docker, ["image", "rm", image.tag], timeout=DOCKER_TIMEOUT_SECONDS)
        gone.append(image.tag)
    return gone
