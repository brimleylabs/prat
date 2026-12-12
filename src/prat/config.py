"""Settings for a PRAT installation.

Values come from, highest priority first: explicit overrides passed to
:func:`load_settings`, environment variables prefixed ``PRAT_``, the TOML file
``$PRAT_HOME/config.toml``, and the defaults below. ``database_url`` is the exception: it
is never read from the environment, because ``PRAT_DATABASE_URL`` names a project's
database (see :data:`NOT_FROM_ENVIRONMENT`).

``PRAT_HOME`` itself is resolved before anything else (argument, then the
``PRAT_HOME`` environment variable, then ``~/.prat``) because it decides where
the TOML file lives.
"""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from prat.domain import Autonomy
from prat.model_registry import validate_role_map
from prat.sandbox.ecosystems import DEFAULT_BASE_IMAGES

CONFIG_FILE_NAME = "config.toml"
DB_FILE_NAME = "prat.db"


class AuthMode(StrEnum):
    """How the Claude runtime authenticates.

    ``api_key``
        The default. An Anthropic API key from ``ANTHROPIC_API_KEY`` or the
        ``anthropic_api_key`` setting. Correct for anyone, including teams.
    ``claude_login``
        Opt in, single person only: the unmodified Claude Code binary uses the
        login its owner made with ``claude /login`` (or ``claude setup-token``).
        PRAT never reads, stores or forwards those credentials. See
        docs/SECURITY.md and the README before enabling it.
    """

    API_KEY = "api_key"
    CLAUDE_LOGIN = "claude_login"


def resolve_home(home: str | os.PathLike[str] | None = None) -> Path:
    """Return the absolute PRAT home directory (not created)."""
    if home is not None:
        raw = Path(home)
    elif os.environ.get("PRAT_HOME"):
        raw = Path(os.environ["PRAT_HOME"])
    else:
        raw = Path.home() / ".prat"
    return raw.expanduser().resolve()


# Settings never read from the environment. PRAT_DATABASE_URL is the variable a project's
# app, setup and checks read for the project's own database; a shell that has exported it
# must not move PRAT's records onto that database. PRAT's own address comes from config.toml.
NOT_FROM_ENVIRONMENT = frozenset({"database_url"})


