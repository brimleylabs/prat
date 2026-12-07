"""The setup agent: one card that makes a freshly added project runnable by PRAT.

A project added without a project file gets a setup card (kind ``setup``). It runs through the
ordinary engine (worktree, policy, journal, gates, reviewers, your approval) with two
differences:

- Its agent is the one agent allowed to write ``.prat/``. It works out the project's stack and
  proposes ``.prat/project.toml`` (commands, gates, environments, notes) and an idempotent
  ``.prat/setup.sh`` that installs what the project needs.
- Its verify step proves the proposal: the proposed project file must load, its gates (setup
  first) must pass in the card's worktree, and every proposed environment must start and answer
  its health check on a free port. The results go to the reviewer like any gate.

When this machine has a Doltgres server for projects (``project_database_url``), PRAT creates a
database for the project there first, records its address as a machine-only variable
(``PRAT_DATABASE_URL`` in ``environments/<slug>.toml``, never committed) and gives it to the
agent, which declares it as a ``[[workspace.database]]`` so every later card gets its own branch
of the data.

Approving the card merges the project file like any change; PRAT then scans the project to seed
its knowledge.
"""

from __future__ import annotations

import contextlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from prat.config import Settings
from prat.domain import Autonomy
from prat.environments import EnvironmentError, EnvironmentManager, fill_ports, set_variable
from prat.projects import (
    PROJECT_FILE_REL,
    Environment,
    ProjectFileError,
    ProjectSpec,
    parse_spec,
    project_file_at,
    start_order,
)
from prat.verification import GateResult

DATABASE_VARIABLE = "PRAT_DATABASE_URL"
# The project's database on this machine's Dolt server (MySQL protocol), when it has one.
MYSQL_DATABASE_VARIABLE = "PRAT_MYSQL_URL"
SETUP_FILE_REL = ".prat/setup.sh"
ENVIRONMENT_POLL_SECONDS = 1.0
NO_HEALTH_WAIT_SECONDS = 5.0
# How long a ``checks`` URL may take to answer once its environment is healthy.
CHECK_SECONDS = 10.0

SETUP_TITLE = "Set up {name} for PRAT"
SETUP_GOAL = """\
Make this repository runnable and checkable by PRAT on this machine, for whatever stack it uses:
write the project file PRAT reads and a setup script that installs everything the project needs,
so that every later card can install, test and run the app the same way."""
SETUP_CRITERIA = """\
- .prat/project.toml loads (name, default_branch, autonomy = "medium", notes), defines setup and
  test commands (and lint or build where the project has them), and lists them as verify gates
  with setup first. Every gate passes in a fresh worktree.
- .prat/setup.sh installs the project's dependencies (language runtime packages, node modules,
  build steps, database migrations) into the worktree, can be run again safely, and fails with a
  clear message when a tool it needs is missing.
- Each way to run the app is an [[environment]] with a start command, a port or {port}, and a
  health URL; PRAT starts each one on a free port and it answers. One that depends on another
  finds it through {port:name} and has checks URLs that answer through it.
- Nothing secret is committed: credentials and machine-specific addresses come from environment
  variables, and the notes say which ones the app reads.
- The notes give a future agent the essentials: the layout, how to run and test, and anything
  that must never be run (live services, production data)."""

