<p align="center">
  <img alt="PRAT: Propose, Review, Approve, Trust" src="docs/images/prat-banner.svg" width="100%">
</p>

<p align="center">
  <b>Let coding agents work on your real projects without risking your data, your machine, or your understanding of your own code.</b><br>
  Agents work in their own worktrees, on their own branch of your database, under a policy they cannot argue with.<br>
  Every change is proven and explained before you see it. Nothing merges without you, and nothing is ever pushed.
</p>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-14224a">
  <img alt="Tests" src="https://img.shields.io/badge/tests-1%2C230%2B%20passing-2c7a4b">
  <img alt="Agents" src="https://img.shields.io/badge/agents-Claude%20Agent%20SDK-14224a">
  <img alt="Data" src="https://img.shields.io/badge/data-Dolt%20%C2%B7%20Doltgres%20%C2%B7%20Postgres-f6b73c">
  <img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-14224a">
  <img alt="Status" src="https://img.shields.io/badge/status-pre--release-8a5a00">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-a-card-moves">How it works</a> ·
  <a href="#whats-inside">What's inside</a> ·
  <a href="#safety-on-rails">Safety</a> ·
  <a href="#a-lesson-on-every-card">Lessons</a> ·
  <a href="#knowledge-that-stays-true">Knowledge</a> ·
  <a href="docs/GUIDE.md">Guide</a>
</p>

---

## Why PRAT

Coding agents have become good. Running on their own, on a card, today's models fix bugs about as well as Claude Code does in a terminal with a person beside it. We measured that, and it is why PRAT does not try to make the agent smarter. The question is no longer whether an agent can do the work. It is what happens to everything around the work when you let it.

Anyone who has used an agent with every permission switched on has a story: a seeder that emptied a table built up over weeks, a migration run against the wrong database, a command that wandered outside the project, a change nobody could explain a month later. PRAT is the control room around the agent. It is Claude Code, run through the Claude Agent SDK, with four things a terminal session does not give you.

| | What PRAT does |
| --- | --- |
| **Your data cannot be wrecked** | With Dolt or Doltgres, each card works on its own branch of your database. A seeder that empties a table empties it on the branch; `main` never notices. Review shows the schema and row changes next to the code, approval lands data and code together or not at all, and any landed card can be undone. |
| **Your machine cannot be wrecked** | Each card runs in its own git worktree, never your checkout. A policy judges every command and file write before it runs; it denies writes outside the worktree, cloud and deploy CLIs, privilege escalation and every form of push. Turn on the Docker sandbox (macOS and Linux) and the agent's commands, your gates and your environments run in containers with no credentials and no network. |
| **You can see what happened** | Every run leaves a journal: each tool call, each policy decision and its reason, each gate's output, and the reviewer's verdict with evidence for every acceptance criterion. You read what the agent did, not what it says it did. One board holds every project and every card in flight. |
| **You still understand your system** | Every card that reaches review comes with a lesson: the idea behind the change, what was done (quoting the real diff, checked word for word), why it was done this way and what else could have been done. When someone asks how this part works, the engineer who approved it can answer. Lessons are private: PRAT records nothing about who reads them. |

Between cards, PRAT keeps a small, versioned knowledge base for each project, briefs every agent with what matters for its card, and spends your quiet hours checking that what it knows is still true. That part is a long-term bet: it is meant to pay off over months on one codebase.

## What PRAT is not

Not a pack of prompts, and not a claim to out-program Claude Code. PRAT runs the same model on the same code, so it fixes the same bugs. What you get on top is the branch, the policy, the proof, the record and the lesson.

## Proof, not promises

What PRAT did on real projects in its last week of development, start to finish:

| | |
| --- | --- |
| **From a link to a running app** | Given only a public GitHub link to a Flask app it had never seen, PRAT cloned the branch, created a database for it on Doltgres, and its setup agent wrote the project file and setup script. PRAT then proved both itself: migrations ran, tests passed, and two app servers started and answered. |
| **A schema change on its own branch** | The next card added a column. It ran on its own Doltgres branch while `main` stayed untouched, review showed exactly that one schema change, and approval merged the data, then the code. |
| **A security upgrade, proven live** | A card cleared 90+ known advisories from a production app's dependencies. The reviewer marked it met only after seeing the server start and answer `/health`, from the commands PRAT recorded, not from the agent's say-so. |
| **Knowledge that corrects itself** | One overnight pass checked 380 facts across four projects in under five minutes: 32 brought up to date, the false ones retired, 72 duplicate pairs merged into single entries. A guard put back three facts an over-eager merge had lost. |