class _InstallationEnv(EnvSettingsSource):
    """The ``PRAT_`` environment, less the names that belong to projects."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        if field_name in NOT_FROM_ENVIRONMENT:
            return None, field_name, False
        return super().get_field_value(field, field_name)


class HubLink(BaseModel):
    """One project allowed to exchange cards with a PRAT Hub (prat.hub). Projects that are
    not listed never send or receive anything."""

    model_config = ConfigDict(extra="forbid")

    project: str
    workspace: str
    hub_project: str
    # The local card starts ready instead of draft, so it runs without a person's go-ahead.
    auto_ready: bool = False


EgressHost = Annotated[str, Field(pattern=r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", max_length=253)]


class HubSettings(BaseModel):
    """The optional link to a PRAT Hub: ``[hub]`` and ``[[hub.link]]`` in config.toml."""

    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    # A file holding the bearer token (owner-only); the token is never printed or logged.
    token_file: Path | None = None
    enabled: bool = False
    # Seconds between syncs under `prat serve`; unset, the job does not run.
    sync_seconds: float | None = Field(default=None, gt=0)
    link: list[HubLink] = Field(default_factory=list)


class Settings(BaseSettings):
    """Installation-wide settings. Project-level settings live in each repo."""

    model_config = SettingsConfigDict(
        env_prefix="PRAT_",
        extra="forbid",
        validate_default=True,
    )

    home: Path = Field(default_factory=resolve_home)
    database_url: str | None = None
    # Where PRAT keeps its records (see prat.dolt.store): "auto" keeps whatever this
    # home already uses and picks Dolt for a fresh home when Dolt is installed.
    store: Literal["auto", "sqlite", "dolt"] = "auto"
    # The dolt binary; default: dolt on the PATH.
    dolt_path: Path | None = None
    max_concurrent_runs: int = Field(default=6, ge=1, le=64)
    # Ceilings: under them the governor (prat.governor) holds a card back while starting it
    # would hurt (its parts not landed, rate limits, a full review queue, low memory, two cards
    # changing the same files) and says why.
    max_concurrent_per_project: int = Field(default=5, ge=1, le=64)
    # No new work while this many cards wait for review; unset = no limit.
    max_review_queue: int | None = Field(default=None, ge=1)
    # Free memory the governor keeps in reserve before starting another card.
    memory_reserve_mb: int | None = Field(default=1024, ge=0)
    # Hold new work once the service reports this share of a rate limit used; unset = only a
    # refusal holds it.
    pressure_hold: float | None = Field(default=0.95, gt=0, le=1)
    governor_poll_seconds: float = Field(default=5.0, gt=0)
    # An approved epic is built by a swarm (prat.swarm): its parts run at once on the epic's own
    # branch, each merged in as soon as its gates and reviewer pass, and the whole feature comes
    # to review once. Off: each part comes to review and lands on its own, as a card.
    swarm_epics: bool = True
    # The model that splits an epic; unset, the builder's model (faster than the planner's).
    epic_split_model: str | None = None
    # A part's card carries the whole epic for its builder to read, and the planner only says
    # which piece is whose, instead of writing every part out in full before any can start.
    epic_parts_by_reference: bool = True
    # A separate read-only planning session before the builder of a high-complexity card. Off:
    # the builder writes its plan as it starts, in the same session, so the code is read once.
    plan_pass: bool = False
    # Builders racing on each card (prat.engine.race): the first to finish with a change is
    # kept. 1 turns racing off.
    race_builders: int = Field(default=2, ge=1, le=4)
    # The reviewer starts while the gates run; its verdict counts only if they all pass.
    review_during_gates: bool = True
    # With it, the reviewer starts when a builder runs the tests, on a snapshot of its work
    # (prat.engine.speculative); the verdict counts only for that same code.
    speculative_review: bool = True
    # PRAT runs the gates on a builder's work as it ends its turn; a failure goes back to it
    # in the same session, up to finish_check_rounds times, instead of failing the run.
    finish_checks: bool = True
    finish_check_rounds: int = Field(default=2, ge=0, le=5)
    # With it, PRAT's gates also start on that snapshot, in a worktree of their own; their
    # result counts only if the work handed over is that same code and every gate passed.
    speculative_gates: bool = True
    # Extended thinking for builders, where the project's crew allows it.
    builder_thinking: bool = True
    # A card that changes interface code has its pages opened and measured as its builder
    # ends its turn, in a project whose file says where they are (prat.engine.screencheck).
    screen_checks: bool = True
    # The published standards (prat.standards) in the instructions of builders of interface
    # cards and as questions for their reviewers. Off: a builder builds its card, and standards
    # are held to by evaluations a person runs (prat.evaluate), not carried by every builder.
    design_standards: bool = False
    # What sends a card back to its builder without a person. "evidence": a reviewer's
    # rejection counts only with a command that fails on the work; without one the card goes
    # to a person with the reviewer's objections. "any": every rejection sends it back.
    rejections: Literal["evidence", "second", "any"] = "second"
    # How many of a reviewer's commands PRAT runs to back a rejection, and how long each may take.
    evidence_commands: int = Field(default=3, ge=1, le=10)
    evidence_timeout_seconds: float = Field(default=180.0, gt=0, le=3600)
    # Tests written from the card alone, by a session that never sees the builder's work, and
    # run on that work when it is handed over (prat.engine.heldout). "high": for cards of high
    # complexity; "all": for every change card; "off": never.
    held_out_tests: Literal["off", "high", "all"] = "off"
    # Fail first (prat.engine.repro): for a card that reports a bug, the builder is told to
    # write a test that reproduces it first, and as it finishes PRAT runs its tests on the code
    # as it was before the fix and hands the work back once when none of them fails there.
    # "bugs": cards that read as bug reports; "off": never.
    fail_first: Literal["off", "bugs"] = "off"
    # Fact packs (prat.packs): "backlog" researches waiting cards while nothing is being built
    # and gives a builder the pack that still holds; "off" neither builds nor uses them.
    fact_packs: Literal["backlog", "off"] = "backlog"
    # The most one card's research and its check may cost together.
    fact_pack_budget_usd: float = Field(default=2.0, gt=0)
    # The coach (prat.coach) reads every run, keeps rules for the next builder from the slips
    # that repeat, and watches a project as closely as its record calls for.
    coach: Literal["on", "off"] = "on"
    # The files a card names, read for its builder before it starts (prat.engine.context_pack),
    # up to this many characters; 0 turns it off.
    context_pack_chars: int = Field(default=40_000, ge=0)
    # Ceiling for every project and card. A project file cannot raise it.
    max_autonomy: Autonomy = Autonomy.MEDIUM
    default_budget_usd: float = Field(default=5.0, gt=0)
    gate_timeout_seconds: float = Field(default=900.0, gt=0)
    # Verify also runs the gates (all but "setup") on a clean checkout of the commit: only the
    # files in git, nothing a setup step made, the way a CI job sees the code. A project's
    # [verify] clean overrides this.
    clean_checks: bool = False
    journal_payload_limit: int = Field(default=4000, ge=200)
    # A run whose heartbeat is older than this is considered abandoned.
    stale_run_seconds: float = Field(default=60.0, ge=0)
    heartbeat_seconds: float = Field(default=2.0, gt=0)
    git_author_name: str = "PRAT agent"
    git_author_email: str = "agent@prat.invalid"
    # Projects added from a repository link are cloned here (default: ~/prat-projects), each
    # next to its agent clone.
    # New projects (prat.newproject). The house stack: what new applications are built with, in
    # plain words the architect follows unless an idea truly needs something else.
    new_project_stack: str = ""
    # Before the architect drafts a new project, the researcher searches the web for libraries and
    # prior art for its hard parts (prat.newproject; about $1 a proposal).
    new_project_research: bool = True
    # A project whose own skills (design, animation, ...) every new project starts with, for
    # example "web-app-template". Empty: new projects start with PRAT's library only.
    new_project_skills_from: str = ""
    # How an approved new project is built: "single" files one card that one agent builds start to
    # finish, every milestone in one session (fast, nothing handed between agents); "milestones"
    # files a card per milestone. new_project_build_budget_usd is that one card's budget.
    new_project_build: Literal["single", "milestones"] = "single"
    new_project_build_budget_usd: float = Field(default=40.0, gt=0)
    # A command run in a new project's repository after its first commit to make and link its
    # remote, with {slug}, {name} and {path} filled in, for example
    # ["gh", "repo", "create", "you/{slug}", "--private", "--source", ".", "--push"].
    # Unset: the repository stays local to this machine.
    new_project_remote: list[str] | None = None
    projects_dir: Path | None = None
    # A Doltgres server (Postgres protocol) PRAT may create project databases on, for example
    # postgresql+psycopg://postgres:...@127.0.0.1:5480/postgres. The setup agent is offered a
    # database there, which branches per card. Never printed.
    project_database_url: SecretStr | None = None
    # A plain PostgreSQL server for projects whose application Doltgres cannot run: when a setup
    # card's checks fail on Doltgres and pass here, the project moves to it (a copy per card
    # instead of a branch). Never printed.
    fallback_database_url: SecretStr | None = None
    # A Dolt sql-server (MySQL protocol) for projects whose application runs on MySQL, for
    # example mysql+pymysql://root:...@127.0.0.1:3340/. Branches per card like Doltgres.
    # Never printed.
    project_mysql_url: SecretStr | None = None
    # Agent runtime ------------------------------------------------------------
    auth_mode: AuthMode = AuthMode.API_KEY
    # Prefer the ANTHROPIC_API_KEY environment variable; this setting exists for
    # services that cannot set one. It is never printed or written to the database.
    anthropic_api_key: SecretStr | None = None
    # Claude Code executable. Default: the one bundled with claude-agent-sdk.
    claude_cli_path: Path | None = None
    # Sandbox (prat.sandbox): "off" runs a project's commands on this machine; "docker" runs a
    # card's shell commands, gates, setup checks and environments in containers with no
    # network and no credentials (macOS and Linux).
    sandbox: Literal["off", "docker"] = "off"
    sandbox_image: str = "prat-sandbox:1"
    docker_path: str = "docker"
    # Limits for each container.
    sandbox_memory: str = Field(default="4g", pattern=r"^\d+[bkmg]?$")
    sandbox_cpus: float = Field(default=2.0, gt=0, le=256)
    # Hosts a card's containers may reach over HTTPS through the sandbox's egress proxy, such as
    # package registries, so setup can install dependencies; every other address stays
    # unreachable. A host matches an entry equal to it or ending in "." plus it. Empty: none.
    sandbox_egress: list[EgressHost] = Field(default_factory=list, max_length=50)
    # A project's own sandbox image (prat.sandbox.images): whether PRAT builds a project's
    # .prat/sandbox/Dockerfile, the base images such a file may start from, and how long a build
    # may take. "ecosystems" lets a project open its package registries ([sandbox] ecosystems)
    # in addition to sandbox_egress; "none" keeps sandbox_egress as the only list.
    sandbox_project_images: bool = True
    sandbox_base_images: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=lambda: list(DEFAULT_BASE_IMAGES), max_length=200
    )
    sandbox_build_timeout_seconds: int = Field(default=1800, ge=60, le=4 * 3600)
    sandbox_project_egress: Literal["none", "ecosystems"] = "ecosystems"
    # With the sandbox on, agents may install and fetch packages (npm install, pip install, npm
    # pack) at medium autonomy: the containers reach only the package registries. Off: installs
    # need high autonomy, as without the sandbox.
    sandbox_package_installs: bool = True
    # Role to model overrides, e.g. {builder = "claude-haiku-5-5"}.
    models: dict[str, str] = Field(default_factory=dict)
    # Role to effort overrides, e.g. {builder = "low"}: how hard a role's model works per step.
    # Builders work at low effort unless told otherwise: on well-specified cards it was the
    # fastest setting measured, with nothing lost in what the work passed.
    # The setup agent (a project's first version, start to finish) is a builder too.
    efforts: dict[str, str] = Field(default_factory=lambda: {"builder": "low", "setup": "low"})
    # Role to effort for a card's second and later runs: work that came back from its checks
    # or its reviewer is done again with more thought, so the cost of high effort is paid only
    # where low effort was not enough. A setup card's later runs usually continue a long build
    # (stopped, or sent back for a few fixes), so they stay low. Empty: the role's own effort.
    retry_efforts: dict[str, str] = Field(
        default_factory=lambda: {"builder": "high", "setup": "low"}
    )
    # How long an agent's ask_supervisor question waits for an answer before it carries on.
    question_wait_seconds: float = Field(default=600.0, ge=0)
    # How many times PRAT itself sends a card back and runs it again (its final checks failed,
    # or its reviewer asked for changes) before the card waits for a person. 0 (the default):
    # never; an unattended runner (PRAT Cloud) sets 2.
    auto_reworks: int = Field(default=0, ge=0, le=10)
    # An agent error that is not the account's (an API outage, a rate limit, an SDK crash) is
    # retried in the same session after each of these pauses, in seconds; empty: never retried.
    agent_error_retry_seconds: list[float] = Field(default_factory=lambda: [30.0, 120.0])
    # Loop detector: the same tool on the same target this many times within
    # the last ``loop_window`` calls is denied.
    loop_threshold: int = Field(default=5, ge=2, le=100)
    loop_window: int = Field(default=8, ge=2, le=200)
    # Lessons (prat.lessons): when a card reaches review, a short lesson for the engineer on
    # what was built and why. "review" writes it then, in the background; "off" only on request.
    lessons: Literal["review", "off"] = "review"
    # Alerts (prat.alerts): a URL each new alert is POSTed to as plain text (an ntfy topic
    # reaches a phone); a review waiting this many hours; an agent quiet this many minutes.
    alert_webhook: str | None = None
    alert_review_hours: float | None = Field(default=4.0, gt=0)
    alert_silent_minutes: float | None = Field(default=15.0, gt=0)
    # Other PRAT installations mission control shows on its deck, each
    # {name = "mac", url = "https://...", token = "..."} (the token from their access-token file).
    remotes: list[dict[str, str]] = Field(default_factory=list)
    # The crew's social hour (prat.social), after the night's dream: how many agents meet and
    # how many times each speaks. social_size = 0 turns it off.
    social_size: int = Field(default=5, ge=0, le=12)
    social_rounds: int = Field(default=3, ge=1, le=8)
    # What the crew calls the person they work for (when they say hello at the social hour).
    person_name: str | None = None
    # Each agent's work opens with its own story and the world it works in (prat.continuity):
    # "all", "off", or "half" (a fixed half of the agents, to measure whether it helps).
    continuity: Literal["all", "half", "off"] = "all"
    # With "half": the agents (keys: python, laravel, critic, ...) that get it; unset, a fixed
    # half by name.
    continuity_with: list[str] = Field(default_factory=list)
    # Optional link to a PRAT Hub (prat.hub); off by default.
    hub: HubSettings = Field(default_factory=HubSettings)
    # Web UI ---------------------------------------------------------------------
    # Loopback only by default. A non-loopback address also needs web_allow_remote.
    web_host: str = "127.0.0.1"
    web_port: int = Field(default=18300, ge=1, le=65535)
    web_allow_remote: bool = False
    # The address people type in the browser when it differs from host:port (for
    # example behind a reverse proxy). Origin and Host checks accept it.
    web_public_url: str | None = None
    web_session_hours: float = Field(default=12.0, gt=0, le=24 * 30)
    # Server-sent event streams end after this long; browsers reconnect by themselves.
    web_stream_seconds: float = Field(default=300.0, gt=0)
    web_poll_seconds: float = Field(default=0.5, gt=0, le=10)
    # The client (slug) the pages open on until someone picks another; unset shows all.
    default_client: str | None = None

    @field_validator("home", mode="after")
    @classmethod
    def _absolute_home(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @field_validator("models", mode="after")
    @classmethod
    def _known_roles(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_role_map(value)

    @model_validator(mode="after")
    def _loop_window_fits(self) -> Settings:
        if self.loop_window < self.loop_threshold:
            raise ValueError("loop_window must be at least loop_threshold")
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            _InstallationEnv(settings_cls),
            TomlConfigSettingsSource(settings_cls),
        )

    # Derived locations -------------------------------------------------

    @property
    def config_file(self) -> Path:
        return self.home / CONFIG_FILE_NAME

    @property
    def sqlite_path(self) -> Path:
        return self.home / DB_FILE_NAME

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.sqlite_path.as_posix()}"

    @property
    def worktrees_dir(self) -> Path:
        return self.home / "worktrees"

    @property
    def journal_dir(self) -> Path:
        return self.home / "journal"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    def run_dir(self, run_id: int) -> Path:
        return self.runs_dir / f"run-{run_id}"

    @property
    def access_token_file(self) -> Path:
        """The web UI access token. Created by ``prat init``, owner-only where possible."""
        return self.home / "access-token"

    def ensure_dirs(self) -> None:
        for path in (self.home, self.worktrees_dir, self.journal_dir, self.runs_dir):
            path.mkdir(parents=True, exist_ok=True)


def load_settings(home: str | os.PathLike[str] | None = None, **overrides: Any) -> Settings:
    """Load settings for the given home, reading ``config.toml`` if present."""
    home_path = resolve_home(home)
    toml_file = home_path / CONFIG_FILE_NAME

    class _FileSettings(Settings):
        model_config = SettingsConfigDict(toml_file=toml_file)

    return _FileSettings(home=home_path, **overrides)


DEFAULT_CONFIG_TOML = """\
# PRAT installation settings. Environment variables prefixed PRAT_ override these.
# Store: "auto" (Dolt when installed, for a fresh home; otherwise what the home has),
# "dolt" (PRAT runs its own Dolt server under this home) or "sqlite".
# store = "auto"
# dolt_path = "/usr/local/bin/dolt"
# PRAT's own records; set here only (PRAT_DATABASE_URL is a project's database, not PRAT's).
# database_url = "postgresql+psycopg://PRAT@localhost/PRAT"
max_concurrent_runs = 3
max_concurrent_per_project = 1
# Ceiling for every project and card: read_only, low, medium or high.
max_autonomy = "medium"
default_budget_usd = 5.0
gate_timeout_seconds = 900
# Also run the gates on a clean checkout (committed files only, no setup), as CI does.
# clean_checks = false