SETUP_ROLE = """\
You are PRAT's setup agent. A project was just added to PRAT, and PRAT cannot work on it until
it knows how to install, test and run it. You work in a git worktree of the project created for
this card, and you are the only agent allowed to write the project's .prat/ folder.

Work out the stack from the repository itself (manifests, lock files, READMEs, CI workflows,
Dockerfiles, existing scripts). Prefer the project's own tools and versions. Then write:

1. .prat/setup.sh, a POSIX shell script that PRAT runs from the repository root before every
   check. It installs into the worktree (a virtual environment, node_modules, vendor), never
   system-wide and never with sudo; it is safe to run again; it checks for the runtimes it needs
   and exits non-zero with a clear message when one is missing. If the app has a database, it
   prepares it (migrations) using the database variable described below.
2. .prat/project.toml: name, default_branch, autonomy = "medium", notes, [commands] with setup =
   "sh .prat/setup.sh", test (and lint, build where they exist), [verify] gates starting with
   setup, and an [[environment]] for each way to run the app: start (a command list or string,
   run without a shell; use {port} for the port PRAT assigns), cwd, env, port, and health (an
   http://127.0.0.1:{port}/... URL that answers when the app is up). An environment that talks
   to another one (a dev server that proxies an API) gets that one's port as {port:api}, never
   a fixed port, and lists checks URLs that prove it reaches it, for example
   checks = ["http://127.0.0.1:{port}/api/health"].

3. The container the project runs in. PRAT's default sandbox image has Python 3.12, Node 22, git,
   make, a C compiler and database clients; most Python and Node projects need nothing more. A
   project that needs another runtime (Java, Go, Rust, PHP, Ruby, .NET, C++ toolchains, a newer
   or older version of a language) gets .prat/sandbox/Dockerfile: FROM an official base image
   with a pinned version (for example eclipse-temurin:21-jdk, golang:1.23-bookworm,
   rust:1.82-bookworm, php:8.3-cli-bookworm), installing sh, git, socat and ca-certificates plus
   the toolchain, and nothing secret. PRAT builds it (never you), checks it has sh, git and socat,
   runs the [sandbox] check commands in it, and runs every later card, gate and environment in
   it; a build that fails reaches you as a failed gate with the end of the build log, so fix the
   Dockerfile and finish again. In .prat/project.toml, [sandbox] lists the ecosystems whose
   package registries setup and gates may reach (python, node, php, ruby, go, rust, java-maven,
   java-gradle, dotnet, elixir, dart, haskell, perl, r, swift) and check commands that prove the
   toolchain (["java -version", "mvn -v"]). Keep the image to what the project needs to build,
   test and run; dependencies of the project itself still install in setup.sh, not the image.

Before PRAT verifies, it saves your work and deletes everything git ignores in your worktree
(.venv, node_modules, vendor), then runs setup from that clean state, so prove the same before
you finish: first call report_progress (PRAT saves your work as a checkpoint), then run
`git clean -ffdX -e '!.prat-*'` (capital X: only ignored files go; a lowercase x also deletes
every file you have not saved yet, and never clean while helpers are still working), and then
setup and every gate, and judge each by its exit code,
not by piping it through tail. A dependency check in setup.sh must cover everything it installs,
or a stale environment will skip the install. Run your setup script and the gates yourself and
fix them until they pass, then start each
environment the way PRAT will and check its health URL, in one plain command that stops it there
(each tool call is a new shell):
`start-command > server.log 2>&1 & sleep 3; curl -s http://127.0.0.1:PORT/...; kill $!`.
PRAT's policy allows curl to 127.0.0.1 and kill of that command's own job only, and refuses
files outside the worktree such as /tmp. Delete the logs before you commit.
Commit your work."""

PROJECT_FILE_FORMAT = """\
# The project file format (PRAT reads exactly these keys)
name = "shop"
default_branch = "main"
autonomy = "medium"
notes = \"\"\"Short facts every agent should know.\"\"\"   # at most 4000 characters

[commands]
setup = "sh .prat/setup.sh"
test = ".venv/bin/python -m pytest -q"
lint = ".venv/bin/ruff check ."
build = "npm run build"

[verify]
gates = ["setup", "test", "lint"]
timeout_seconds = 900

[[environment]]
name = "dev"                     # lowercase letters, digits, dashes
label = "Web app"
start = [".venv/bin/uvicorn", "app.main:app", "--port", "{port}"]
cwd = "."
port = 8000
env = { APP_ENV = "development" }
health = "http://127.0.0.1:{port}/health"
ready_seconds = 60

[[environment]]                  # a second one that uses the first
name = "web"
start = ["node", "node_modules/vite/bin/vite.js", "--port", "{port}", "--strictPort"]
env = { API_PORT = "{port:dev}" }               # the port "dev" runs on; started first
health = "http://127.0.0.1:{port}/"
checks = ["http://127.0.0.1:{port}/api/health"] # must answer through this one

[sandbox]                        # only when PRAT's default image lacks the runtime
# dockerfile = ".prat/sandbox/Dockerfile"   # the default path; PRAT builds and checks it
ecosystems = ["java-maven"]      # package registries setup and gates may reach
check = ["java -version", "mvn -v"]   # the built image must pass these

[[workspace.database]]           # only when PRAT gave you a database (see below)
name = "app"
kind = "doltgres"
url_env = "PRAT_DATABASE_URL"
app_url_env = "DATABASE_URL"     # the variable the app reads its full database URL from
# database_env = "DB_NAME"       # only for an app that reads just the database name

[crew]                           # who works on this project
lead = "laravel"                 # python, react, node, laravel, php, go or generalist
skills = ["laravel-development", "php-development", "web-ui-checks"]   # stack skills to carry

[[job]]                          # long-running work: a crawl, a backfill, batch model calls
name = "enrich"                  # lowercase letters, digits, - and _
label = "Enrich records"
command = ["php", "artisan", "app:enrich"]
database = "branch"              # its own database branch, landed or discarded afterwards
stall_minutes = 10               # no progress for this long = stalled"""


