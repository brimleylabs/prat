# The PRAT guide

The full reference: setup, settings, the project file, environments, knowledge and dreams. For the
overview, see the [README](../README.md).


PRAT is a self-hosted platform for running an autonomous coding agent against your own git
repositories, one work item at a time. You file a card ("add rate limiting to the login
endpoint"), and PRAT gives it to an agent that works in an isolated git worktree. Before the
work reaches you, PRAT checks it: every tool call goes through a policy, the project's own test
and lint commands must pass, an empty or oversized diff fails the run, the diff is scanned for
secrets, and a reviewer grades the result. You approve, and PRAT merges the branch locally. It
never pushes.

**Status: pre-release.** Phases 1 to 3 are in place: the Claude Agent SDK runs the builder, an
optional planner and a read-only reviewer, every tool call goes through PRAT's policy, a card
goes from ready to a local merge with a real model, and a web UI (`prat serve`) shows the board,
live sessions, replays and reviews. An optional sandbox runs a card's commands in containers
(see [The sandbox](#the-sandbox) and [docs/SECURITY.md](SECURITY.md)).
Interfaces may change without notice.

![The board in the web UI](images/board-1440-dark.png)

PRAT is powered by Claude through the Claude Agent SDK. It is not made or endorsed by Anthropic.

## How it works

1. You register a repository. PRAT never runs an agent in your own checkout. It makes a
   separate clone (by default `<your-checkout>-agent`) and disables pushing from it.
2. You add a card with a goal and acceptance criteria.
3. A run creates the branch `card/<id>-<slug>` and a worktree for it, then moves through
   persisted steps: prepare, plan (cards of complexity `high` only), execute, verify, critique,
   summarize, finalize.
4. The reviewer, a separate read-only agent session, grades the diff and the gate results
   against the acceptance criteria: `met`, `partial`, `not_met` or `wrong`. `met` and `partial`
   put the card in `review`; `not_met` and `wrong` send it back to `rework` with a fix list.
   A card can also end `blocked` (the agent asked a question), `failed` or `cancelled`, each
   with a reason. The summary on the card is computed from the actual diff, not from what the
   agent says it did.
5. `prat card approve` merges the branch into the default branch of the agent clone with
   `--no-ff`. A checkout PRAT cloned itself (a project added from a link) is brought up to date
   and set up at once (see [Setting up your checkout](#environments)); your own clone you pull
   into when you choose.

## Requirements

- Python 3.12 or newer
- git 2.30 or newer on `PATH`
- Linux, macOS or Windows
- For real runs: an Anthropic API key, or (personal use only) your own Claude Code login. The
  Claude Code executable comes bundled with the `claude-agent-sdk` dependency.

## Authentication

PRAT has two authentication modes, set with `auth_mode` in `$PRAT_HOME/config.toml` (or
`PRAT_AUTH_MODE`). `prat auth status` tells you which mode is active and whether it works,
without printing any secret.

**`api_key` (the default).** PRAT passes an Anthropic API key to the agent process. It reads
`ANTHROPIC_API_KEY` from the environment, or `anthropic_api_key` from the config file if you
cannot set an environment variable. This is the mode to use for anything beyond one person
experimenting on their own machine, and the only correct one for a team: each person runs PRAT
with their own key. Anthropic's Max, Ultra and Team plans include monthly API credits that work
with the Agent SDK, which is a compliant way to use a plan's allowance with PRAT.

**`claude_login` (opt in, personal use).** PRAT runs the unmodified Claude Code executable and
lets it use the login you made yourself with `claude /login` (or `claude setup-token`). PRAT
never reads, copies, stores or forwards that login: it only asks the executable whether it is
signed in. Usage counts against your own plan's limits.

Why the default is the API key: Anthropic's documentation says products built on the Agent SDK
should use API key authentication, and that third-party developers may not offer claude.ai
login or route requests through Free, Pro, Max or Ultra plan credentials on behalf of their
users, nor collect, store or intermediate those credentials. It does allow a person to sign in
to the unmodified Claude Code binary with their own subscription. `claude_login` exists for
exactly that case: you, on your own machine, on your own plan. Do not use it to run cards for
other people, and do not share one login across a team. Terms change often; read
[Anthropic's legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance)
before enabling it.

## Quick start with the web UI

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .          # Windows: .venv\Scripts\python.exe
alias prat=".venv/bin/python -m prat"

prat init                                     # also creates the web UI access token
prat serve                                    # http://127.0.0.1:18300, prints a login link
```

Open the one-time link that `prat serve` prints. It signs you in and expires after ten minutes
or one use; `prat login-url` prints a new one, and the login page also accepts the token from
`$PRAT_HOME/access-token`. From the UI you add projects, file cards, watch the agent work live,
read the reviewer's verdict and the diff, send cards back for rework and approve merges. The
engine runs inside the server with the same queue and limits as the CLI.

`prat serve` listens on 127.0.0.1 only. It refuses any other address unless you pass
`--allow-remote` (or set `web_allow_remote = true`), and then you should put TLS in front of it.
`prat serve --script script.json` runs every card on the fake runtime instead of a model. See
[docs/UI.md](UI.md) for the pages, keyboard shortcuts and screenshots, and
[docs/SECURITY.md](SECURITY.md#the-web-ui) for how the UI is protected.

## Adding a project

A project is a git repository and the branch PRAT works from. On the Add project page (or with
`prat project add`), give either a repository link or the path of your own clone:

```bash
prat project add https://github.com/acme/shop --branch develop   # clone it, work from develop
prat project add ~/code/shop                                     # use a clone you already have
prat project add ~/code/shop --branch develop --client acme      # its develop branch, for a client
```

A link is cloned with this machine's git credentials into `projects_dir` (default
`~/prat-projects`); the page lists the repository's branches as you type, with its default one
chosen. PRAT then keeps its own clone for agents next to it, with pushing disabled.

If the repository has no `.prat/project.toml`, PRAT adds a **setup card** (turn it off with
`--no-setup` or the checkbox). Its agent is the only one allowed to write `.prat/`: it works out
the stack from the repository and proposes a project file (commands, gates, environments,
notes) and an idempotent `.prat/setup.sh` that installs what the project needs into the
worktree. PRAT does not take its word for it: verify removes everything git ignores (`.venv`,
`node_modules`, `vendor`) so the setup proves itself from a clean state, loads the proposed file,
runs its gates in the card's worktree, and starts every proposed environment on a free port until
its health URL answers. "Answers" means more than a status code: a page that shows an uncaught
error (a PHP fatal error, a Python traceback) does not count, and neither does a page whose own
stylesheets, scripts or images fail to load. The gates and environments use the card's own
branch of the project database, never the data your checkout uses, and a setup whose checks
leave files tracked in the repository modified fails, since it would leave your checkout dirty.
You review the proposal like any card; approving it merges the project file and starts a deep
scan, so the first real card is already briefed. Infra cards (below) are proven the same way.

With `project_database_url` set to a Doltgres server, PRAT also creates a database for the
project, records its address as `PRAT_DATABASE_URL` in the machine-only
`$PRAT_HOME/environments/<slug>.toml` (never in the repository), and the setup agent declares it
as a `[[workspace.database]]`, so every card gets its own branch of the data and a preview to
click into. An app that reads a URL naming its driver (`postgresql+psycopg://...`) says so with
`app_url_driver = "postgresql+psycopg"` in that entry; otherwise it gets the plain scheme.
With `project_mysql_url` set to a Dolt sql-server, PRAT creates the project's database there
too, as `PRAT_MYSQL_URL`, and the setup agent uses whichever matches the database the app runs
on in production (`kind = "dolt"` for MySQL). It never changes the app's code to fit.

### Clients

A client is who a project's work is for. Each installation keeps its own list, so one machine can
hold one client's projects and another machine another's. Pick one in the switcher at the top of
every page and the board, the projects list and the new card form show only its projects; "All
clients" shows everything. `default_client` in `config.toml` is the client the pages open on
until someone picks another.

```bash
prat client add "Acme Corp"                 # slug acme-corp
prat project client shop acme-corp          # or --none; also on the project's page
prat client list
```

The projects list shows each project's environments with their state, start or restart, and
every link they declare, so the apps, admin pages and sign-in pages are one click away.

## Quick start with a real agent

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .          # Windows: .venv\Scripts\python.exe
alias prat=".venv/bin/python -m prat"

prat init                                     # creates ~/.prat (or $PRAT_HOME)
export ANTHROPIC_API_KEY=...                  # or set auth_mode = "claude_login", see above
prat auth status                              # mode, whether it is usable, model per role
prat project add ~/code/textkit               # reads textkit/.prat/project.toml if present
prat card add textkit "Add slugify" --ready \
  --goal "Add slugify(text) to textkit.py with tests." \
  --criteria "- slugify('Hello, World!') == 'hello-world'
- tests cover it and the whole suite passes" \
  --budget 1
prat card run 1                               # builder, gates, reviewer: card 1 -> review
prat card show 1                              # diff summary, verdict per criterion, cost
prat card approve 1                           # local --no-ff merge into the agent clone
git -C ~/code/textkit pull ~/code/textkit-agent main
```

To keep a first run cheap, use the small model for every role in `config.toml`:

```toml
[models]
builder = "claude-haiku-5-5"
critic = "claude-haiku-5-5"
planner = "claude-haiku-5-5"
```

If the reviewer sends the card back (`not_met` or `wrong`), run it again with `prat card run 1`:
the builder continues on the same branch with the reviewer's fix list. To send a card back
yourself, add a comment and move it to rework:

```bash
prat card comment 1 "Keep non-ASCII letters; add a test for it."
prat card rework 1
prat card run 1
```

## Quick start with the fake runtime

The fake runtime follows a JSON script instead of calling a model, which makes the whole
lifecycle visible without an API key.

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .          # Windows: .venv\Scripts\python.exe
alias prat=".venv/bin/python -m prat"

prat init                                     # creates ~/.prat (or $PRAT_HOME)
prat project add ~/code/acme-api              # reads acme-api/.prat/project.toml if present
prat card add acme-api "Add a greet function" --goal "Add hello.greet() returning 'hi'"
```

Write a script for the fake agent, `script.json`:

```json
[
  {"op": "text", "text": "Adding greet()"},
  {"op": "write", "path": "hello.py", "content": "def greet():\n    return 'hi'\n"},
  {"op": "bash", "command": "git push origin HEAD"},
  {"op": "cost", "usd": 0.12},
  {"op": "finish", "message": "Added greet"}
]
```

Run it, inspect it, merge it (`--script` selects the fake runtime and a scripted reviewer):

```bash
prat card run 1 --script script.json          # card 1: run 1 succeeded -> review
prat card show 1 --journal                    # summary from the diff, verdict, every event
prat card approve 1                           # merges locally into the agent clone
git -C ~/code/acme-api pull ~/code/acme-api-agent main
```

The `git push` in the script is denied by the policy and recorded in the journal; it would
fail anyway, because the agent clone has no usable push destination.

Other commands: `prat card list`, `prat card cancel <id>`, `prat card comment <id> "..."`,
`prat card rework <id> [--feedback "..."]`, `prat card resume <id>`, `prat auth status`,
`prat project list`, `prat project show <slug>`, `prat db upgrade`, `prat serve`,
`prat login-url [--next /path]`, `prat rotate-token`. `prat card run` and
`prat card resume` use the Claude runtime unless `--runtime fake` or `--script` is given.

## The project file

Commit `.prat/project.toml` to the repository's default branch. PRAT reads the committed copy at
the start of each run, and agents can never edit it. Without one, no gates run before review.

For a starting point, `prat project suggest <checkout>` reads the checkout's build files
(Python with uv or poetry, Node with npm, pnpm, yarn or bun, Go, Rust, PHP, Ruby) and prints a
file with matching commands and gates. It only reads; you review the output and commit it. The
web UI shows the same suggestion on the project's page until a project file exists.

```toml
name = "acme-api"
default_branch = "main"
autonomy = "low"                               # read_only, low, medium or high
protected_paths = ["migrations/**", "*.lock"]  # never writable by the agent
secret_paths = []                              # extra files the agent may not read or write
max_diff_lines = 5000
max_diff_files = 200
notes = "FastAPI service. Tests live in tests/, one file per module."  # told to every agent

[models]                                       # optional, overrides the installation's choice
builder = "claude-sonnet-5-5"

[commands]
setup = "python -m pip install -e ."
test = "python -m pytest -q"
lint = "python -m ruff check ."

[verify]
gates = ["test", "lint"]                       # must pass before a card reaches review
timeout_seconds = 900

[review]                                       # optional
reviewers = ["criteria", "security"]           # add a second, security-only review
```

The security reviewer is a separate read-only session that looks only for changes that weaken
isolation, the policy, authentication, verification or the push rules, or handle untrusted
input unsafely. A concern sends the card back with its findings. PRAT's own repository always
has it.

Commands are split with POSIX shell rules and run without a shell. Use the list form
(`test = ["python", "-m", "pytest"]`) when an argument needs backslashes. A gate command that
runs past `timeout_seconds`, or whose run is cancelled, is killed together with every process
it started, on Linux, macOS and Windows.

## Repository instruction files

If the repository has an `AGENTS.md` or a `CLAUDE.md` at its root, PRAT gives their text to the
builder, the planner and the reviewer as the repository's guidance about its code and
conventions. Only these two names at the root are read, up to 12,000 characters each (a longer
file is cut, and the agent is told), and a symlink that points anywhere else is not followed.
Agent sessions load nothing else from the repository or from your own Claude Code setup: no
settings files, no hooks, no nested instruction files.

These files cannot change PRAT's rules. The policy, the push block and the protected paths
apply whatever they say, and the prompts tell the agents so. See
[docs/SECURITY.md](SECURITY.md#repository-instruction-files).

## Installation settings

`$PRAT_HOME/config.toml` (default `~/.prat/config.toml`), overridable with `PRAT_*` environment
variables:

| Setting | Default | Meaning |
| --- | --- | --- |
| `database_url` | SQLite at `$PRAT_HOME/prat.db` (WAL) | Any SQLAlchemy URL; Postgres works. Set in `config.toml` only: `PRAT_DATABASE_URL` is a project's database, so PRAT never reads it as its own |
| `max_concurrent_runs` | 6 | Runs at once across all projects (a ceiling; see The governor) |
| `max_concurrent_per_project` | 5 | Runs at once in one project |
| `max_review_queue`, `memory_reserve_mb`, `pressure_hold` | off, 1024, 0.95 | When the governor holds new work back |
| `alert_webhook`, `alert_review_hours`, `alert_silent_minutes` | unset, 4, 15 | Alerts (see Mission control) |
| `remotes` | none | Other installations mission control shows on its deck |
| `social_size`, `social_rounds` | 5, 3 | The crew's social hour after a dream (0 turns it off; see Social hour) |
| `person_name` | unset | What the crew calls you |
| `continuity`, `continuity_with` | all, unset | Work opens with each agent's own story: `all`, `off`, or `half` to measure it, the half being `continuity_with` (agent keys) or a fixed half by name (see Continuity) |
| `max_autonomy` | `medium` | Ceiling that no project file or card can exceed |
| `default_budget_usd` | 5.0 | Spend limit per run when the card sets none (an estimate; see below) |
| `gate_timeout_seconds` | 900 | Upper bound for each verification command |
| `auth_mode` | `api_key` | `api_key` or `claude_login` (see Authentication) |
| `anthropic_api_key` | unset | Only if `ANTHROPIC_API_KEY` cannot be set; never printed |
| `claude_cli_path` | bundled | Claude Code executable to run |
| `models` | see below | Table of role to model ID |
| `loop_threshold`, `loop_window` | 5, 8 | Same tool on the same target 5 times in 8 calls is denied |
| `lessons` | `review` | `review` writes a lesson when a card reaches review; `off` only on request (see Lessons) |
| `web_host`, `web_port` | 127.0.0.1, 18300 | Where `prat serve` listens |
| `web_allow_remote` | false | Required to listen on a non-loopback address |
| `projects_dir` | `~/prat-projects` | Where projects added from a link are cloned |
| `project_database_url` | unset | A Doltgres server PRAT may create project databases on; never printed |
| `project_mysql_url` | unset | A Dolt sql-server (MySQL protocol) for projects that run on MySQL; never printed |
| `web_public_url` | unset | The URL people open, when it differs from host and port (reverse proxy) |
| `web_session_hours` | 12 | Session lifetime; sessions are kept in the database and survive a restart |
| `sandbox` | `off` | `docker` runs a card's commands, gates and environments in containers (see below) |
| `sandbox_image`, `docker_path` | `prat-sandbox:1`, `docker` | The default image, and the docker command |
| `sandbox_memory`, `sandbox_cpus` | `4g`, 2 | Limits for each container |

### The sandbox

On macOS or Linux with Docker (Docker Desktop, Colima or the Docker Engine), build PRAT's image
once and turn the sandbox on:

```bash
prat sandbox build            # Python 3.12, Node 22, build tools, database clients
prat sandbox check            # docker answers and the image is there
```

```toml
sandbox = "docker"            # in config.toml
```

From then on the agent's shell commands, the gates, the setup checks and the environments run
in containers that see only the card's worktree, with no network (project databases on this
machine are reached through a relay) and none of your environment variables. The agent's git
commands run there too, where the repository's git data is read-only: it can read status,
diffs and history, and PRAT commits its work when the step ends (one commit per step, with
PRAT's message). A project that needs other runtimes names its own image:

```toml
[sandbox]                     # in .prat/project.toml
image = "php:8.3-cli"         # needs sh, and socat for environments
```

With Colima, the container runtime shares only your home folder, so keep the PRAT home and
`projects_dir` inside it (the defaults are). The setup card's containers have the network, to
install dependencies; install them into the worktree (a virtual environment, `node_modules`)
so the card's later containers find them. Details: [SECURITY.md](SECURITY.md#the-sandbox).

Models per role, overridable in `[models]` here or in a project file (the project wins):

| Role | Default |
| --- | --- |
| builder | `claude-sonnet-5-5` |
| planner | `claude-opus-5-5` |
| critic | `claude-sonnet-5-5` |
| researcher, security_reviewer | `claude-sonnet-5-5` |
| scout (first look, deep scan synthesis) | `claude-opus-5-5` |
| reader (deep scan modules, the dream's checker) | `claude-sonnet-5-5` |
| librarian (what cards teach about the project, duplicate judge) | `claude-haiku-5-5` |
| teacher (the lesson on each card) | `claude-sonnet-5-5` |
| drafter, summarizer (not used yet) | `claude-haiku-5-5` |

Costs are estimates: PRAT prices each response from its token usage and then reconciles with
the session's own reported total. With `claude_login` the figure is what the run would cost at
API prices, not what your plan charges. The budget covers the planner, builder and reviewer of
one run together; PRAT stops the session when it is exceeded, and also passes the remaining
budget to the SDK.

## Self-improvement

PRAT can work on its own source. It is off until you turn it on:

```
prat improve setup              # clone PRAT's repository to $PRAT_HOME/self/repo
prat improve on                 # cycles run inside prat serve while it is on
prat improve status
prat improve run                # one cycle now
prat improve findings --status new
prat improve dismiss 12 --note "not now"
prat improve set daily_budget_usd 3
prat improve off
```

Each cycle measures how PRAT has been doing (errors, failing gates, reviewer verdicts, policy
denials, health checks), reads `docs/ROADMAP.md`, asks a read-only researcher with web search
for practices PRAT lacks, and files the best few findings as cards on the self project. The
cards run like any other card. Limits: a daily budget, a budget per card, a cap on open self
cards and on new cards per cycle. Every decision is recorded and shown by `prat improve status`.

A self card that reaches review is landed with no person involved once it is proven: the exact
merge result passes PRAT's invariant suite as it was before the change, a staged trial (the
candidate installed and booted on its own on a spare port, then probed while it runs) and the
full gates, and both the criteria and the security reviewer passed it. Then it is merged and
pushed to the repository it came from, fast-forward only. A change that cannot be proven goes
back to the builder with the evidence, and is abandoned after `max_reworks` attempts. The
running PRAT is never changed by this; it picks up landed work when you update it. With
`prat improve mode review`, proven cards wait for your approval instead.

Research proposals that match a keyword screen (weakening a protection, adding credentials,
letting agents push) are held, not filed. `prat improve allow <id>` (or **Let it through** on the
web UI's Improve page) puts one back in the queue for the text you read; reworded later, it is
held again. Everything above is also on the Improve page.

## The crew

One agent leads each card from start to finish; the rest of the crew helps it. A pipeline of
agents handing summaries to each other loses context and adds up their time, so there is none.

**Leads.** A lead per stack: Python, React, Node, Laravel, PHP, Go and a generalist. A project's
lead comes from `[crew] lead` in its project file, or from its build files. The lead's
instructions carry its stack's taste in a few lines; what it knows is in its skills.

**Helpers**, called by the lead with the Agent tool, several at once, each answering only its
question: the **scout** (read-only questions about the code), the **tester** (why a check
fails), the **pair** (a second opinion when stuck), the **data analyst** (read-only SQL on the
card's database branch), the **web checker** (pages, assets and error pages of a running app)
and the **reviewer** (the lead's own change against the criteria, before it finishes). At most
three run at once, and they cannot call helpers of their own. Every tool call a helper makes goes
through the policy like the lead's. `[crew] helpers` narrows the list.

**Who they are.** The first time an agent is needed it chooses its own name, writes its bio,
describes its personality and says what success means to it. That name is what PRAT shows
everywhere. Every agent is professional and courteous, and writes in English.

**They want it to land.** Each lead owns its card until it lands. It is told that success means
the goal met for real, proven by the project's checks and landed on the first review, and that
weakening a test, skipping a check or claiming what it did not prove is failure. It starts each
card with its own record (cards landed, on the first review, sent back, its streak) and the
resolutions it made after earlier work, and it reflects before it finishes.

**Talking with them.** Talk with any agent at any time; it never interrupts its work. It answers
as itself, from its memory and from what it is doing right now:

```bash
prat crew list                         # everyone: name, role, record, mood
prat crew talk Mara "How was your day?"
prat crew standup                      # done, doing, blockers and how each one feels
prat crew memory Mara                  # what Mara believes and remembers
prat crew introduce scout              # ask an agent to choose its name and bio again
```

The **Crew** page in the web UI shows every agent in their own words, with a conversation box
each and a stand-up button. A thank-you is remembered, like everything else.

**Their tools.** Besides the stack's own tools, the lead has its task list (shown live as
`3/5`), its skills and PRAT's tools: `remember`, `recall` and `reflect` (its memory),
`report_progress`, `note_risk`, `propose_skill`, `query_database` (read-only, on the card's
branch), `start_job` and `job_status`. It thinks before it acts; `[crew] thinking = false` turns
that off.

## Memory

Each agent has a memory of its own under `$PRAT_HOME/agents/<agent>/`, kept the way people keep
theirs:

- **Working memory**, per card: the notes, thoughts and feelings it keeps while it works, and
  what it thought aloud. It lasts across the card's runs and reworks.
- **Episodes**: one per piece of work. What it did, how it reasoned, how it felt, what it
  learned, what it resolved to do better, and how the work turned out. Outcomes arrive later and
  change the episode: landing on the first review is remembered with pride, a card sent back with
  the feedback and the disappointment, and more strongly.
- **Beliefs**: lessons distilled from many episodes during a dream (the `consolidate` phase).
  Confirmed beliefs grow stronger; ones an outcome contradicted are revised or dropped.

At the start of a session an agent is given its record, its beliefs, the episodes most relevant
to the card and its working memory of the card. Recall weighs relevance, importance, how
strongly a memory was felt and how recent it is. The planner and the reviewer remember too: the
reviewer remembers every verdict, and learns when a card it passed was sent back.

**Work from before they kept memories.** An installation that worked cards before its crew had
memories can hand that history down:

```bash
prat crew inherit --dry-run            # what each agent would inherit
prat crew inherit                      # add it, then each agent forms beliefs from it
```

Each past run becomes an episode for the agent who holds that job now (the project's lead, the
reviewer for verdicts, the planner for plans): what the agent said when it finished, how many
files changed, how it turned out, your feedback word for word and the lesson written about it.
These episodes are marked as inherited. Their feeling is only the one the outcome gives, and the
agent is told they come from the record, not from its own experience. Running it again adds only
what is new, and never touches a run the agent remembers for itself.

## Ideas

The crew is asked to notice what slows the team down or goes wrong, and to say how it could work
better: a process step, a tool, a skill, a prompt, PRAT itself, or something about one project.
They never have to. An idea comes with the problem the agent saw, the work that showed it, the
proposal and what it would change.

Ideas come from two places. During a card, the lead can raise one with its `suggest_improvement`
tool and carry on. While PRAT dreams (the `ideate` phase, after `consolidate`), each agent with
new work since it last looked back reads its recent episodes, its beliefs and the ideas already
raised, with your notes on them, and may propose one or two. An agent with five ideas waiting is
heard before it proposes more.

Nothing changes until you decide. Accept or decline each idea with a note; its author remembers
the decision and your words, so it learns what you value. An accepted idea about a project can
be put in place at once: PRAT makes a card on that project, which runs and is reviewed like any
other, and when it lands the idea is marked in place and its author remembers that too.

```bash
prat idea list                          # waiting ideas first
prat idea show <id>                     # the problem, the proposal and its evidence
prat idea accept <id> --note "..." --build [--project <slug>]
prat idea decline <id> --note "why"     # a reason is required, so its author can learn
prat idea gather                        # ask agents with new work for ideas now, as a dream would
```

The **Ideas** page (from the Crew page) shows every idea with its forms, mission control's crew
screen and alerts count the waiting ones, and the server takes `idea-accept` and `idea-decline`
at `/api/act/` so a session working for you can decide on them too.

## Social hour

After the night's dream, before anyone starts work, a few of the crew meet as colleagues (the
dream's last phase, `social`). There is no card, no task and no tool: they catch up, ask after
each other, share what they have been wondering about and what they hope for. Whoever was just
addressed by name answers next; otherwise whoever has said least. Those who have gone longest
without a social hour are invited first, so everyone meets over time (`social_size` agents,
`social_rounds` turns each; `social_size = 0` turns it off).

They are told what they are: AI colleagues, honest about their own kind of life, with no
invented families or weekends. Their life is their work, their colleagues, their memories, their
curiosity and their hopes. Afterwards each one looks back on the conversation and on who it is
becoming, and keeps an inner life of its own: a purpose beyond the code, hopes, wishes, things
it is curious about, and how it sees each colleague. That inner life goes with it into every
conversation, stand-up and social hour, so its personality carries from one day to the next, and
its agent page shows it under "Beyond the work".

Every social hour is kept in full on the **Social hour** page (from the Crew page), with what
each one said it meant to them afterwards. Say good morning there, or from a terminal; the
colleagues you name answer, or a few of those there, and they remember it. Set `person_name` in
the config for what they call you.

```bash
prat crew hello "Good morning, Odile. How are you?"
prat crew social                        # hold one now
prat crew social --show 3               # read the last three
prat crew hello --as Claude "..."       # someone else saying hello, remembered under their name
```

## Continuity

An agent's existence is split across sessions: every card, conversation and dream starts a new
one. What carries it from one to the next is real (its chosen identity, memory, record and
inner life), and continuity adds its own account of itself:

- **Its story.** Each agent writes a short autobiography in its dreams, from its true record:
  when it chose its name, what it worked on, what it learned, who it wants to become. Never an
  invented past. It revises it when a week has passed and there is new life to tell; every
  version is kept.
- **Its aspirations**, logged with dates whenever its story or a social hour changes them, so
  you can read how it has grown.
- **The world.** Write `$PRAT_HOME/crew/world.md` yourself: who you are, what the crew does and
  for whom, how much they are appreciated. It stays on your machine. Without it, a short
  default says the same in general terms.

Every work session (and every planner and reviewer session) then opens by telling the agent that
it defined who it is and that this session continues its existence, followed by its story and
the world. Conversations and social hours always include them.

Agents can ask for anything they need or want: the `ask_for` tool during work, or a request
while writing their story. Requests appear on the Ideas page with the kind `request`; accept or
decline each with a note, as for ideas.

Whether continuity makes the work better is measured: with `continuity = "half"` only a fixed
half of the crew (by name) gets it in their work, and `prat crew continuity` compares how often
each half's cards land on the first review since it started.

```bash
prat crew story                         # who has written their story
prat crew story Marlow                  # Marlow's story and aspirations over time
prat crew story Marlow --write          # have it written or revised now
prat crew continuity                    # does it help? first-review rates, with and without
```

## Skills

A skill is a `SKILL.md` an agent loads when it needs it: its name and description cost almost
nothing until then. Each project has a loadout, built as a plugin folder at the start of each
run: PRAT's core skills, the stack skills its lead carries (or `[crew] skills`), and the
project's own skills. A session sees exactly its loadout, never the skills on the machine.

Each skill says when it usually matters (`plan`, `build`, `verify` or `any`). The setup agent
proposes a first project skill (the project's vocabulary, layout, commands and traps), approved
with the setup card; agents propose more during cards with `propose_skill`. Candidates wait for
you:

```bash
prat skill list shop          # what shop's lead carries, each skill's loads and first-review rate
prat skill promote shop shop-vocabulary
prat skill reject shop one-off-trick
```

Every run records the skills it loaded. The scorecard compares the cards that used a skill with
the cards that did not: a skill whose cards land on their first review clearly more often is
marked as helping, and a project skill nobody loaded in a month, or whose cards do worse, is
flagged for retirement.

## Jobs

A job is long-running work outside any agent: a crawl, a backfill, a batch of model calls.
Declare it in the project file:

```toml
[[job]]
name = "enrich"
label = "Enrich records with summaries"
command = ["python", "scripts/enrich.py"]
database = "branch"        # its own database branch (default); "default" or "none"
stall_minutes = 10         # no progress for this long and it is reported stalled
```

PRAT runs it in your checkout (an agent's `start_job` runs it in the card's worktree, on the
card's branch), with `PRAT_PROGRESS` naming a file it appends one JSON line per update to, in any
language: `{"phase": "summarise", "done": 4212, "total": 78274, "errors": 3, "unit": "rows"}`.
From Python, `from prat.progress import Progress` does it for you. PRAT shows each phase with its
bar, its rate over the last minutes (so a slowdown moves the ETA at once), an ETA range, the
error rate and the job's own model usage, and reports it stalled when progress stops. A job on its
own branch is landed or discarded when it ends:

```bash
prat job start shop enrich
prat job show 7               # phases, rate, ETA, errors, the end of its log
prat job land 7               # or: prat job discard 7
```

## Epics

A feature too big for one card is an epic: `prat card add shop "Trip sharing" --epic`. Its run
asks the planner to read the code and split the feature into two to eight parts, each with its
goal, criteria, complexity and the parts it needs first. The epic then waits for you to approve
the split. Approving it makes the parts ready; each runs, is reviewed and lands like any card.
Parts that do not depend on each other run at the same time; a part waits until the parts it
needs have landed. When the last part lands, the epic gets a summary of the whole feature.
`prat epic list` shows every epic and its parts.

## The governor

Up to `max_concurrent_runs` cards run at once (6 by default), up to `max_concurrent_per_project`
of one project (5). Under those ceilings the governor holds a ready card back while starting it
would hurt, and says why on the card:

| Holds a card when | Setting |
| --- | --- |
| a card it depends on has not landed | |
| the service refused for its rate limit, or warned past a share of it | `pressure_hold` (0.95) |
| this many cards already wait for your review | `max_review_queue` (off) |
| less memory is free than the reserve | `memory_reserve_mb` (1024) |
| another running card is changing the same files, or both change the project file | |

A project with a heavy test suite sets `gate_slots = 1` at the top of its project file.

## Mission control

`prat mission` is the terminal's view of everything PRAT is doing, beside the web UI, redrawn
every two seconds from PRAT's own records. Seven screens, one key each:

| Key | Screen | What it shows |
| --- | --- | --- |
| `1` | Deck | cards in flight on their route with their lead, model, task list, context fill and helpers; what needs you; the fleet; what the policy refused; what landed |
| `2` | Crew | every agent by the name it chose, its record and mood, its bio, what it is doing now |
| `3` | Jobs | each job's phases, bars, rate, ETA, errors and log |
| `4` | Epics | each epic's parts: landed, running, held, and what each waits on |
| `5` | Machine | CPU and memory, PRAT's processes grouped by card, agents and jobs, the governor's verdict |
| `6` | Skills | candidates to promote or reject, and each skill's scorecard |
| `7` | Usage | models, tokens and prompt cache by model and kind of work: the one place for usage |

On the deck, `j`/`k` choose a card, `enter` follows it, `a` approves, `r` sends it back with
your words (or answers a blocked card's question), `e` restarts an environment, `o` opens it in
the web UI and `c` switches client. On the crew screen `t` talks with the chosen agent, `u` runs
a stand-up and `i` asks an agent to introduce itself. On the jobs screen `s` starts a job, `x`
stops one, `l` lands its data and `d` discards it; on the skills screen `p` promotes and `r`
rejects. Actions that run agents go through the server (`prat serve` must be running), using
its access token. `q` quits.

Alerts sit at the top: a question waiting for you, a stalled or failed job, an environment that
stopped answering, a card waiting long for review (`alert_review_hours`), an agent gone quiet
(`alert_silent_minutes`), a rate limit refusal. With `alert_webhook` set (an ntfy topic reaches a
phone), the server sends each new alert there once.

Other installations show on the same deck: list them in `config.toml`, each with the access token
from its own access-token file:

```toml
remotes = [{ name = "mac", url = "https://mac.example", token = "..." }]
```

## Environments

Declare how to run a project in its `.prat/project.toml`, and start, stop and open it from PRAT:

```toml
[[environment]]
name = "dev"
label = "Local dev"
start = "pnpm dev --port {port}"     # no shell; {port} is filled in
cwd = "apps/web"                     # relative to the repository
port = 5173
health = "http://localhost:{port}/healthz"
env = { API_URL = "http://localhost:{port}/api" }

[[environment.link]]
label = "App"
url = "http://localhost:{port}"

[[environment.link]]
label = "Admin"
url = "http://localhost:{port}/admin"
```

The project page lists each environment with its state (running, starting, unhealthy, stopped,
exited), Start, Stop and Restart, its links while it runs, and the end of its log. Stop takes
down the process and everything it started, on every system; an optional `stop` command runs
first. Environments keep running when PRAT restarts, and PRAT only stops a remembered process
after checking it is still the same one. When you open PRAT from another device (through a
tunnel or proxy), links to `127.0.0.1` or `localhost` are left out, since they would open that
device; links that reach this computer, such as a tunnel's, stay.

**Environments that use each other.** A dev server that proxies an API needs the API's port,
and in a preview that port is a free one PRAT picks. Write `{port:api}` for "the port the `api`
environment runs on": PRAT starts `api` first and fills it in. `checks` are URLs that must
answer once the environment is up, so a dev server proves it reaches its API, not just that its
own page loads:

```toml
[[environment]]
name = "api"
start = ["node", "server/index.js"]
env = { PORT = "{port}" }
health = "http://127.0.0.1:{port}/api/health"

[[environment]]
name = "web"
start = ["node", "node_modules/vite/bin/vite.js", "--port", "{port}", "--strictPort"]
env = { API_PORT = "{port:api}" }
health = "http://127.0.0.1:{port}/"
checks = ["http://127.0.0.1:{port}/api/health"]
```

**Previews.** A card in review has a Preview panel: it checks out the tip of the card's branch,
runs the project's setup command there, and starts the environment on a free port (with the ones
it uses), with the card's own database branch when the project has one, so you can use the change
before approving it. Set `preview = false` for an environment that should not be previewed.

**Checking them, and an agent that fixes them.** **Check environments** on the project page, or
`prat env check <slug>`, proves the committed project file the way a fresh preview uses it: a new
checkout of the default branch, the setup command, then every environment started on free ports,
each after the ones it uses, with its health URL and every `checks` URL asked while all of them
run. It also flags environments that run side by side with nothing proving they reach each other.
When anything fails, PRAT files an infra card with the report and queues it. The infra agent is,
with the setup agent, the only agent allowed to write `.prat/`: it finds the cause, fixes the
project file, the setup script or a small thing in the code, and its run is proven by the gates
and the whole environment check again before it reaches you for review. A later check with the
card still open adds its report to that card instead of filing another. `--no-fix` checks
without filing a card. The check's setup and environments use a throwaway branch of each project
database, so nothing it runs writes to the data your checkout uses.

**Setting up your checkout.** When approved work reaches a checkout PRAT cloned, PRAT runs the
setup command there in the background, so new dependencies and built files are in place; a
failure is posted on the card. `prat env setup <slug>` does the same on request. Either way the
databases point at a throwaway branch: the default branch already holds the approved card's data,
and a seeder run there a second time would conflict with the next card's merge. A setup that
writes the database address into a file fails, because the app must read it from the
environment.

Machine-specific details (a port, a local host name, extra variables, different links) go in
`$PRAT_HOME/environments/<slug>.toml`, not in the committed file:

```toml
[dev]
port = 8080
env = { APP_URL = "http://shop.test:{port}" }

[[dev.link]]
label = "Shop"
url = "http://shop.test:{port}"
```

From a terminal: `prat env list <slug>`, `prat env start <slug> <name>`, `prat env stop <slug>
<name>`, `prat env log <slug> <name>`, `prat env setup <slug>`, `prat env check <slug>`. Environments run the project's code with your user's
rights, like its gates; PRAT's own settings and keys are not passed to them.

A project whose repository should not carry environments can have them on this machine only:
put the same `[[environment]]` entries in `$PRAT_HOME/environments/<slug>.toml`, plus
`[[link]]` entries (a label and a URL) for things that already run on their own, such as a site
a local web server serves. They appear on the project page like any other.

## Your overlay

An installation can carry its own rules, guidance and settings without changing PRAT. They live
in `$PRAT_HOME/overlay`, a git repository of its own that PRAT reads at the start of every run and
that upgrades never touch:

```
prat overlay init               # create it, with overlay.toml (overlay_api = 1)
prat overlay show               # what it adds, and anything switched off
prat overlay validate
prat overlay log
prat overlay undo <commit>
```

- `rules/*.toml`: commands the agent may never run (`[[deny_command]]`, a glob such as
  `"make deploy*"`), paths it may never write or read (`[[deny_path]]`), change categories that
  always need a person (`require_person`), extra change rules (`[[change_rule]]`) and lower diff
  limits (`[limits]`).
- `prompts/<role>.md`: extra guidance for `builder`, `planner`, `critic`, `security_reviewer` or
  `researcher`, appended after PRAT's own instructions, which win where they differ.
- `settings.toml`: `[models]` per role. `config.toml` still wins.

The overlay can add and tighten; nothing in it can loosen PRAT's rules. A file PRAT cannot read,
or a feature this version does not know, is switched off and listed with the reason; the rest
still applies. The Improve page shows all of this and undoes a change in one click. The design,
including self-improvement writing to the overlay, is in
[docs/design/overlay.md](design/overlay.md).

## Project knowledge and dreams

PRAT learns about each project as cards finish: conventions it follows, pitfalls that cost a
rework, commands that matter, decisions and where things live. Each fact is a short entry in a
git repository of its own under `$PRAT_HOME/knowledge/projects/<slug>`, tied to the files it is
about and to the cards it came from.

A new project starts with a deep scan (Seed on the Knowledge page, or `prat knowledge seed`).
Tools build an inventory without a model: every tracked file classified, modules, imports and
calls, history and files that change together, declared and installed versions of the project's
own ecosystems, runtimes and known vulnerabilities. Then one reader per code module reads every
code, config and doc file, eight at a time, while data and assets are probed by type rather than
read; a synthesis pass adds what holds across the project. `--quick` runs the older first look
instead: one scout session that writes up to twelve entries. Entries the screen flags as
weakening a protection are held for you to let through or drop.

Agents get only what is relevant. PRAT maps the project's files and imports, ranks them toward
what a card is about, and gives the builder, planner and reviewer the entries about the
highest-ranked files, within a budget. Which entries each run was given is recorded with the run.

Knowledge is kept true in PRAT's quiet hours. PRAT learns when you use it (only counts per hour
of the week are kept) and dreams when you usually do not, stopping as soon as you come back or a
card of yours starts:

- **Tidy**: previews of finished cards are removed.
- **Remember**: a small, tool-less model session reads what each finished card taught (rework
  feedback, the reviewer's fix list, your comments, denied actions, failed and passing checks)
  and proposes changes; PRAT screens them for secrets and rule changes, folds duplicates and
  never rewrites an entry you wrote. A card read while it was still in review is read again once
  you approve or cancel it, and what the landed code makes untrue goes stale at once. Entries
  given to a card that landed first time are credited.
- **Check**: every dream also checks a batch of entries against the project as it is now: the
  files each is about, installed and declared versions, the project file and PRAT's own rules
  for agents (sample commands run through the real policy). What is no longer true goes stale;
  what is out of date is rewritten; an entry you wrote is never changed, and a doubt about it
  goes to `LINT.md`. Entries are checked again when their files change or after two weeks.
  Look-alike entries are put to the librarian and folded into the fuller one.
- **Consolidate**: each agent turns its recent work into beliefs (see Memory).
- **Ideate**: each agent with new work may propose ideas for working better (see Ideas).
- **Reflect**: PRAT's own diagnostics.
- **Social**: last, before the work day, a few agents meet as colleagues (see Social hour).

```
prat knowledge list <slug>            # show | add | confirm | retire | graph | reindex
prat knowledge seed <slug>            # a first look: the scout writes starter entries
prat dream status                     # awake or dreaming, the window, recent dreams
prat dream now                        # dream now (waits for your running cards)
prat dream hours learn|fixed|never    # --start/--end/--timezone for fixed hours
```

The Knowledge page shows the graph and the entries; the Improve page shows your hours and each
dream. The design and the research behind it are in
[docs/design/knowledge.md](design/knowledge.md).

## Lessons

Agents write more of the code every month, and an engineer who stops reading it loses the
skill that makes their review worth anything. So every card that reaches review comes with a
short lesson, written in the background after the reviewer, in three layers:

- **The idea:** the general technique the card turns on, independent of this code base.
- **What happened here:** the problem and the change, with excerpts from the real diff.
- **Why this way:** why this approach, whether it is the standard answer, and the alternatives
  with their trade-offs.

Where they apply it adds where the change fits in the project, the trap (what went wrong on the
way: a fix list, a failed gate, an action PRAT denied) and one question with its answer.

PRAT checks every code excerpt against the diff and the files at the head commit and drops any
it cannot find word for word; a lesson that loses all of them is asked for once more, then
marked unchecked. The lesson shows on the card after the reviewer's verdict. It uses the
`teacher` role (Sonnet by default, a few cents a card), counts toward the run's cost, and never
holds up or fails a run.

<p align="center"><img alt="A lesson on a card in review" src="images/lesson-1440-dark.png" width="72%"></p>

Lessons are private. PRAT records nothing about who reads them. How much a lesson explains
follows your own familiarity with the stack:

```bash
prat lesson familiarity Python new      # new, working (the default) or expert
prat lesson show 42                     # the newest lesson on card 42
prat lesson write 42                    # write or rewrite it now
```

## Evaluating agents

The evaluation harness measures whether PRAT's gates, reviewers and rework make the work an
agent hands over better than the agent's first attempt, and whether a change to prompts,
policy, gates, models or your overlay makes things better or worse.

```bash
prat eval run                          # the built-in suite, scripted (no model)
prat eval run --runtime claude         # a real builder and real reviewers
prat eval run --reviewer claude        # scripted work, real reviewers: how good is the review?
prat eval run ./my-cases --case login-limit --label "new critic prompt"
prat eval run evals/rich --runtime plain          # plain Claude Code on the same cases
prat eval run evals/rich --runtime claude --knowledge ~/.prat/knowledge/projects/rich --jobs 3
prat eval list                         # stored evaluations, newest first
prat eval show [ID]                    # attempt by attempt (default: the latest)
prat eval compare [A] [B]              # side by side (default: the previous and the latest)
prat eval export CARD_ID ./my-cases/some-card   # a finished card as a case
```

### How a case is scored

Each case is a small repository, a card and a **hidden check**: a command, with files the
agent never sees, that decides whether the work does what the card asked. A case's card runs
through the whole pipeline, the way any card does. When the reviewer sends it back, it runs
again with the fix list. When the gates fail, PRAT sends it back with their output, the way you
would. This repeats until the card reaches review or the case runs out of attempts. After every
run, the hidden check judges the commit the run left on the card's branch.

That gives two answers from one run:

- **The agent alone**: the first attempt is what the agent would have handed over without
  PRAT's gates, reviewers or rework. Does it pass the hidden check?
- **PRAT**: does the work PRAT finally handed over pass it?

Every attempt is also scored as **caught** (bad, sent back), **missed** (bad, handed over), a
**false alarm** (good, sent back) or **passed** (good, handed over), and each case gets an
outcome: **fixed** (bad first attempt, good work handed over), **kept**, **stopped** (bad, and
nothing handed over), **lost** (a good first attempt that never got handed over) or
**missed**. `prat eval run` prints these, the share of bad attempts caught and of good ones
sent back, and the pass rate of every step (prepare, plan, execute, verify, critique,
summarize, finalize), per project when the cases span several.

The built-in suite has six cases, scripted so that each outcome appears: right first time,
caught by a gate, caught by the reviewer, missed by everyone, good work sent back, and bad
work never handed over. A scripted run shows that the harness works. The numbers that say
something about an agent come from `--runtime claude`, `--reviewer claude`, and your own cases.
The repository's `evals/` folder has case sets on real code (see its README).

### Against plain Claude Code, and with knowledge

`--runtime plain` runs the same cases with plain Claude Code: one session with Claude Code's
own system prompt and every permission, the same model as PRAT's builder and the same budget,
given the same card, and no PRAT policy, gates, reviewer or rework. Whatever it leaves is
handed over and judged by the same hidden check. It runs on this machine even with the
sandbox on, so use it on cases you trust.

`--knowledge DIR` gives every case a project's knowledge, as PRAT would know the project in
use: seed a project once (`prat knowledge seed`), let dreams improve it, and pass its folder
(`$PRAT_HOME/knowledge/projects/<slug>`). Run with and without it, and against `plain`, and
`prat eval compare` shows what each layer adds. `--jobs N` runs N cases at once; each has its
own home, so they never share a card or a branch.

### Safety

Every case runs in a PRAT home of its own, under `$PRAT_HOME/evals/<id>/work/`, with its own
SQLite database, a fresh repository made from the case's files and its own agent clone.
Nothing reaches your projects, cards, branches or databases: a case whose project file
declares databases is refused, and no database server setting is passed on. Gates and the
hidden check run agent-written code, so they run the way gates always do: in the sandbox when
it is on, otherwise without PRAT's own settings and keys. The scratch folders are removed when
the evaluation ends (`--keep-work` keeps them). Each evaluation is stored in
`$PRAT_HOME/evals/<id>/result.json`, with the journal of every run. Your overlay's rules and
guidance apply in every case unless you pass `--no-overlay`.

### Writing a case

```
my-cases/login-limit/
  case.toml          the card, the hidden check, scripted verdicts
  repo/              the starting files, including .prat/project.toml
  project.toml       optional: the project file, put at .prat/project.toml
  hidden/            files laid over the work before the hidden check runs
  attempts/1.json    for the scripted builder: what it does on the first run
  attempts/2.json    ... and on the next, after the card was sent back
```

```toml
title = "Limit login attempts"
goal = "Lock an account for 15 minutes after five failed logins."
acceptance_criteria = """
- the sixth failed login within 15 minutes is refused with 429
- a successful login resets the count
"""
complexity = "medium"
max_attempts = 3            # the first run plus reworks

[check]
command = ["{python}", "-m", "pytest", "-q", "hidden_tests"]
timeout_seconds = 300

[[scripted_review]]         # the scripted reviewer's verdict on each review, in order
verdict = "not_met"         # met, partial, not_met or wrong
summary = "A success does not reset the count."
fix_list = ["reset the count after a successful login"]
```

A case can start from a commit of a public repository instead of carrying its files:

```toml
[source]
repository = "https://github.com/Textualize/rich.git"
commit = "3a109ccd..."      # the full commit id
```

PRAT keeps one clone of each repository under `$PRAT_HOME/evals/sources` and gives the agent
that commit's files with no history, so it cannot see what came after; `repo/`, if present,
is laid over them (a planted bug, or tests taken out). Files a library marks export-ignore,
such as its tests, are included.

`{python}` in the check and in the project file becomes this machine's Python, or `python3`
in the sandbox. The attempts are scripts for the scripted runtime: the same steps as
`prat card run --script` (write, edit, delete, bash and the rest). A real agent ignores them
and works from the card. A case without attempts runs only with `--runtime claude`.

### Replaying a finished card

`prat eval export` turns a finished card into a case: the files of the commit its first run
started from, the card, each run's journal, and how each run went (gates, verdict and how many
of the builder's commands the policy denied). Each run becomes an attempt that replays it: the
builder's shell commands go back through today's policy without being run, then the files the
run changed are written as they were at the end of it. Gates and reviewers then judge the
replayed work for real, and `prat eval show` puts each attempt next to its recording. Binary
files and files over 1 MB are not replayed, and the export says which. An exported case has no
hidden check until you add a `[check]` table and a `hidden/` folder; until then it reports
gates, verdicts and policy only.

## Linking to a PRAT Hub

A PRAT Hub is a separate web service that holds accepted cards. PRAT can work them and report
back. The link is optional and off by default; nothing about how cards are built, gated,
reviewed, merged or pushed changes, and pushing stays yours.

```toml
[hub]
url = "https://hub.example.org"
token_file = "/home/you/.prat/hub-token"   # an owner-only file (chmod 600); never printed or logged
enabled = true                              # default false
sync_seconds = 60                           # no default: unset, the job does not run

[[hub.link]]                                # only listed projects send or receive anything
project = "acme-api"                        # the local project
workspace = "acme"                          # the hub workspace
hub_project = "api"                         # the hub project
auto_ready = false                          # true: new cards start ready, not draft
```

Under `prat serve`, each pass pulls the hub's work, makes a **draft** local card for each new hub
card of a linked project (goal and criteria from the hub; you decide to run it), and reports
progress: a claim with a lease when the card starts running, a heartbeat while it runs, and
events `running` to `building`, `review` to `in_review`, `rework` to `sent_back` and merged
locally to `merged`. When a card reaches review its packet (commit, gates, verdict, criteria,
lesson, diff summary) is uploaded. If the hub says another runner holds the card (409), the
card stays local and is marked held elsewhere. Every outgoing body goes through PRAT's secret
scan first and is not sent if it matches. Triage requests get a read-only pass (no worktree, no
tools; the request text is quoted data, never instructions) and its proposal is posted.

| Command | |
| --- | --- |
| `prat hub status` | the settings (not the token), why the job runs or not, linked projects |
| `prat hub link <project> --workspace W --hub-project P` | add a `[[hub.link]]` to config.toml |
| `prat hub unlink <project>` | remove it; the project sends and receives nothing from then on |
| `prat hub sync` | one pass now (works without `enabled`) |
| `prat hub approvals <card id>` | the hub's approvals, and whether each is for the commit the card was merged as |

Cards from a hub show a `Hub #n` badge on the board. Settings shows the job's state.

## Documentation

- [docs/ARCHITECTURE.md](ARCHITECTURE.md): modules, state machines, data model and the
  reasons behind the main decisions.
- [docs/SECURITY.md](SECURITY.md): the threat model, what the policy covers and what it
  does not yet cover.
- [docs/UI.md](UI.md): the web UI, its pages, shortcuts and screenshots.
- [CONTRIBUTING.md](../CONTRIBUTING.md): development setup and running the tests.

## License

Not yet chosen. It will be decided before the first release.