# Claude runtime authentication: "api_key" (default; reads ANTHROPIC_API_KEY) or
# "claude_login" (personal use only: your own Claude Code login on your own
# plan; PRAT never touches the credentials). See the README before changing it.
auth_mode = "api_key"

# Sandbox: "docker" runs a card's commands, gates and environments in containers with no
# network and no credentials (macOS and Linux; build the image with `prat sandbox build`).
# sandbox = "off"
# sandbox_image = "prat-sandbox:1"
# A project that needs other runtimes keeps .prat/sandbox/Dockerfile; PRAT builds and checks it.
# sandbox_project_images = true
# sandbox_build_timeout_seconds = 1800

# Web UI (prat serve). Loopback only unless web_allow_remote is true; put TLS in front then.
# web_host = "127.0.0.1"
# web_port = 18300
# web_allow_remote = false
# web_public_url = "https://prat.example.org"
# web_session_hours = 12
# The client the pages open on (see prat client); without it they show every client.
# default_client = "acme"

# Fact packs: "backlog" researches waiting cards while nothing is being built and gives the
# builder what still holds; "off" neither builds nor uses them.
# fact_packs = "backlog"
# fact_pack_budget_usd = 2.0
# The coach reads every run and gives the next builder the rules repeated slips earned.
# coach = "on"