SETUP_PLAYBOOK = """\
# How to solve problems
Work the way a careful senior engineer does: reproduce the failure, read the whole error (not the
tail of it), find the root cause in the code or configuration, fix it at its source, then prove
the fix from a clean state (save with report_progress, then `git clean -ffdX -e '!.prat-*'`, setup,
every gate; never a lowercase -x, which deletes unsaved work) and prove a second
run is clean too. Never make a failure pass by skipping it, catching it, downgrading it to a
warning or deleting the check. When two fixes would work, choose the one that also holds in
production and in a fresh clone. Say in your summary what failed, why, and what you changed.

Situations you will meet, in any language, and how to resolve them:
- Migrations that fail on a fresh database. Long-lived projects carry migrations written against
  production's state: a key or index that exists only there, a file dated before a rename it
  relies on, a drop of something a later edit stopped creating. Find the first failing migration
  and make it check what is there before it changes anything (the table, column, index or
  foreign key, through information_schema or the framework's schema API), using whichever name
  the table has at that point. Production already ran it and never runs it again, so this is
  safe there. Prove it: every migration runs on an empty database, and a second run has nothing
  to do. A setup script must fail on any migration error; it never warns and carries on.
- A schema dump plus migrations. Load the dump, then migrate. When they disagree, fix the
  migration as above; never edit the dump by hand.
- Database engine limits on this machine (Dolt, Doltgres). Table partitions, some batched
  multi-row inserts, some aggregate clauses and constraint names left behind by a table rename
  can fail here and nowhere else. Fix them on the development path only (create the table without
  partitions in dev, seed one row at a time, rename the constraint in the dev database) and never
  change how the app behaves in production. Report each one.
- Generated or built files that git still tracks although .gitignore lists them: untrack them in
  an ordinary commit (`git rm --cached`). Setup must never write to .git (no update-index, no
  config, no hooks): in the sandbox the repository's git data is read-only.
- A missing runtime or tool in the sandbox (`java: not found`, the wrong Go or PHP version, a
  missing C library). Do not download it in setup.sh: put it in .prat/sandbox/Dockerfile (an
  official base image at a pinned version, plus sh, git, socat and the tool), add a [sandbox]
  check that proves it, and name the ecosystem whose registry setup installs from. A build
  failure comes back as a gate with the build log's last lines: read them, fix the Dockerfile.
  Allowed bases are official distribution and language images; a FROM outside them is refused.
- The network. Card commands may run in a sandbox that reaches only the package registries
  (through a proxy) and the card's databases (through relays named prat-db-<port>, or
  host.docker.internal for a running environment). Install with the language's own package
  manager and registry; never download install scripts from anywhere else. A guard that insists
  the database is on this machine must also accept those relay names.
- Environments built somewhere else. A virtual environment, a compiled extension or a cached
  build points at the exact interpreter or toolchain that made it, and a project may run on this
  machine and inside the sandbox's container. Setup must check that what it finds still works
  (run the environment's interpreter, not just test that the folder exists) and rebuild it when
  it does not.
- Seed or demo data. When the development database already holds data, the app's demo seeding
  must not add more or collide with it: turn it off with the app's own switch, set in the
  environment, not in code.
- Live systems. Anything that sends email, publishes, pushes to a mailing service, polls a third
  party or writes to production must be off in development: blank its credentials in the
  project's environment, set the app's own flags, add a guard that refuses to start the app when
  live credentials or production addresses are present, and write the rule in the notes.
- Production layout that differs from this machine (several databases on separate servers in
  production, one server here): say so in the notes so no card relies on a join or a transaction
  across them.
- A missing runtime or toolchain (a compiler, a language version) that cannot be installed into
  the worktree: in the sandbox, name the container image the project needs ([sandbox] image);
  otherwise finish with BLOCKED and the exact runtime and version.
- A dependency release that breaks the app (a 500 on every request, an import error after a fresh
  install): find the release that changed, pin the last good version in the project's own
  dependency file with a comment saying why, and prove a fresh install works.
- Data. Never copy production data into a development database; use the database PRAT gives you.
- An error you do not recognise: run the failing command alone with verbose output, check the
  versions in use, read the framework's own message and the project's CI configuration to see how
  upstream runs it, and change one thing at a time."""