## What the safety net costs

We ran PRAT and plain Claude Code on the same 17 bugs, 3 times each, under a protocol published before any agent ran. Both fixed the same bugs. In those runs PRAT stopped a 26,500-line line-ending change that the tests passed, sent back four fixes whose new test never ran the fixed code, and kept the agent inside its worktree. It added 4 to 13 seconds and 50 to 80% to the model cost per bug. Details in the [case study](docs/CASE-STUDY.md); `prat eval` lets you measure your own changes the same way ([Evaluating agents](docs/GUIDE.md#evaluating-agents)).

## The four words

| | What happens | What keeps it honest |
| --- | --- | --- |
| **Propose** | An agent turns a card into a change on its own branch, in its own worktree, with its own branch of your database. | A policy judges every command and file write. The agent clone cannot push. Your checkout is out of reach. |
| **Review** | PRAT runs your gates (setup, test, lint, build), then a criteria reviewer and a security reviewer read the diff. | Approval is bound to the exact commit and data that were checked. Anything that moves afterwards needs a new review. |
| **Approve** | You merge with one click. Data lands first, then code, both or neither. | Local merges only. Every landed card is a checkpoint you can undo or rewind to. |
| **Trust** | Every outcome becomes knowledge. While you sleep, PRAT checks that knowledge against the code and retires what is no longer true. | Knowledge is plain files in git. Nothing a person wrote is ever rewritten. |

## How a card moves

<p align="center"><img alt="A card moving through PRAT: card, prepare, build, verify, review, approve, learn" src="docs/images/prat-pipeline.svg" width="100%"></p>

<details>
<summary>The full flow, with planning and rework</summary>

```mermaid
flowchart LR
    card([Card<br/>goal + criteria]) --> prepare[Prepare<br/>worktree + data branch]
    prepare --> plan{Hard card?}
    plan -- yes --> planner[Plan<br/>read-only]
    plan -- no --> build
    planner --> build[Build<br/>agent on rails]
    build --> verify[Verify<br/>your gates + diff checks]
    verify --> review[Critique<br/>criteria + security]
    review -- met / partial --> you{{You review}}
    review -- not met --> rework[Rework<br/>fix list]
    rework --> build
    you -- approve --> merge[(Local merge<br/>data, then code)]
    you -- send back --> rework
    merge --> learn[[Dream<br/>learn + check]]
```

</details>

Every step is persisted. A run survives a restart and resumes where it was; a crash leaves it
interrupted, not lost. Every tool call is journaled, so any run can be replayed.

## See it

<p align="center"><img alt="A tour of the PRAT web UI" src="docs/images/prat-tour.gif" width="100%"></p>

<table>
  <tr>
    <td width="50%"><img alt="The board" src="docs/images/board-1440-dark.png"><p align="center"><sub>The board: every card, live</sub></p></td>
    <td width="50%"><img alt="A card in review" src="docs/images/card-review-1440-dark.png"><p align="center"><sub>A card in review: verdict per criterion, gates, diff</sub></p></td>
  </tr>
  <tr>
    <td width="50%"><img alt="A running card" src="docs/images/card-running-1440-dark.png"><p align="center"><sub>A running card: the live session, step by step</sub></p></td>
    <td width="50%"><img alt="Replay of a run" src="docs/images/replay-1440-dark.png"><p align="center"><sub>Replay: every tool call of every run</sub></p></td>
  </tr>
  <tr>
    <td width="50%"><img alt="The wall" src="docs/images/wall-1440-dark.png"><p align="center"><sub>The wall: every running agent at once</sub></p></td>
    <td width="50%"><img alt="Project knowledge" src="docs/images/knowledge-1440-dark.png"><p align="center"><sub>Knowledge: entries, files and how they connect</sub></p></td>
  </tr>
</table>

## Quick start

```bash
python -m venv .venv && .venv/bin/python -m pip install -e .
prat init                       # creates ~/.prat and a web access token
prat serve                      # http://127.0.0.1:18300, prints a one-time sign-in link
```

Then add a project from its repository link. PRAT lists the branches, clones the one you pick,
and starts the **setup agent**: it works out the stack, writes the project file and a setup
script, and PRAT proves both (the checks pass, the app starts and answers) before you approve.

```bash
prat project add https://github.com/you/shop --branch main
```

Real runs need an Anthropic API key (`ANTHROPIC_API_KEY`) or, for personal use on your own
machine, your own Claude Code login (`auth_mode = "claude_login"`). See
[Authentication](docs/GUIDE.md#authentication).

## What's inside

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Agents on rails</b><br>
      One policy judges every shell command, file write and tool call, at four autonomy levels.
      Commands are parsed, not pattern-matched: wrappers, subshells, substitutions and
      here-documents are followed. Pushing is impossible twice over.
    </td>
    <td width="50%" valign="top">
      <b>Proof before review</b><br>
      Your own gates run in the card's worktree. A criteria reviewer and a security reviewer
      read the diff, the gate results and the commands the agent really ran. A summary is
      computed from the diff, never from the agent's account.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>The setup agent</b><br>
      Point PRAT at any repository and the setup agent makes it runnable: dependencies,
      database, migrations, ways to run it. PRAT starts every environment it proposes on a free
      port and checks it answers, with a real page whose own styles and scripts load, before
      you see the card. An environment check later files an infra card when one breaks.
    </td>
    <td valign="top">
      <b>Data branches</b><br>
      With Doltgres (PostgreSQL apps) or Dolt (MySQL apps), every card gets its own branch of
      your database: the review shows
      what it changed, approve merges it, undo reverses it. If your app needs SQL Doltgres
      lacks, PRAT falls back to PostgreSQL by itself, with a copy per card.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Knowledge that stays true</b><br>
      A deep scan maps every project with tools first and a reader per module. Each card's
      outcome teaches the librarian; each night a checker compares what PRAT knows with the code,
      versions and rules as they are, and fixes or retires the rest.
    </td>
    <td valign="top">
      <b>Built to be watched</b><br>
      A live board, a wall of running agents, live session streams, full replays of every run,
      project environments and per-card previews you can click into before you approve. In a
      terminal, `prat mission` has seven screens: the deck, the crew, jobs with ETAs, epics, the
      machine, skills and usage by model, with alerts that can reach your phone.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>A crew, not a pipeline</b><br>
      One lead per card, with helpers it calls in parallel: scout, tester, pair, data analyst,
      web checker, self-review. Each agent chose its own name and bio, remembers its work, how it
      reasoned and how it felt, wants its cards to land, and will talk with you at any time.
    </td>
    <td valign="top">
      <b>Jobs, epics and a governor</b><br>
      Long-running jobs report progress, rate and ETA on their own database branch. Epics split a
      feature into parts that run in parallel. A governor runs up to five cards a project and
      holds back the ones that would collide, saying why.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Undo anything</b><br>
      Every landed card is a checkpoint. Undo one card's code and data and keep everything since,
      or rewind to exactly how things were after any card.
    </td>
    <td valign="top">
      <b>It improves itself, carefully</b><br>
      Off by default. PRAT can find problems in itself, file cards for them, prove each candidate
      in a staged trial and land it, or wait for you, within budgets you set.
    </td>
  </tr>
</table>

## Safety on rails

<p align="center"><img alt="PRAT's policy judging an agent's commands as they happen" src="docs/images/prat-policy.svg" width="100%"></p>

| Autonomy | An agent may | Never, at any level |
| --- | --- | --- |
| `read_only` | read and inspect | push, rewrite history, change remotes or git config |
| `low` | edit its worktree, commit, run the project's own commands | escalate privileges, run cloud or deploy CLIs |
| `medium` *(the ceiling)* | run programs and scripts, check a server it started | write outside its worktree, touch `.git` or the project file |
| `high` | use the network, install packages | read or write secrets, or any other project |

The effective level is the lowest of the installation's ceiling, the project's file and the card.
The agent clone has no push destination, a pre-push hook refuses everything, and the policy
denies every form of push on top. A commit-msg hook keeps assistant attribution out of every
commit the agents make. Gates and environments run with PRAT's own keys removed from
their environment. The web UI listens on loopback, signs in with one-time links, and checks the
origin and a CSRF token on every change. Details: [docs/SECURITY.md](docs/SECURITY.md).

The policy is guardrails for a cooperative agent, not a security boundary: from `low` up, the
project's own commands run code the agent can edit. For code you do not trust, turn on the
**sandbox** (macOS and Linux):

```toml
sandbox = "docker"        # in ~/.prat/config.toml, after `prat sandbox build`
```

Then the agent's shell commands, the gates, the setup checks and the environments each run in
a fresh container that sees only the card's worktree, runs as you with every capability
dropped, gets none of your environment variables or credentials, and has no network except
a relay to the project's own databases. No command the agent writes runs on your machine,
git included: in the container the repository's git data is read-only, and PRAT commits the
work itself when the step ends. PRAT's own git runs with program-running settings off and
checks after every container that nothing planted a `.git` git would trust. If the sandbox
cannot run, the card fails rather than running the commands on your machine.

**Any language.** PRAT's image carries Python, Node and common build tools. A project that needs
anything else that runs on Linux (Java, C or C++, Rust, Go, PHP, Ruby, .NET) keeps a Dockerfile at
`.prat/sandbox/Dockerfile`, which the setup agent writes once it knows the stack:

```toml
[sandbox]                      # in .prat/project.toml
ecosystems = ["java-maven"]    # package registries its commands may reach
check = ["java -version"]      # the image must pass these before any card uses it
```

PRAT, never the agent, builds it: the Dockerfile must start from an official base image
(`sandbox_base_images`) and may not ask for the host's network, secrets or insecure mode. PRAT adds
its own layer, checks the image has `sh`, `git` and `socat` and passes the project's checks, and
only then tags it, named by its content so an unchanged file is never built twice. Every card,
gate and environment of the project then runs in it, and a build that fails reaches the card as a
failed gate with the end of the build log. `prat sandbox show <project>`, `prat sandbox build
--project <project>`, `prat sandbox images` and `prat sandbox prune` look after the images.

## Your data, on a branch

<p align="center"><img alt="A card works on its own branch of the code and of the database; approval merges the data, then the code" src="docs/images/prat-data.svg" width="100%"></p>

With Doltgres or Dolt, a card's agent works on its own branch of your database while `main`
stays untouched. Review shows the schema and row changes next to the code diff. Approval
merges the data first, then the code, both or neither, and every landed card can be undone.
Only approved cards change `main`: environment checks and the setup of your checkout run on a
throwaway branch. PostgreSQL apps get Doltgres and MySQL apps get Dolt. When an application
needs SQL that Doltgres does not support yet, PRAT moves the project to PostgreSQL by itself
and gives each card a copy instead of a branch.

## A lesson on every card

<p align="center"><img alt="Every card that reaches review gets a lesson: PRAT's own records go to a teacher session, every code excerpt is checked against the real code, and the lesson has three layers" src="docs/images/prat-lesson.svg" width="100%"></p>

Agents write more of the code every month, and an engineer who stops reading it loses the skill that makes their review worth anything. So when a card reaches review, PRAT writes a short lesson from what it already recorded: the idea behind the change, what was done (quoting the real diff, every excerpt checked word for word), why it was done this way and what else could have been done, where it fits, the trap if something went wrong on the way, and one question to think about. It sits on the card under the reviewer's verdict, a few cents a card, and it is private: PRAT records nothing about who reads it. See [Lessons](docs/GUIDE.md#lessons).

<p align="center"><img alt="A lesson on a card in review: the idea, what happened here with checked code excerpts, why this way, the trap and a question" src="docs/images/lesson-1440-dark.png" width="72%"></p>

## Knowledge that stays true

<p align="center"><img alt="The overnight dream: PRAT checks every fact against the code, updates stale ones, merges duplicates and retires false ones" src="docs/images/prat-dream.svg" width="100%"></p>

```mermaid
flowchart LR
    scan[Deep scan<br/>tools + a reader per module] --> kb[(Knowledge<br/>files in git)]
    card[Finished card] --> librarian[Librarian<br/>proposes deltas]
    librarian --> curator{Curator<br/>no model}
    curator --> kb
    kb --> brief[Brief the next agent<br/>ranked to the card]
    kb --> dream[Dream<br/>check against the code,<br/>merge duplicates,<br/>retire what is gone]
    dream --> kb
```

Entries are small Markdown files with front matter in a git repository per project, so every
change is a commit you can read. Agents get a budgeted selection ranked toward the files their
card will touch. A card that settles is read again with its outcome, so an approval teaches as
much as a rejection. Dreams run in the hours you are usually away, learned from when you use PRAT.

## The project file

The setup agent writes it for you. It lives in your repository at `.prat/project.toml`, and
agents can never change it:

```toml
name = "shop"
default_branch = "main"
autonomy = "medium"
notes = """Flask app; tests need a throwaway database. Never run deploy/."""

[commands]
setup = "sh .prat/setup.sh"
test = ".venv/bin/python -m pytest -q"

[verify]
gates = ["setup", "test"]

[[environment]]
name = "dev"
start = [".venv/bin/flask", "run", "--port", "{port}"]
health = "http://127.0.0.1:{port}/healthz"

[[workspace.database]]
kind = "doltgres"
url_env = "PRAT_DATABASE_URL"
app_url_env = "DATABASE_URL"
```

## Architecture

```mermaid
flowchart TB
    subgraph you[You]
        ui[Web UI<br/>FastAPI + htmx]
        cli[CLI<br/>Typer]
    end
    subgraph engine[Engine]
        steps[Steps<br/>prepare, plan, execute,<br/>verify, critique, finalize]
        policy[Policy]
        runtime[Claude Agent SDK]
    end
    subgraph workspace[Per card]
        worktree[Git worktree<br/>of the agent clone]
        branch[(Data branch<br/>Dolt / Doltgres)]
        preview[Preview<br/>on a free port]
    end
    subgraph memory[Memory]
        store[(Records<br/>SQLite or Dolt)]
        knowledge[(Knowledge<br/>git per project)]
        dreams[Dreams]
    end
    ui --> steps
    cli --> steps
    steps --> runtime
    runtime --> policy
    steps --> worktree
    steps --> branch
    steps --> store
    steps --> knowledge
    dreams --> knowledge
    worktree --> preview
    branch --> preview
```

Python 3.12, FastAPI and Jinja with htmx (no front-end build, no CDN), SQLAlchemy and Alembic on
SQLite or Dolt, the Claude Agent SDK for every agent, git for code and knowledge, Dolt and
Doltgres for data. More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Requirements

- Python 3.12 or newer, git 2.30 or newer
- macOS, Linux or Windows
- An Anthropic API key, or your own Claude Code login for personal use
- Optional: Doltgres or Dolt for data branches ([docs/DOLTGRES.md](docs/DOLTGRES.md)), PostgreSQL
  for the fallback; Syft, osv-scanner and Graphify for a richer deep scan

## Status

Pre-release, in daily use on real projects. The engine, policy, gates, reviewers, approvals,
checkpoints, setup agent, environment checks with the infra agent, data branches on Doltgres and
Dolt with the PostgreSQL fallback, clients, the crew with its memory, skills, jobs, epics, the
governor, mission control, knowledge and dreams, and the web UI are built and tested, and so are an optional container sandbox for macOS and Linux
and an evaluation harness. Next: per-card database users. Interfaces may still change.

## Documentation

| | |
| --- | --- |
| [Guide](docs/GUIDE.md) | Every setting, the project file, environments, knowledge, dreams, the overlay |
| [Architecture](docs/ARCHITECTURE.md) | Modules, state machines, the data model and the reasons behind them |
| [Security](docs/SECURITY.md) | The threat model, what the policy covers and what it does not yet |
| [Databases](docs/DOLTGRES.md) | Data branches on Doltgres and Dolt, the pinned Doltgres build, the PostgreSQL fallback |
| [Web UI](docs/UI.md) | Pages, keyboard shortcuts and screenshots |
| [Contributing](CONTRIBUTING.md) | Development setup and the test suite |

## License

[Apache License 2.0](LICENSE). PRAT is powered by Claude through the Claude Agent SDK; it is not
made or endorsed by Anthropic.

---

<p align="center">
  <img alt="" src="docs/images/prat-mark.svg" width="56"><br>
  <b>Why PRAT?</b><br>
  <sub>
    Linus Torvalds named git after the British word for an unpleasant fool, and joked that he<br>
    names all his projects after himself. Dolt, the database that versions data the way git<br>
    versions code, followed him into the dictionary. PRAT is their cousin: one more British<br>
    word for a fool, and a system built on both of them. It also spells out what it does:<br>
    <b>Propose, Review, Approve, Trust.</b>
  </sub>
</p>