# Screens: a card that changes interface code has its pages opened and measured, in a project
# whose file has a [screens] table, and only what the card itself broke goes back to its builder.
# screen_checks = true
# Put the published standards in every interface builder's instructions and its reviewer's
# questions as well. Off by default: standards are held to by `prat evaluate`, on request.
# design_standards = false
# What sends a rejected card back to its builder without a person: "second" (a first rejection
# on the reviewer's word, a later one only with a command that fails on the work), "evidence"
# (always with one) or "any".
# rejections = "second"
# Tests written from the card alone and run on the work: "off", "high" (high-complexity
# cards) or "all".
# held_out_tests = "off"

# Link to a PRAT Hub (see docs/GUIDE.md). Off by default; only projects listed below take part.
# [hub]
# url = "https://hub.example.org"
# token_file = "/home/you/.prat/hub-token"   # owner-only file holding the bearer token
# enabled = false
# sync_seconds = 60                          # `prat serve` syncs this often; unset: it does not
# [[hub.link]]
# project = "acme-api"
# workspace = "acme"
# hub_project = "api"
# auto_ready = false

# Model per role. Defaults: builder and critic Sonnet, planner Opus, helpers Haiku.
# [models]
# builder = "claude-sonnet-5-5"
# critic = "claude-sonnet-5-5"

# Effort per role ("low" to "max"). Default: builders at low, every other role at its own.
# [efforts]
# builder = "low"

# Effort for a card's second and later runs: work sent back is done again with more thought.
# [retry_efforts]
# builder = "high"
"""