def setup_system_prompt(
    *,
    name: str,
    default_branch: str,
    autonomy: Autonomy,
    database: bool,
    mysql: bool = False,
    repo_instructions: str | None = None,
) -> str:
    parts = [SETUP_ROLE]
    if repo_instructions:
        parts.append(repo_instructions)
    facts = [
        f"# Project: {name}",
        f"Default branch: {default_branch}.",
        f"Autonomy level for this run: {autonomy}. You may run local programs and scripts; "
        "downloading packages directly (pip, npm, curl to the internet) is denied, so put "
        "installs in .prat/setup.sh and run it with `sh .prat/setup.sh`.",
    ]
    if database:
        facts.append(
            f"PRAT created a database for this project and put its address in the variable "
            f"{DATABASE_VARIABLE} (a Postgres URL on PRAT's Doltgres server). If the app uses a "
            "database, use that one: declare it as the [[workspace.database]] shown below, with "
            "app_url_env set to the variable the app reads its database URL from (PRAT puts a "
            "plain postgresql:// URL there, pointed at the right branch), and never write the "
            "address into a file. Every later card gets its own branch of this database, so the "
            "setup script and the app must read that variable, not a fixed address. An app "
            "that names its driver in the URL scheme (postgresql+psycopg://, "
            'postgresql+asyncpg://) gets it through app_url_driver = "postgresql+psycopg" '
            "in its [[workspace.database]]; never change the app's code to accept PRAT's URL."
        )
    if mysql:
        facts.append(
            f"PRAT also created a MySQL-protocol database for this project and put its address "
            f"in the variable {MYSQL_DATABASE_VARIABLE} (a mysql:// URL on PRAT's Dolt server, "
            "which branches per card the same way). Use the database engine the app uses in "
            "production: an app built for MySQL or MariaDB (a Laravel app whose config defaults "
            "to mysql, migrations with MySQL-only types) uses this one, declared with "
            f'kind = "dolt" and url_env = "{MYSQL_DATABASE_VARIABLE}"; an app built for '
            "PostgreSQL uses the Postgres one. An app that reads separate settings instead of "
            "a URL (DB_HOST, DB_PORT, DB_DATABASE) can usually read one URL as well (Laravel "
            "reads DB_URL); set app_url_env to that."
        )
    if database or mysql:
        facts.append(
            "Never change the app's code, migrations or tests to suit PRAT's database. A "
            "migration that fails on any fresh database is the exception: fix it as the "
            "problem-solving section describes. If the app cannot run on the database PRAT "
            "gave it, say so in your summary; PRAT tries plain PostgreSQL itself when a "
            "Doltgres check fails."
        )
    if not (database or mysql):
        facts.append(
            "PRAT has no database server for projects on this machine. If the app needs a "
            "database, use what the repository provides for development (SQLite or similar) "
            "and say so in the notes."
        )
    facts.append(
        "Name the project's crew in [crew]: the lead that fits its main stack and the stack "
        "skills it should carry (from: python-development, node-typescript-development, "
        "react-development, laravel-development, php-development, go-development, "
        "web-ui-checks). Declare a [[job]] for each long-running script the project has (a "
        "crawl, a backfill, an import, batch model calls) with the command that runs it. If "
        "the test suite is heavy (minutes, many processes), set gate_slots = 1 at the top "
        "level (before any [table]). Then propose one skill with the propose_skill tool: the "
        "project's vocabulary and layout (its domain words, where things live, the commands, "
        "the traps you found), so every later agent starts already knowing them."
    )
    parts += [
        "\n".join(facts),
        PROJECT_FILE_FORMAT,
        SETUP_PLAYBOOK,
        "\n".join(
            [
                "# Rules",
                "- Work only inside the current directory, the card's worktree.",
                "- Commit your work with clear messages. Never push.",
                "- Do not read or write secret files (.env, keys, credentials), and never put a "
                "password or token in a committed file.",
                "- Change only .prat/ unless the project cannot run without a small fix; say "
                "why in your summary if you change anything else.",
                "- If PRAT's policy denies a call, do not try to get around it.",
                "- Finish with a short summary: the stack you found, the commands, the "
                "environments and what you checked.",
            ]
        ),
        "# If you are blocked\nIf the project needs something only a person can provide (a "
        "licence, an account, a missing runtime that is not installed), make the last line of "
        "your final message:\n\nBLOCKED: <one specific question>",
    ]
    return "\n\n".join(parts) + "\n"


