"""Verification of a run's result before it can reach review.

* Gates: the project's own commands (test, lint, build...) run in the card
  worktree with a timeout. Output goes to a log file kept as evidence.
* Empty diff: an execute step that changed nothing is a failure, never a
  success, whatever the agent said.
* Oversize diff: too many changed lines or files fails the run.
* Protected paths: a diff that touches a protected path fails, even if the
  write got past the tool policy some other way.
* Secrets: added lines are scanned for credential-shaped literals.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from prat import paths
from prat.git.worktree import DiffStats
from prat.policy.secrets import scan_diff_additions
from prat.proc import spawn
from prat.projects import (
    PROJECT_DIR,
    SECRET_PATH_EXCEPTIONS,
    ProjectSpec,
    command_steps,
    command_text,
)
from prat.sandbox import Sandbox, SandboxError

OUTPUT_TAIL_CHARS = 4000


@dataclass(frozen=True)
class GateResult:
    name: str
    command: str
    exit_code: int | None
    passed: bool
    timed_out: bool
    cancelled: bool
    duration_seconds: float
    output_tail: str
    log_path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def summary(self) -> str:
        if self.cancelled:
            return f"gate {self.name!r} was cancelled"
        if self.timed_out:
            return f"gate {self.name!r} timed out after {self.duration_seconds:.0f}s"
        if self.exit_code is None:
            return f"gate {self.name!r} could not start: {self.output_tail.strip()}"
        state = "passed" if self.passed else f"failed (exit {self.exit_code})"
        return f"gate {self.name!r} {state}"


@dataclass(frozen=True)
class Finding:
    kind: str
    message: str
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tail(path: Path, chars: int = OUTPUT_TAIL_CHARS) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    return data[-chars * 4 :].decode("utf-8", errors="replace")[-chars:]


def run_command(
    argv: Sequence[str],
    cwd: Path,
    *,
    timeout: float,
    log_path: Path,
    stop: threading.Event | None = None,
    env: dict[str, str] | None = None,
    sandbox: Sandbox | None = None,
) -> tuple[int | None, bool, bool, str]:
    """Run ``argv`` with output to ``log_path``.

    Returns ``(exit_code, timed_out, cancelled, error)``. ``exit_code`` is
    ``None`` when the process could not start or was stopped. On a timeout or
    a stop the whole process tree is killed, on every platform (``prat.proc``).
    With a sandbox, ``argv`` runs in a container that gets only ``env``; on a timeout or a
    stop that container is removed.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    argv = list(argv)
    container: str | None = None
    if sandbox is not None:
        container = f"{sandbox.prefix}-gate-{uuid.uuid4().hex[:8]}"
        try:
            argv = sandbox.run_argv(argv, cwd=cwd, env=env, name=container, tag="gate")
        except (OSError, SandboxError) as exc:
            return None, False, False, f"sandbox: {exc}"
        env = None
    resolved = shutil.which(argv[0], path=os.environ.get("PATH")) if argv else None
    if resolved is None and argv and (cwd / argv[0]).exists():
        resolved = str(cwd / argv[0])
    if resolved:
        argv[0] = resolved
    with log_path.open("wb") as log:
        try:
            tree = spawn(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            return None, False, False, f"{type(exc).__name__}: {exc}"
        with tree:
            proc = tree.proc
            deadline = time.monotonic() + timeout
            while True:
                code = proc.poll()
                if code is not None:
                    return code, False, False, ""
                cancelled = stop is not None and stop.is_set()
                if cancelled or time.monotonic() >= deadline:
                    # The gate and everything it started: workers, shells, servers.
                    tree.kill()
                    proc.wait()
                    if sandbox is not None and container is not None:
                        sandbox.remove(container)
                    return None, not cancelled, cancelled, ""
                time.sleep(0.05)


# Gates run code the agent wrote; PRAT's own settings and keys stay out of its reach.
PRIVATE_ENV_PREFIXES: tuple[str, ...] = ("PRAT_", "ANTHROPIC_", "CLAUDE_CODE_")


def gate_environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """PRAT's environment without its own settings and keys, plus ``extra``."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(PRIVATE_ENV_PREFIXES)
    }
    env.update(extra or {})
    return env


def run_gates(
    spec: ProjectSpec,
    cwd: Path,
    log_dir: Path,
    *,
    names: Sequence[str] | None = None,
    stop: threading.Event | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    sandbox: Sandbox | None = None,
) -> list[GateResult]:
    """Run the configured gates in order, stopping at the first failure.

    ``env`` adds to (or replaces) variables of PRAT's own environment, for
    example to point the project's database at the card's branch. With a sandbox the gates
    run in containers that see ``env`` and nothing of PRAT's environment.
    """
    results: list[GateResult] = []
    gate_env = dict(env or {}) if sandbox is not None else gate_environment(env)
    gate_names = list(names) if names is not None else list(spec.verify.gates)
    limit = timeout if timeout is not None else spec.verify.timeout_seconds
    for name in gate_names:
        command = spec.commands.get(name)
        if command is None:
            results.append(
                GateResult(name, "", None, False, False, False, 0.0, "no command defined", "")
            )
            break
        log_path = log_dir / f"gate-{name}.log"
        started = time.monotonic()
        steps = command_steps(command)
        for index, argv in enumerate(steps):
            # "a && b": each step runs only when the one before passed; the log shows them all.
            step_log = log_path if len(steps) == 1 else log_dir / f"gate-{name}-{index + 1}.log"
            code, timed_out, cancelled, error = run_command(
                argv,
                cwd,
                timeout=max(1.0, limit - (time.monotonic() - started)),
                log_path=step_log,
                stop=stop,
                env=gate_env,
                sandbox=sandbox,
            )
            if len(steps) > 1:
                with log_path.open("ab" if index else "wb") as joined:
                    joined.write(f"$ {' '.join(argv)}\n".encode() + step_log.read_bytes())
            if code != 0 or timed_out or cancelled:
                break
        duration = time.monotonic() - started
        output = error or _tail(log_path)
        result = GateResult(
            name=name,
            command=command_text(command),
            exit_code=code,
            passed=code == 0 and not timed_out and not cancelled,
            timed_out=timed_out,
            cancelled=cancelled,
            duration_seconds=round(duration, 3),
            output_tail=output,
            log_path=str(log_path),
        )
        results.append(result)
        if not result.passed:
            break
    return results


CLEAN_DIR = ".prat-clean"
CLEAN_GATE = "clean"
CLEAN_HINT = (
    "The gates pass in the worktree but `{gate}` fails on a clean checkout of the commit: only "
    "the files in git, with the installed tools but nothing the setup step made, which is how "
    "a CI job (and the deploy) runs it. Commit every file the code needs, and make the tests "
    "create what they use (a temporary database or folder) instead of relying on setup.\n\n"
)


def clean_copy(worktree: Path, commit: str, keep: Sequence[str]) -> Path:
    """The committed tree of ``commit`` in ``<worktree>/.prat-clean``, with the folders in
    ``keep`` (installed tools) linked from the worktree. Inside the worktree, so a sandbox
    that mounts only the worktree sees it at the same path."""
    dest = worktree / CLEAN_DIR
    if dest.exists() or dest.is_symlink():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir()
    archive = subprocess.run(
        ["git", "-C", str(worktree), "archive", "--format=tar", commit],
        capture_output=True,
        check=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(dest, filter="data")
    for name in keep:
        source = worktree / name
        target = dest / name
        if "/" in name.strip("/") or name in ("", ".", ".."):
            continue
        if source.exists() and not target.exists():
            target.symlink_to(source, target_is_directory=source.is_dir())
    return dest


def run_clean_gates(
    spec: ProjectSpec,
    worktree: Path,
    commit: str,
    log_dir: Path,
    *,
    stop: threading.Event | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    sandbox: Sandbox | None = None,
) -> GateResult | None:
    """The gates other than setup, run on a clean checkout of ``commit`` (``clean_copy``).
    One result named ``clean``; ``None`` when there is nothing to run."""
    names = [name for name in spec.verify.gates if name != "setup"]
    if not names:
        return None
    started = time.monotonic()
    try:
        dest = clean_copy(worktree, commit, spec.verify.clean_keep)
    except (subprocess.CalledProcessError, OSError, tarfile.TarError) as exc:
        detail = (
            exc.stderr.decode(errors="replace")
            if isinstance(exc, subprocess.CalledProcessError)
            else str(exc)
        )
        return GateResult(
            CLEAN_GATE, "", None, False, False, False, 0.0, f"clean checkout: {detail}"[:2000], ""
        )
    try:
        results = run_gates(
            spec,
            dest,
            log_dir / "clean",
            names=names,
            stop=stop,
            timeout=timeout,
            env=env,
            sandbox=sandbox,
        )
    finally:
        shutil.rmtree(dest, ignore_errors=True)
    duration = round(time.monotonic() - started, 3)
    failed = next((r for r in results if not r.passed), None)
    if failed is None:
        return GateResult(
            CLEAN_GATE,
            " && ".join(r.command for r in results),
            0,
            True,
            False,
            False,
            duration,
            "",
            "",
        )
    tail = (
        failed.output_tail
        if failed.cancelled
        else CLEAN_HINT.format(gate=failed.name) + failed.output_tail
    )
    return GateResult(
        CLEAN_GATE,
        failed.command,
        failed.exit_code,
        False,
        failed.timed_out,
        failed.cancelled,
        duration,
        tail,
        failed.log_path,
    )


def empty_diff_finding(stats: DiffStats) -> Finding | None:
    if stats.empty:
        return Finding("empty_diff", "the run produced no changes")
    return None


def check_diff(
    stats: DiffStats,
    diff_text: str,
    spec: ProjectSpec,
    *,
    case_insensitive: bool,
    project_files: bool = False,
) -> list[Finding]:
    """Size, protected-path and secret checks on a card's diff. ``project_files`` allows
    changes under ``.prat/`` (the setup card's whole job)."""
    findings: list[Finding] = []
    if spec.max_diff_lines is not None and stats.changed_lines > spec.max_diff_lines:
        findings.append(
            Finding(
                "oversize_diff",
                f"diff changes {stats.changed_lines} lines, limit is {spec.max_diff_lines}",
            )
        )
    if spec.max_diff_files is not None and len(stats.files) > spec.max_diff_files:
        findings.append(
            Finding(
                "oversize_diff",
                f"diff touches {len(stats.files)} files, limit is {spec.max_diff_files}",
            )
        )
    protected = [p for p in spec.all_protected if not (project_files and p == f"{PROJECT_DIR}/")]
    for changed in stats.files:
        pattern = paths.matches_any(changed.path, protected, case_insensitive)
        if pattern is not None:
            findings.append(
                Finding(
                    "protected_path", f"{changed.path} matches protected {pattern!r}", changed.path
                )
            )
            continue
        basename = changed.path.rsplit("/", 1)[-1]
        if paths.matches_any(basename, SECRET_PATH_EXCEPTIONS, case_insensitive):
            continue
        secret = paths.matches_any(changed.path, spec.all_secret_paths, case_insensitive)
        if secret is not None and changed.status != "D":
            findings.append(
                Finding("secret_file", f"{changed.path} looks like a secret file", changed.path)
            )
    for file, match in scan_diff_additions(diff_text):
        findings.append(
            Finding("secret_literal", f"{match.kind} on added line ({match.preview})", file)
        )
    return findings