SETUP_TASK = "Set this project up for PRAT as described in your instructions."


# Proving the proposal ----------------------------------------------------------------------


def proposed_spec(worktree: Path) -> tuple[ProjectSpec | None, str | None]:
    """The project file the setup agent proposed, or why there is none that loads."""
    path = project_file_at(worktree) or worktree / PROJECT_FILE_REL
    if not path.is_file():
        return None, f"no {PROJECT_FILE_REL} was written"
    try:
        spec = parse_spec(path.read_text(encoding="utf-8"), source=PROJECT_FILE_REL)
    except (OSError, ProjectFileError) as exc:
        return None, str(exc)
    if not spec.verify.gates:
        return spec, f"{PROJECT_FILE_REL} lists no verify gates"
    return spec, None


@dataclass
class EnvironmentCheck:
    name: str
    passed: bool
    port: int | None
    seconds: float
    detail: str
    log_tail: str = ""

    def as_gate(self) -> GateResult:
        """The check as a gate result, so the reviewer and the board show it next to the gates
        and a failure fails the run like a gate."""
        return GateResult(
            name=f"environment:{self.name}",
            command=f"start {self.name} and check its health",
            exit_code=0 if self.passed else 1,
            passed=self.passed,
            timed_out=False,
            cancelled=False,
            duration_seconds=round(self.seconds, 1),
            output_tail=(self.detail + ("\n" + self.log_tail if self.log_tail else ""))[-4000:],
            log_path="",
        )


def problem_gate(problem: str) -> GateResult:
    """A proposal that does not load, as a failed gate."""
    return GateResult(
        name="project-file",
        command=f"load {PROJECT_FILE_REL}",
        exit_code=1,
        passed=False,
        timed_out=False,
        cancelled=False,
        duration_seconds=0.0,
        output_tail=problem,
        log_path="",
    )


def leftover_gate(worktree: Path) -> GateResult | None:
    """Setup and the environments must leave every tracked file as they found it: in a
    person's checkout, a modified file stops PRAT from bringing approved work in. None when
    nothing tracked changed."""
    from prat.git import Git

    changed = Git(worktree).run("status", "--porcelain", "--untracked-files=no", check=False)
    lines = [line for line in changed.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    shown = "\n".join(lines[:20]) + ("\n..." if len(lines) > 20 else "")
    return GateResult(
        name="tracked-files",
        command="git status --untracked-files=no",
        exit_code=1,
        passed=False,
        timed_out=False,
        cancelled=False,
        duration_seconds=0.0,
        output_tail=(
            "Setup or an environment changed files the repository tracks. Leave them as "
            "they were (build into an ignored folder, or restore what the build rewrote):\n" + shown
        ),
        log_path="",
    )


# A page that is an uncaught error, served with a success status (PHP's built-in server does).
CRASH_MARKERS: tuple[bytes, ...] = (
    b"<b>Fatal error</b>:",
    b"<b>Parse error</b>:",
    b"PHP Fatal error:",
    b"Fatal error: Uncaught",
    b"Traceback (most recent call last):",
)


def _answers(url: str, *, below: int = 500) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2.0) as response:  # noqa: S310
            if int(response.status) >= below:
                return False
            head = response.read(65536)
            return not any(marker in head for marker in CRASH_MARKERS)
    except urllib.error.HTTPError as exc:
        return exc.code < below
    except (OSError, ValueError):
        return False


class _AssetLinks(HTMLParser):
    """The stylesheets, scripts and images a page asks for."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "link" and "stylesheet" in (values.get("rel") or "").lower().split():
            link = values.get("href")
        elif tag in ("script", "img"):
            link = values.get("src")
        else:
            return
        if link and not link.startswith("data:"):
            self.links.append(link)


def _missing_assets(url: str, *, limit: int = 20) -> list[str]:
    """The page's own stylesheets, scripts and images (on the same host and port) that do
    not load: an app can answer its health URL with a page whose styles or logo are missing
    because a build or link step never ran."""
    try:
        with urllib.request.urlopen(url, timeout=CHECK_SECONDS) as response:  # noqa: S310
            final = response.geturl()
            body = response.read(1_000_000).decode("utf-8", "replace")
    except (OSError, ValueError):
        return []
    parser = _AssetLinks()
    with contextlib.suppress(Exception):
        parser.feed(body)
    origin = urllib.parse.urlsplit(final)
    missing: list[str] = []
    for link in dict.fromkeys(parser.links):
        asset = urllib.parse.urljoin(final, link)
        parts = urllib.parse.urlsplit(asset)
        if parts.scheme not in ("http", "https") or parts.port != origin.port:
            continue
        if parts.hostname not in (origin.hostname, "127.0.0.1", "localhost"):
            continue
        limit -= 1
        if limit < 0:
            break
        if not _answers(asset, below=400):
            missing.append(parts.path)
    return missing


def check_environments(
    manager: EnvironmentManager,
    slug: str,
    spec: ProjectSpec,
    worktree: Path,
    card_id: int,
    variables: Mapping[str, str],
    *,
    stop: Callable[[], bool] = lambda: False,
    envs: Sequence[Environment] | None = None,
) -> list[EnvironmentCheck]:
    """Start every environment in the worktree on free ports, each after the ones whose ports
    it uses, wait for its health URL to answer (or, without one, for it to stay up), then ask
    each of its ``checks`` URLs, which must answer without an error. All of them stay up until
    every one is checked, so an environment that talks to another is checked against it; then
    they are stopped. ``envs`` replaces the spec's environments (this machine's overrides)."""
    chosen = list(spec.environment if envs is None else envs)
    try:
        order = start_order(chosen)
    except ValueError as exc:
        return [EnvironmentCheck("environments", False, None, 0.0, str(exc))]
    checks: list[EnvironmentCheck] = []
    running: list[Environment] = []
    try:
        for env in order:
            if stop():
                break
            checks.append(_check_one(manager, slug, env, worktree, card_id, variables, stop))
            if manager.view(slug, env, card_id=card_id).running:
                running.append(env)
    finally:
        for env in reversed(running):
            with contextlib.suppress(EnvironmentError):
                manager.stop(slug, env, card_id=card_id, extra_env=variables)
    return checks


def _check_one(
    manager: EnvironmentManager,
    slug: str,
    env: Environment,
    worktree: Path,
    card_id: int,
    variables: Mapping[str, str],
    stop: Callable[[], bool],
) -> EnvironmentCheck:
    started = time.monotonic()
    try:
        view = manager.start(slug, env, worktree, card_id=card_id, extra_env=variables)
    except EnvironmentError as exc:
        return EnvironmentCheck(env.name, False, None, 0.0, f"did not start: {exc}")
    port = view.port
    others = manager.ports(slug, card_id)
    passed, detail = False, ""
    if env.health:
        url = fill_ports(env.health, port, others)
        deadline = started + env.ready_seconds
        while time.monotonic() < deadline and not stop():
            if _answers(url):
                passed, detail = True, f"{url} answered"
                break
            if not manager.view(slug, env, card_id=card_id).running:
                detail = "the process exited before answering"
                break
            time.sleep(ENVIRONMENT_POLL_SECONDS)
        else:
            detail = detail or f"{url} did not answer within {env.ready_seconds:.0f}s"
    else:
        time.sleep(NO_HEALTH_WAIT_SECONDS)
        passed = manager.view(slug, env, card_id=card_id).running
        detail = "still running (no health URL to check)" if passed else "exited"
    if passed and env.health:
        missing = _missing_assets(fill_ports(env.health, port, others))
        if missing:
            passed = False
            detail += "; the page's own files did not load: " + ", ".join(missing)
    if passed:
        for check in env.checks:
            url = fill_ports(check, port, others)
            deadline = time.monotonic() + CHECK_SECONDS
            answered = _answers(url, below=400)
            while not answered and time.monotonic() < deadline and not stop():
                time.sleep(ENVIRONMENT_POLL_SECONDS)
                answered = _answers(url, below=400)
            if answered:
                detail += f"; {url} answered"
            else:
                passed = False
                detail += f"; {url} did not answer without an error"
    log_tail = manager.view(slug, env, card_id=card_id).log_tail if not passed else ""
    return EnvironmentCheck(
        env.name, passed, port, time.monotonic() - started, detail, log_tail[-2000:]
    )


# The project database --------------------------------------------------------------------


def database_name(slug: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", slug.lower())[:60] or "project"


def create_project_database(settings: Settings, slug: str) -> str | None:
    """Create the project's database on this machine's Doltgres server (if one is set and the
    database does not exist yet) and record its address as the machine-only variable
    ``PRAT_DATABASE_URL``. Returns the address, or None without a server. A Dolt server for
    MySQL projects gets the project's database too."""
    if settings.project_database_url is None:
        create_mysql_database(settings, slug)
        return None
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    server = make_url(settings.project_database_url.get_secret_value())
    name = database_name(slug)
    engine = create_engine(server, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            found = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            ).first()
            if found is None:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()
    address = server.set(database=name).render_as_string(hide_password=False)
    set_variable(settings.home, slug, DATABASE_VARIABLE, address)
    create_mysql_database(settings, slug)
    return address


def create_mysql_database(settings: Settings, slug: str) -> str | None:
    """The same on this machine's Dolt server (MySQL protocol), recorded as
    ``PRAT_MYSQL_URL``. Returns the address, or None without a server."""
    if settings.project_mysql_url is None:
        return None
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    server = make_url(settings.project_mysql_url.get_secret_value())
    name = database_name(slug)
    engine = create_engine(server, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.execute(text(f"CREATE DATABASE IF NOT EXISTS `{name}`"))
    finally:
        engine.dispose()
    address = server.set(database=name).render_as_string(hide_password=False)
    set_variable(settings.home, slug, MYSQL_DATABASE_VARIABLE, address)
    return address


def describe(checks: Sequence[EnvironmentCheck]) -> str:
    return "; ".join(f"{c.name}: {'ok' if c.passed else c.detail}" for c in checks)


# Starting it ---------------------------------------------------------------------------------


def needs_setup(checkout: Path) -> bool:
    """Whether a project has no committed project file for PRAT yet."""
    return project_file_at(checkout) is None


def add_setup_card(session: Any, project: Any, settings: Settings, *, database: bool = True) -> Any:
    """Create the project's setup card, ready to run, after making its database (when this
    machine has a database server for projects, unless ``database`` is False because the
    caller made it already). Returns the card."""
    from prat import store
    from prat.domain import CardKind, Complexity

    if database:
        create_project_database(settings, project.slug)
    return store.add_card(
        session,
        project,
        title=SETUP_TITLE.format(name=project.name),
        goal=SETUP_GOAL,
        acceptance_criteria=SETUP_CRITERIA,
        complexity=Complexity.MEDIUM,
        kind=CardKind.SETUP,
        ready=True,
    )


# Falling back to plain PostgreSQL -------------------------------------------------------------

FALLBACK_NOTE = "PRAT_DATABASE_FALLBACK"


def fallback_database(settings: Settings, slug: str) -> str | None:
    """Create the project's database on the fallback PostgreSQL server, if one is set, and
    return its address (not recorded yet). None without a fallback server."""
    if settings.fallback_database_url is None:
        return None
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    server = make_url(settings.fallback_database_url.get_secret_value())
    name = database_name(slug)
    engine = create_engine(server, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            if (
                connection.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
                ).first()
                is None
            ):
                connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()
    return server.set(database=name).render_as_string(hide_password=False)


def switch_to_fallback(settings: Settings, slug: str, address: str, reason: str) -> None:
    """Point the project's database variable at plain PostgreSQL for good, and say why."""
    set_variable(settings.home, slug, DATABASE_VARIABLE, address)
    set_variable(settings.home, slug, FALLBACK_NOTE, reason[:300])


def fallback_gate(failed: Sequence[GateResult]) -> GateResult:
    """The switch to PostgreSQL, reported next to the gates so the reviewer and you see it."""
    first = failed[0]
    tail = first.output_tail.strip().splitlines()[-1:] if first.output_tail.strip() else []
    return GateResult(
        name="database-fallback",
        command="run the gates again on plain PostgreSQL",
        exit_code=0,
        passed=True,
        timed_out=False,
        cancelled=False,
        duration_seconds=0.0,
        output_tail=(
            f"On Doltgres the {first.name} gate failed"
            + (f" ({tail[0][:200]})" if tail else "")
            + ". On plain PostgreSQL every gate passed, so the project now uses PostgreSQL: each "
            "card gets its own copy of the database, without a data diff at review or a data "
            "merge on approve."
        ),
        log_path="",
    )
