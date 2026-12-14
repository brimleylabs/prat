"""New projects: from an idea to a working repository PRAT builds on.

A person describes an idea. The architect (the planner's model, read-only) studies the projects
this PRAT already works on and proposes how to build it: name, stack, components, data,
integrations, risks, open questions and the milestones that build it. The stack follows the
installation's house stack (``new_project_stack``) and what the existing projects use, so a new
app looks like its neighbours; a different choice must say why.

The proposal waits for the person, who asks for changes (the architect revises it, with the whole
conversation) or approves it. Approving creates the repository: a local git repository in PRAT's
projects folder with the README, the architecture document and a .gitignore, optionally a remote
made by the installation's ``new_project_remote`` command. Then the project is registered with
a foundation card (the setup agent builds the skeleton the architecture names and makes it
runnable and checkable) and one card per milestone, each waiting for the cards it depends on.

Proposals are JSON files under ``$PRAT_HOME/new-projects``, one per idea, with their history.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import shlex
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DIR_NAME = "new-projects"
STATUSES = ("drafting", "proposed", "approved", "created", "declined", "failed")
MAX_MILESTONES = 8
ARCHITECT_BUDGET_USD = 3.0
ARCHITECT_TURNS = 40
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

GITIGNORE = {
    "python": [
        ".venv/",
        "__pycache__/",
        "*.pyc",
        ".pytest_cache/",
        ".ruff_cache/",
        ".mypy_cache/",
        "dist/",
        "build/",
        "*.egg-info/",
    ],
    "node": ["node_modules/", "dist/", "build/", ".next/", "coverage/"],
    "typescript": ["node_modules/", "dist/", "build/", ".next/", "coverage/"],
    "php": ["vendor/", "node_modules/", "public/build/", "storage/*.key"],
    "go": ["bin/"],
    "rust": ["target/"],
    "ruby": ["vendor/bundle/", ".bundle/", "log/", "tmp/"],
}
GITIGNORE_COMMON = [".env", ".env.*", "!.env.example", ".DS_Store", "*.log", ".prat-logs/"]


class NewProjectError(ValueError):
    pass


@dataclass
class Proposal:
    id: str
    title: str
    idea: str
    users: str = ""
    constraints: str = ""
    client: str | None = None
    status: str = "drafting"
    proposal: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    project: str | None = None
    cards: list[int] = field(default_factory=list)
    error: str = ""
    # What the researcher found on the web for this idea (libraries, prior art), for the architect.
    research: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    by: str = "person"

    @property
    def slug(self) -> str:
        return str(self.proposal.get("slug") or "")

    @property
    def name(self) -> str:
        return str(self.proposal.get("name") or self.title)

    def note(self, kind: str, text: str, by: str = "person") -> None:
        self.history.append({"at": time.time(), "kind": kind, "by": by, "text": text})


# Storage ------------------------------------------------------------------------------------


def _dir(home: Path) -> Path:
    return home / DIR_NAME


def _file(home: Path, proposal_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{8}", proposal_id or ""):
        raise NewProjectError(f"no new-project proposal {proposal_id!r}")
    return _dir(home) / f"{proposal_id}.json"


def save(home: Path, proposal: Proposal) -> Proposal:
    proposal.updated_at = time.time()
    path = _file(home, proposal.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(asdict(proposal), indent=2), encoding="utf-8")
    temp.replace(path)
    return proposal


def get(home: Path, proposal_id: str) -> Proposal:
    path = _file(home, proposal_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NewProjectError(f"no new-project proposal {proposal_id!r}") from exc
    known = set(Proposal.__dataclass_fields__)
    return Proposal(**{k: v for k, v in data.items() if k in known})


def all_proposals(home: Path) -> list[Proposal]:
    out = []
    for path in sorted(_dir(home).glob("*.json")) if _dir(home).is_dir() else []:
        try:
            out.append(get(home, path.stem))
        except NewProjectError:
            continue
    return sorted(out, key=lambda p: p.created_at, reverse=True)


def start(
    home: Path,
    *,
    title: str,
    idea: str,
    users: str = "",
    constraints: str = "",
    client: str | None = None,
    by: str = "person",
) -> Proposal:
    """Record a new idea; the architect drafts its proposal next (:func:`draft`)."""
    title, idea = title.strip(), idea.strip()
    if not title:
        raise NewProjectError("give the idea a title")
    if len(idea) < 20:
        raise NewProjectError("describe the idea in a sentence or two: what it does and for whom")
    proposal = Proposal(
        id=secrets.token_hex(4),
        title=title[:120],
        idea=idea,
        users=users.strip(),
        constraints=constraints.strip(),
        client=client or None,
        by=by,
    )
    proposal.note("idea", idea, by)
    return save(home, proposal)


def ask_for_changes(home: Path, proposal_id: str, feedback: str, by: str = "person") -> Proposal:
    proposal = get(home, proposal_id)
    if proposal.status not in ("proposed", "failed"):
        raise NewProjectError(
            f"the proposal is {proposal.status}; changes can be asked once it is proposed"
        )
    if not feedback.strip():
        raise NewProjectError("say what should change")
    proposal.note("feedback", feedback.strip(), by)
    proposal.status = "drafting"
    proposal.error = ""
    return save(home, proposal)


def retry(home: Path, proposal_id: str, by: str = "person") -> Proposal:
    """Draft a failed proposal again, unchanged."""
    proposal = get(home, proposal_id)
    if proposal.status != "failed":
        raise NewProjectError(f"the proposal is {proposal.status}, not failed")
    proposal.status = "drafting"
    proposal.error = ""
    proposal.note("retry", "drafting again", by)
    return save(home, proposal)


def decline(home: Path, proposal_id: str, note: str = "", by: str = "person") -> Proposal:
    proposal = get(home, proposal_id)
    if proposal.status in ("created", "approved"):
        raise NewProjectError(f"the proposal is {proposal.status}")
    proposal.status = "declined"
    proposal.note("declined", note or "declined", by)
    return save(home, proposal)


# The ecosystem ------------------------------------------------------------------------------


@dataclass
class Neighbour:
    slug: str
    name: str
    path: str
    stacks: list[str]
    notes: str


def ecosystem(projects: Sequence[Any]) -> list[Neighbour]:
    """What the projects PRAT already works on are built with (``projects``: store Projects)."""
    from prat.project_detect import suggest

    out = []
    for project in projects:
        if getattr(project, "is_self", False):
            continue
        checkout = Path(project.checkout_path)
        try:
            stacks = suggest(checkout).stacks if checkout.is_dir() else []
        except Exception:  # an unreadable checkout says nothing about the stack
            stacks = []
        notes = str((project.config or {}).get("notes") or "")
        out.append(Neighbour(project.slug, project.name, str(checkout), stacks, notes[:600]))
    return out


def ecosystem_text(neighbours: Sequence[Neighbour], house_stack: str) -> str:
    lines = ["# The ecosystem this project joins"]
    if house_stack.strip():
        lines += [
            "",
            "House stack (the installation's rule for new projects):",
            house_stack.strip(),
        ]
    if neighbours:
        lines += ["", "Projects PRAT already works on (read their code under the paths given):"]
        for n in neighbours:
            stack = ", ".join(n.stacks) or "stack not detected"
            lines.append(f"- {n.slug} ({n.name}): {stack}; {n.path}")
            if n.notes:
                lines.append("  notes: " + " ".join(n.notes.split())[:400])
    else:
        lines += ["", "No other projects yet."]
    counts: dict[str, int] = {}
    for n in neighbours:
        for s in n.stacks:
            counts[s] = counts.get(s, 0) + 1
    if counts:
        common = ", ".join(f"{s} ({c})" for s, c in sorted(counts.items(), key=lambda i: -i[1]))
        lines += ["", f"Stacks in use, most common first: {common}."]
    return "\n".join(lines)


# The architect ------------------------------------------------------------------------------

RESEARCH_BUDGET_USD = 1.5
RESEARCH_TURNS = 30
MAX_RESEARCH_CHARS = 12000
RESEARCH_ROLE = """\
You are PRAT's researcher, working for its architect. A person has an idea for a new application.
Before the architect designs it, find out what already exists so it is not built by hand: for each
part of the idea that is hard to build well (animation, 3D, charts, maps, drag and drop, rich text,
PDF or image generation, search, payments, real-time updates, authentication, anything with a
mature library or service), search the web for the best-maintained libraries and open-source
projects that solve it, and read their own pages. You cannot change anything; you only read.

For each part, report: the candidates (name, latest version, license, whether it is actively
maintained, size, whether it works without a JavaScript build step and can be self-hosted as
files, and anything that rules it out), open-source projects that already do something close, and
your recommendation with the reason. Note costs or license traps plainly. Prefer what fits the
house stack given below. Cite the URLs you read. Be concise: plain text under 1500 words, no
JSON."""


def research_prompt(proposal: Proposal, house_stack: str) -> str:
    parts = [f"# The idea: {proposal.title}", proposal.idea]
    if proposal.users:
        parts += ["", f"Who it is for: {proposal.users}"]
    if proposal.constraints:
        parts += ["", f"Constraints the person gave: {proposal.constraints}"]
    if house_stack:
        parts += ["", f"The house stack: {house_stack}"]
    parts += ["", "Research the hard parts of this idea and report as described."]
    return "\n".join(parts)


ARCHITECT_ROLE = """\
You are PRAT's architect. A person has an idea for a new application. Propose how to build it so
that PRAT's agents can build it card by card, and so that it fits the ecosystem it joins.

Read before you decide: the ecosystem section lists the projects this installation already works
on, with their paths. Open the ones closest to the idea (read-only tools) and look at how they are
built: language and framework, layout, how they test, how they configure secrets, how they talk to
each other. The new project should look like its neighbours.

Choosing the stack:
- Follow the house stack when the installation gives one. Otherwise use the stack most of the
  ecosystem uses for this kind of application.
- Choose something else only when the idea truly needs it (say what the house stack cannot do),
  and say so in stack.reason. The person decides.
- Prefer few moving parts: one service and one database until the idea needs more. No new
  infrastructure the ecosystem does not already run without saying why.
- Name integrations with existing projects concretely (which project, which direction, through
  what: an API it already has, a shared database, a queue, a file). Never invent an API another
  project does not have; when one is needed, it becomes a milestone or an open question.

Milestones: the order the project gets built. The first is always the foundation: the skeleton
of the chosen stack (framework, layout, configuration from environment variables, one page or
endpoint that answers, tests and lint running), which PRAT's setup agent builds and makes
checkable, including the design system's tokens and base layout when the app has screens.

Build experience first. The second milestone is the core experience, end to end: the thing the
app is for, as a visitor first meets it, with real content for at least one item, finished to
the design direction on a phone and a desktop. Someone should be able to open the site after it
lands and want to use it. Breadth comes after that: more content, accounts, history, settings,
admin. Never schedule accounts, back-office or data plumbing ahead of the core experience unless
the app is only that. Hard parts of the core experience (animation, 3D, maps, charts) use the
libraries the research found, never a hand-written engine.

Every later milestone is a feature that lands on its own and leaves the app working, with a goal
an agent can build from and acceptance criteria a reviewer can check. For any milestone a person
sees, the acceptance criteria say how it must look and behave (layout on a phone and a desktop,
states such as empty, loading and error, motion), not only that it works. Mark complexity high
for a milestone too big for one agent; PRAT splits those into parts. Between 2 and
{max_milestones} milestones in all; the first version only, not a roadmap.

When the app has screens, give it a design direction: a point of view grounded in the subject
(palette with light and dark values, a display and a body typeface that can be self-hosted,
spacing and shape, motion), and list the pages PRAT should open to check every card (paths such
as "/" and "/items/example"). Avoid generic templates: the result must not look like a default
framework page.

Be honest about what you do not know: anything the idea leaves open that changes the design goes
in open_questions, with the assumption you made meanwhile.

Answer with JSON only, no prose before or after:
{{
 "name": "Human name", "slug": "lowercase-dashes",
 "summary": "two to four sentences: what it does, for whom, why",
 "users": "who uses it and how",
 "stack": {{"language": "...", "framework": "...", "database": "... or none", "frontend": "...",
           "hosting": "how it runs, following the ecosystem", "reason": "why this stack"}},
 "ecosystem_fit": "which existing projects it resembles or reuses, and what it copies from them",
 "components": [{{"name": "...", "responsibility": "..."}}],
 "data": [{{"name": "table or entity", "fields": "key fields", "notes": "..."}}],
 "integrations": [{{"system": "...", "direction": "reads|writes|both", "how": "..."}}],
 "diagram": "a Mermaid flowchart of the components, data and integrations (no fences)",
 "design": {{"direction": "the point of view in two or three sentences", "palette": "...",
            "type": "display and body faces", "motion": "..."}},
 "pages": ["/", "/a/page/with/real/content"],
 "risks": ["..."],
 "open_questions": [{{"question": "...", "assumption": "what the plan assumes until answered"}}],
 "milestones": [{{"title": "...", "goal": "...", "acceptance_criteria": "line one\\nline two",
                 "complexity": "low|medium|high", "depends_on": [0]}}]
}}
depends_on lists the indexes (0-based) of earlier milestones a milestone needs; every milestone
after the first depends on the foundation (0) at least.
"""


def architect_prompt(proposal: Proposal) -> str:
    parts = [f"# The idea: {proposal.title}", proposal.idea]
    if proposal.users:
        parts += ["", f"Who it is for: {proposal.users}"]
    if proposal.constraints:
        parts += ["", f"Constraints the person gave: {proposal.constraints}"]
    if proposal.research:
        parts += [
            "",
            "# What the researcher found (libraries and prior art, with sources)",
            proposal.research,
            "",
            "Prefer a well-maintained library the research found over writing the same thing by "
            "hand, unless it breaks a constraint. In the stack's reason, name each library you "
            "chose with its version and license, and say why you rejected the main alternatives. "
            "Front-end libraries are vendored as files into the app (no CDN).",
        ]
    feedback = [h for h in proposal.history if h["kind"] == "feedback"]
    if proposal.proposal and feedback:
        parts += [
            "",
            "# Your previous proposal",
            json.dumps(proposal.proposal, indent=1),
            "",
            "# What the person asked to change (most recent last)",
            *[f"- {h['text']}" for h in feedback],
            "",
            "Revise the proposal to answer every point. Keep what was not questioned.",
        ]
    parts += ["", "Propose the project. Answer with the JSON only."]
    return "\n".join(parts)


def _as_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def parse_proposal(text: str) -> dict[str, Any]:
    """The architect's JSON, checked and normalised; raises NewProjectError when unusable."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if match is None:
        raise NewProjectError("the architect gave no proposal")
    try:
        data = json.loads(match.group(0))
    except ValueError as exc:
        raise NewProjectError(f"the architect's proposal is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise NewProjectError("the architect's proposal is not an object")
    name = _as_text(data.get("name"))
    slug = re.sub(r"[^a-z0-9-]+", "-", _as_text(data.get("slug") or name).lower()).strip("-")[:63]
    if not name or not SLUG_RE.match(slug):
        raise NewProjectError("the proposal has no usable name and slug")
    raw = [m for m in data.get("milestones") or [] if isinstance(m, dict)]
    if not 2 <= len(raw) <= MAX_MILESTONES:
        raise NewProjectError(
            f"the proposal needs 2 to {MAX_MILESTONES} milestones, it has {len(raw)}"
        )
    milestones = []
    for index, m in enumerate(raw):
        title, goal = _as_text(m.get("title")), _as_text(m.get("goal"))
        if not title or not goal:
            raise NewProjectError(f"milestone {index + 1} needs a title and a goal")
        deps = sorted(
            {int(d) for d in m.get("depends_on") or [] if str(d).isdigit() and int(d) < index}
        )
        if index and 0 not in deps:
            deps = [0, *deps]
        complexity = _as_text(m.get("complexity")).lower()
        milestones.append(
            {
                "title": title[:200],
                "goal": goal,
                "acceptance_criteria": _as_text(m.get("acceptance_criteria")),
                "complexity": complexity if complexity in ("low", "medium", "high") else "medium",
                "depends_on": deps,
            }
        )
    raw_stack = data.get("stack")
    stack: dict[str, Any] = raw_stack if isinstance(raw_stack, dict) else {}

    def rows(key: str, fields: tuple[str, ...]) -> list[dict[str, str]]:
        return [
            {f: _as_text(item.get(f)) for f in fields}
            for item in data.get(key) or []
            if isinstance(item, dict)
        ]

    return {
        "name": name[:120],
        "slug": slug,
        "summary": _as_text(data.get("summary")),
        "users": _as_text(data.get("users")),
        "stack": {
            k: _as_text(stack.get(k))
            for k in ("language", "framework", "database", "frontend", "hosting", "reason")
        },
        "ecosystem_fit": _as_text(data.get("ecosystem_fit")),
        "components": rows("components", ("name", "responsibility")),
        "data": rows("data", ("name", "fields", "notes")),
        "integrations": rows("integrations", ("system", "direction", "how")),
        "diagram": re.sub(
            r"^```(?:mermaid)?\s*|```\s*$", "", _as_text(data.get("diagram"))
        ).strip(),
        "risks": [_as_text(r) for r in data.get("risks") or [] if _as_text(r)],
        "open_questions": rows("open_questions", ("question", "assumption")),
        "design": {
            k: _as_text((data.get("design") or {}).get(k))
            for k in ("direction", "palette", "type", "motion")
            if isinstance(data.get("design"), dict)
        },
        "pages": [
            p
            for p in (_as_text(x) for x in (data.get("pages") or []))
            if p.startswith("/") and len(p) <= 200
        ][:12],
        "milestones": milestones,
    }


async def draft(
    home: Path,
    proposal_id: str,
    runtime: Any,
    *,
    neighbours: Sequence[Neighbour],
    house_stack: str,
    projects_root: Path,
    model: str | None,
    research: bool = False,
    research_model: str | None = None,
) -> Proposal:
    """Run the architect for a proposal that is drafting; it ends proposed (or failed). With
    ``research``, the researcher first looks on the web for libraries and prior art (once per
    proposal); its findings go into the architect's brief. Research failing never stops a draft."""
    from prat.domain import Autonomy
    from prat.policy import Policy
    from prat.runtime.base import READ_TOOLS, AgentTask, Budget
    from prat.runtime.session import collect

    proposal = get(home, proposal_id)
    if proposal.status != "drafting":
        raise NewProjectError(f"the proposal is {proposal.status}, not drafting")
    await asyncio.to_thread(projects_root.mkdir, parents=True, exist_ok=True)
    if research and not proposal.research:
        proposal = await _research(
            home, proposal, runtime, house_stack, projects_root, research_model
        )
    task = AgentTask(
        prompt=architect_prompt(proposal),
        system_prompt="\n\n".join(
            [
                ARCHITECT_ROLE.format(max_milestones=MAX_MILESTONES),
                ecosystem_text(neighbours, house_stack),
            ]
        ),
        workdir=projects_root,
        allowed_tools=READ_TOOLS,
        policy=Policy(Autonomy.READ_ONLY, projects_root),
        budget=Budget(max_usd=ARCHITECT_BUDGET_USD, max_turns=ARCHITECT_TURNS),
        model=model,
        metadata={"role": "architect", "proposal": proposal.id},
    )
    try:
        out = await collect(runtime, task)
        proposal = get(home, proposal_id)
        proposal.cost_usd = round(proposal.cost_usd + (out.cost_usd or 0.0), 6)
        proposal.proposal = parse_proposal(out.final_text)
        proposal.status = "proposed"
        proposal.error = ""
        proposal.note("proposal", proposal.proposal["summary"], "architect")
    except Exception as exc:  # the person sees why, and can ask again
        proposal = get(home, proposal_id)
        proposal.status = "failed"
        proposal.error = str(exc)[:1000]
        proposal.note("failed", proposal.error, "architect")
    return save(home, proposal)


async def _research(
    home: Path,
    proposal: Proposal,
    runtime: Any,
    house_stack: str,
    projects_root: Path,
    model: str | None,
) -> Proposal:
    """The researcher's web findings for the idea, saved on the proposal (empty on failure)."""
    from prat.improve.research import research_policy
    from prat.runtime.base import RESEARCH_TOOLS, AgentTask, Budget
    from prat.runtime.session import collect

    task = AgentTask(
        prompt=research_prompt(proposal, house_stack),
        system_prompt=RESEARCH_ROLE,
        workdir=projects_root,
        allowed_tools=RESEARCH_TOOLS,
        policy=research_policy(projects_root),
        budget=Budget(max_usd=RESEARCH_BUDGET_USD, max_turns=RESEARCH_TURNS),
        model=model,
        metadata={"role": "researcher", "proposal": proposal.id},
    )
    try:
        out = await collect(runtime, task)
    except Exception as exc:  # research is a help, never a gate
        proposal = get(home, proposal.id)
        proposal.note("warning", f"research could not run: {exc}"[:500], "researcher")
        return save(home, proposal)
    proposal = get(home, proposal.id)
    proposal.cost_usd = round(proposal.cost_usd + (out.cost_usd or 0.0), 6)
    proposal.research = (out.final_text or "").strip()[:MAX_RESEARCH_CHARS]
    if proposal.research:
        proposal.note("research", proposal.research[:300], "researcher")
    return save(home, proposal)


# The architecture document ------------------------------------------------------------------


def architecture_markdown(proposal: Proposal) -> str:
    p = proposal.proposal
    s = p.get("stack", {})
    out = [f"# {p['name']}: architecture", "", p.get("summary", ""), ""]
    if p.get("users"):
        out += ["## Who it is for", "", p["users"], ""]
    out += ["## Stack", ""]
    for key, label in (
        ("language", "Language"),
        ("framework", "Framework"),
        ("database", "Database"),
        ("frontend", "Frontend"),
        ("hosting", "Hosting"),
    ):
        if s.get(key):
            out.append(f"- **{label}:** {s[key]}")
    if s.get("reason"):
        out += ["", f"Why: {s['reason']}"]
    design = p.get("design") or {}
    if any(design.values()):
        out += ["", "## Design direction", ""]
        out += [f"- {k.capitalize()}: {v}" for k, v in design.items() if v]
    if p.get("pages"):
        out += ["", "## Pages PRAT checks", ""] + [f"- `{page}`" for page in p["pages"]]
    if p.get("ecosystem_fit"):
        out += ["", "## How it fits the ecosystem", "", p["ecosystem_fit"]]
    if p.get("diagram"):
        out += ["", "## Overview", "", "```mermaid", p["diagram"], "```"]
    if p.get("components"):
        out += ["", "## Components", ""] + [
            f"- **{c['name']}:** {c['responsibility']}" for c in p["components"]
        ]
    if p.get("data"):
        out += ["", "## Data", "", "| Entity | Key fields | Notes |", "|---|---|---|"]
        out += [f"| {d['name']} | {d['fields']} | {d['notes']} |" for d in p["data"]]
    if p.get("integrations"):
        out += ["", "## Integrations", "", "| System | Direction | How |", "|---|---|---|"]
        out += [f"| {i['system']} | {i['direction']} | {i['how']} |" for i in p["integrations"]]
    if p.get("risks"):
        out += ["", "## Risks", ""] + [f"- {r}" for r in p["risks"]]
    if p.get("open_questions"):
        out += ["", "## Open questions", ""]
        out += [
            f"- {q['question']} (decided on approval unless the poster said otherwise: "
            f"{q['assumption']})"
            for q in p["open_questions"]
        ]
    out += ["", "## Milestones", ""]
    for i, m in enumerate(p.get("milestones", [])):
        deps = ", ".join(str(d + 1) for d in m["depends_on"])
        out += [
            f"{i + 1}. **{m['title']}** ({m['complexity']}{'; after ' + deps if deps else ''})",
            f"   {m['goal']}",
        ]
    out += [
        "",
        f'_Proposed by PRAT\'s architect from the idea "{proposal.title}"; approved by a person._',
        "",
    ]
    return "\n".join(out)


def plain_text(proposal: Proposal) -> str:
    """The proposal as plain sentences and lists, for places that show text as typed (a chat
    thread): no tables, no diagram."""
    p = proposal.proposal
    s = p.get("stack", {})
    out = [f"{p['name']} ({p['slug']})", "", p.get("summary", "")]
    if p.get("users"):
        out += ["", f"Who uses it: {p['users']}"]
    stack = ", ".join(
        f"{label} {s[key]}"
        for key, label in (
            ("language", "language"),
            ("framework", "framework"),
            ("database", "database"),
            ("frontend", "frontend"),
            ("hosting", "hosting"),
        )
        if s.get(key)
    )
    out += ["", f"Stack: {stack}."]
    if s.get("reason"):
        out.append(f"Why: {s['reason']}")
    if p.get("ecosystem_fit"):
        out += ["", f"How it fits our other apps: {p['ecosystem_fit']}"]
    if p.get("components"):
        out += ["", "Parts:"] + [f"- {c['name']}: {c['responsibility']}" for c in p["components"]]
    if p.get("data"):
        out += ["", "Data:"] + [
            f"- {d['name']}: {d['fields']}" + (f" ({d['notes']})" if d["notes"] else "")
            for d in p["data"]
        ]
    if p.get("integrations"):
        out += ["", "Connections:"] + [
            f"- {i['system']} ({i['direction']}): {i['how']}" for i in p["integrations"]
        ]
    out += ["", "Milestones (each becomes a card; the first builds the skeleton):"]
    for i, m in enumerate(p.get("milestones", [])):
        after = ", ".join(str(d + 1) for d in m["depends_on"])
        out.append(f"{i + 1}. {m['title']}: {m['goal']}" + (f" (after {after})" if after else ""))
    if p.get("risks"):
        out += ["", "Risks:"] + [f"- {r}" for r in p["risks"]]
    if p.get("open_questions"):
        out += ["", "Open questions (answer them in your reply if you can):"] + [
            f"- {q['question']} Assumed meanwhile: {q['assumption']}" for q in p["open_questions"]
        ]
    return "\n".join(out)


def decisions_text(plan: Mapping[str, Any]) -> str:
    """The plan's open questions as decisions: the poster approved the plan with these answers,
    so the builder treats them as requirements, not as guesses to revisit."""
    rows = [q for q in plan.get("open_questions") or [] if q.get("assumption")]
    if not rows:
        return ""
    lines = [f"- {q['question']} Decided: {q['assumption']}" for q in rows]
    return (
        "\n\n## Decided when the plan was approved\n\nThe poster approved the plan with these "
        "answers. Build them as requirements; each is also an acceptance criterion.\n"
        + "\n".join(lines)
    )


def decision_criteria(plan: Mapping[str, Any]) -> list[str]:
    return [
        f"Approved decision built: {q['assumption']}"
        for q in plan.get("open_questions") or []
        if q.get("assumption")
    ]


def readme_markdown(proposal: Proposal) -> str:
    p = proposal.proposal
    return (
        f"# {p['name']}\n\n{p.get('summary', '')}\n\n"
        "See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) "
        "for the design and the milestones. How to install, test and run it is in "
        ".prat/project.toml once the foundation card lands.\n"
    )


# Creating it --------------------------------------------------------------------------------

FOUNDATION_GOAL = """\
This is a new, empty project. docs/ARCHITECTURE.md is the approved design. Build its foundation,
the first milestone, exactly in the stack it names: {foundation_goal}

Then make it runnable and checkable by PRAT the way any setup card does (.prat/setup.sh and
.prat/project.toml with setup, test and lint gates and an environment whose health URL answers).
Follow the ecosystem's conventions the design names (layout, configuration from environment
variables, test framework). {scope}

When the app has screens, the foundation also lays down the design direction from
docs/ARCHITECTURE.md as a small design system (tokens for light and dark, the self-hosted faces, a
base layout) and turns on PRAT's screen checks in .prat/project.toml: a [screens] section naming
the environment and the pages listed there ({pages}), so every later card that changes the
interface is opened and checked at phone and desktop widths."""


# Only when milestones are separate cards (new_project_build = "cards"). A single start-to-finish
# card carried this sentence too and contradicted itself (training run 2026-12-13).
MULTI_CARD_SCOPE = "Build only the foundation: later milestones are their own cards."


ONTO_FOUNDATION_GOAL = """\
This project already exists: its repository, hosting and deploys were set up before the design was
approved, and it holds a small starter app. Do not replace the deploy workflow or weaken any
production-only safety check the starter has. First add docs/ARCHITECTURE.md with the approved
design below, then build the foundation, the first milestone, exactly in the stack it names:
{foundation_goal}

Keep the project runnable and checkable by PRAT (.prat/project.toml gates and an environment whose
health URL answers). {scope}

When the app has screens, the foundation also lays down the design direction from the design
below as a small design system (tokens for light and dark, the self-hosted faces, a base layout)
and turns on PRAT's screen checks in .prat/project.toml: a [screens] section naming the
environment and the pages listed ({pages}), so every later card that changes the interface is
opened and checked at phone and desktop widths.

The approved design (docs/ARCHITECTURE.md):

{architecture}"""


def _git(path: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True, timeout=120, check=False
    )
    if done.returncode != 0:
        raise NewProjectError(f"git {' '.join(args[:2])} failed: {done.stderr.strip()[:400]}")
    return done.stdout.strip()


def create_repository(
    proposal: Proposal, projects_root: Path, remote: Sequence[str] | None
) -> Path:
    """The repository with its first commit, in ``projects_root/<slug>``; ``remote`` (a command,
    run in it, with {slug}, {name} and {path} filled in) makes and links its remote, if given."""
    path = projects_root / proposal.slug
    if path.exists():
        raise NewProjectError(f"{path} already exists; change the slug or remove it")
    language = (proposal.proposal.get("stack", {}).get("language") or "").lower()
    ignore = list(GITIGNORE_COMMON)
    for key, lines in GITIGNORE.items():
        if key in language:
            ignore += lines
    path.mkdir(parents=True)
    (path / "docs").mkdir()
    (path / "README.md").write_text(readme_markdown(proposal), encoding="utf-8")
    (path / "docs" / "ARCHITECTURE.md").write_text(
        architecture_markdown(proposal), encoding="utf-8"
    )
    (path / ".gitignore").write_text("\n".join(dict.fromkeys(ignore)) + "\n", encoding="utf-8")
    _git(path, "init", "-q", "-b", "main")
    _git(path, "add", "-A")
    _git(
        path,
        "-c",
        "user.name=PRAT agent",
        "-c",
        "user.email=agent@prat.invalid",
        "commit",
        "-q",
        "-m",
        f"{proposal.name}: the approved architecture",
    )
    if remote:
        values = {"slug": proposal.slug, "name": proposal.name, "path": str(path)}
        command = [part.format(**values) for part in remote]
        done = subprocess.run(
            command, cwd=path, capture_output=True, text=True, timeout=300, check=False
        )
        if done.returncode != 0:
            raise NewProjectError(
                f"the repository was made locally at {path}, but making its remote failed "
                f"({shlex.join(command)}): {(done.stderr or done.stdout).strip()[:400]}"
            )
    return path


SINGLE_GOAL = """\

Then, in this same session, build the whole first version: every milestone below. You are the
lead for this project start to finish, with every skill you need; nobody else picks up after
you. You coordinate a team: you define how the parts fit, `builder` helpers build the parts in
parallel, you integrate. Work in three phases:

1. Foundation and contracts (you alone). Build the foundation milestone, then write
   docs/CONTRACTS.md: the data model and migrations; each module of the later milestones with
   its files and the functions it exposes (names, arguments, return shapes); every route with
   its method, form fields and the context it passes to its template; template names and the
   blocks and shared components they use (from the design system); and which module owns which
   files. Add the migrations, typed stubs for every module function, and contract tests that
   call them (failing until built). Call report_progress (PRAT saves your work).
2. Parts in parallel. Brief one `builder` helper per independent module (one message, several
   calls): its slice of docs/CONTRACTS.md, the files it owns, the acceptance criteria it covers
   and the design direction. Builders implement against the contract and never change it; one
   that needs a change says so and you decide. While they work, build the shared pieces
   (navigation, layout, styles) yourself. Then the next set of parts, until every milestone is
   built.
3. Integrate and check after each set: wire the parts together, run the contract tests and the
   gates, call look_at_pages and open the screenshots of every page touched (390 and 1280
   wide) against the design direction, and fix what does not look finished.

Never cut a brief short: give each builder its whole slice of the contract and every
acceptance criterion it covers, word for word, and the path .prat-card.md (this card's whole text)
with the sections its part builds from. Data the card spells out (a catalog, a list, prices,
exact rules) is copied from there exactly, never made up. A long brief is a summary plus the
paths of the files that hold the detail (docs/CONTRACTS.md, .prat-card.md), which the builder
reads. If a part is too big to brief well, split it into smaller parts in the contract.

Write several files per step. Call report_progress after each milestone (phase: the milestone's
title, done: milestones finished, total: {total}) and keep your task list current (TodoWrite)
so the person watching sees what is happening minute to minute. Each report_progress saves
your work to the card's branch, so report after every milestone and every set of parts.
Finish only when every milestone is done, its acceptance criteria are met and the pages look
finished. Deploying is not your job.

The milestones:

{milestones}"""


def request_text(proposal: Proposal) -> str:
    """The person's request, word for word, as the card's last section: the milestones are the
    architect's summary, and a summary drops what the builder must copy exactly (a data table,
    a list, an exact rule)."""
    parts = [proposal.idea.strip()]
    if proposal.users:
        parts.append(f"Who it is for: {proposal.users}")
    if proposal.constraints:
        parts.append(f"Constraints: {proposal.constraints}")
    return (
        "\n\n## The request, word for word\n\nThe source of truth for anything the milestones "
        "summarise: data, lists, tables, exact rules and wording are copied from here exactly.\n\n"
        + "\n\n".join(p for p in parts if p)
    )


def single_card(
    session: Any, project: Any, proposal: Proposal, *, onto: bool, budget_usd: float | None
) -> list[int]:
    """One card for the whole first version: one agent builds every milestone start to finish
    (a setup card, so it may write the project file and has the network to install)."""
    from prat import store
    from prat.domain import CardKind, Complexity
    from prat.setup_agent import SETUP_CRITERIA

    plan = proposal.proposal
    milestones = plan["milestones"]
    pages = ", ".join(plan.get("pages") or ["/"])
    design = plan.get("design") or {}
    direction = "; ".join(f"{k}: {v}" for k, v in design.items() if v)
    listing = "\n\n".join(
        f"{i + 1}. {m['title']}\n{m['goal']}\nAcceptance criteria:\n{m['acceptance_criteria']}"
        for i, m in enumerate(milestones)
    )
    first = milestones[0]
    goal = (
        ONTO_FOUNDATION_GOAL.format(
            foundation_goal=first["goal"],
            architecture=architecture_markdown(proposal),
            pages=pages,
            scope="",
        )
        if onto
        else FOUNDATION_GOAL.format(foundation_goal=first["goal"], pages=pages, scope="")
    ) + SINGLE_GOAL.format(total=len(milestones), milestones=listing)
    if direction:
        goal += f"\n\nFollow the design direction throughout ({direction})."
    goal += decisions_text(plan)
    goal += request_text(proposal)
    criteria = "\n".join(
        x
        for x in [
            *(m["acceptance_criteria"] for m in milestones),
            *decision_criteria(plan),
            SETUP_CRITERIA,
        ]
        if x
    )
    card = store.add_card(
        session,
        project,
        title=f"{plan['name']}: the first version, start to finish",
        goal=goal,
        acceptance_criteria=criteria,
        complexity=Complexity.MEDIUM,
        kind=CardKind.SETUP,
        ready=True,
        budget_usd=budget_usd,
    )
    session.flush()
    return [card.id]


def milestone_cards(
    session: Any, project: Any, proposal: Proposal, settings: Any, *, onto: bool = False
) -> list[int]:
    """The foundation (a setup card) and one card per later milestone, each held until the cards
    it depends on land; high-complexity milestones become epics. ``onto``: the project existed
    before the design (its foundation card also writes docs/ARCHITECTURE.md)."""
    from prat import store
    from prat.domain import CardKind, Complexity
    from prat.setup_agent import SETUP_CRITERIA, SETUP_TITLE

    milestones = proposal.proposal["milestones"]
    first = milestones[0]
    pages = ", ".join(proposal.proposal.get("pages") or ["/"])
    design = proposal.proposal.get("design") or {}
    direction = "; ".join(f"{k}: {v}" for k, v in design.items() if v)
    foundation = store.add_card(
        session,
        project,
        title=f"{first['title']} ({SETUP_TITLE.format(name=project.name)})",
        goal=(
            ONTO_FOUNDATION_GOAL.format(
                foundation_goal=first["goal"],
                architecture=architecture_markdown(proposal),
                pages=pages,
                scope=MULTI_CARD_SCOPE,
            )
            if onto
            else FOUNDATION_GOAL.format(
                foundation_goal=first["goal"], pages=pages, scope=MULTI_CARD_SCOPE
            )
        ),
        acceptance_criteria="\n".join(
            x for x in (first["acceptance_criteria"], SETUP_CRITERIA) if x
        ),
        complexity=Complexity.MEDIUM,
        kind=CardKind.SETUP,
        ready=True,
    )
    ids = [foundation.id]
    for m in milestones[1:]:
        card = store.add_card(
            session,
            project,
            title=m["title"],
            goal=m["goal"]
            + (
                f"\n\nFollow the design direction ({direction}) and docs/ARCHITECTURE.md."
                if direction
                else ""
            ),
            acceptance_criteria=m["acceptance_criteria"],
            complexity=Complexity(m["complexity"]),
            kind=CardKind.EPIC if m["complexity"] == "high" else CardKind.CHANGE,
            ready=True,
        )
        card.depends_on = [ids[d] for d in m["depends_on"]]
        ids.append(card.id)
    session.flush()
    return ids


def create(
    home: Path,
    proposal_id: str,
    *,
    db: Any,
    settings: Any,
    projects_root: Path,
    remote: Sequence[str] | None,
    make_database: Callable[[str], Any] | None = None,
    by: str = "person",
    onto: str | None = None,
    skills_from: str = "",
) -> Proposal:
    """Approve a proposed project: create its repository, register it, file its cards.

    ``onto``: the slug of a project that already exists (its repository and hosting were set up
    first); the cards are filed onto it and nothing new is created."""
    from prat import store
    from prat.projects import ProjectSpec, default_agent_path

    proposal = get(home, proposal_id)
    if proposal.status != "proposed":
        raise NewProjectError(
            f"the proposal is {proposal.status}; only a proposed one can be approved"
        )
    with db.session() as session:
        if onto:
            try:
                store.get_project(session, onto)
            except store.NotFound as exc:
                raise NewProjectError(
                    f"there is no project {onto!r} to file the cards onto"
                ) from exc
        else:
            try:
                store.get_project(session, proposal.slug)
                raise NewProjectError(
                    f"a project {proposal.slug!r} already exists; ask for another name"
                )
            except store.NotFound:
                pass
    proposal.status = "approved"
    proposal.note("approved", "approved", by)
    save(home, proposal)
    if onto:
        try:
            with db.session() as session:
                project = store.get_project(session, onto)
                proposal.cards = _file_cards(session, project, proposal, settings, onto=True)
            proposal.project = onto
            proposal.status = "created"
            proposal.note("created", f"cards {proposal.cards} filed onto project {onto}", "prat")
            _note_skills(proposal, copy_skills(home, skills_from, onto))
        except Exception as exc:
            proposal.status = "proposed"
            proposal.error = f"filing the cards failed: {exc}"[:1000]
            proposal.note("failed", proposal.error, "prat")
        return save(home, proposal)
    try:
        path = create_repository(proposal, projects_root, remote)
        if make_database is not None:
            try:
                make_database(proposal.slug)
            except Exception as exc:  # the foundation card can still choose SQLite or ask
                proposal.note("warning", f"no project database was made: {exc}", "prat")
        with db.session() as session:
            client = store.get_client(session, proposal.client) if proposal.client else None
            project = store.add_project(
                session,
                slug=proposal.slug,
                checkout_path=path,
                agent_path=default_agent_path(path),
                spec=ProjectSpec(name=proposal.name, default_branch="main"),
                client=client,
            )
            proposal.cards = _file_cards(session, project, proposal, settings, onto=False)
        proposal.project = proposal.slug
        proposal.status = "created"
        proposal.note("created", f"project {proposal.slug} with cards {proposal.cards}", "prat")
        _note_skills(proposal, copy_skills(home, skills_from, proposal.slug))
    except Exception as exc:
        # Back to proposed, with the reason, so the person can fix the cause and approve again.
        proposal.status = "proposed"
        proposal.error = f"creating the project failed: {exc}"[:1000]
        proposal.note("failed", proposal.error, "prat")
    return save(home, proposal)


def _file_cards(
    session: Any, project: Any, proposal: Proposal, settings: Any, *, onto: bool
) -> list[int]:
    """One card built start to finish by one agent (new_project_build = "single", the default), or
    a card per milestone."""
    if getattr(settings, "new_project_build", "single") == "single":
        budget = getattr(settings, "new_project_build_budget_usd", None)
        return single_card(session, project, proposal, onto=onto, budget_usd=budget)
    return milestone_cards(session, project, proposal, settings, onto=onto)


def _note_skills(proposal: Proposal, names: list[str]) -> None:
    if names:
        proposal.note("skills", "skills given to the new project: " + ", ".join(names), "prat")


# Entry points for the CLI and the web app ----------------------------------------------------


def research_model(settings: Any) -> str:
    from prat.model_registry import Role, resolve_model
    from prat.overlay import load_overlay, overlay_path

    models = load_overlay(overlay_path(settings.home)).models_under(settings.models)
    return resolve_model(Role.RESEARCHER, settings_models=models)


def architect_model(settings: Any) -> str:
    from prat.model_registry import Role, resolve_model
    from prat.overlay import load_overlay, overlay_path

    models = load_overlay(overlay_path(settings.home)).models_under(settings.models)
    return resolve_model(Role.PLANNER, settings_models=models)


async def draft_for(settings: Any, db: Any, runtime: Any, proposal_id: str) -> Proposal:
    """Draft (or revise) a proposal with this installation's projects, house stack and model."""
    from prat import onboard, store

    with db.session() as session:
        neighbours = ecosystem(store.list_projects(session))
    return await draft(
        settings.home,
        proposal_id,
        runtime,
        neighbours=neighbours,
        house_stack=settings.new_project_stack,
        projects_root=onboard.projects_dir(settings),
        model=architect_model(settings),
        research=bool(getattr(settings, "new_project_research", False)),
        research_model=research_model(settings),
    )


def copy_skills(home: Path, template: str, slug: str) -> list[str]:
    """Give a new project the skills a template project has earned (``new_project_skills_from``),
    for example design and animation skills, so its agents carry them from the first card. A
    skill the new project already has is left alone. Returns the names copied."""
    import shutil

    from prat.crew import project_skills

    source, target = project_skills(home, template), project_skills(home, slug)
    if not template or template == slug or not source.is_dir():
        return []
    copied = []
    for skill in sorted(source.iterdir()):
        if skill.name.startswith(template) or not (skill / "SKILL.md").is_file():
            continue  # a skill named for the template project is about that project only
        if not (target / skill.name).exists():
            shutil.copytree(skill, target / skill.name)
            copied.append(skill.name)
    return copied


def create_for(
    settings: Any, db: Any, proposal_id: str, by: str = "person", onto: str | None = None
) -> Proposal:
    """Approve a proposal with this installation's projects folder, remote command and database."""
    from prat import onboard
    from prat.setup_agent import create_project_database

    return create(
        settings.home,
        proposal_id,
        db=db,
        settings=settings,
        projects_root=onboard.projects_dir(settings),
        remote=settings.new_project_remote,
        make_database=lambda slug: create_project_database(settings, slug),
        by=by,
        onto=onto,
        skills_from=getattr(settings, "new_project_skills_from", "") or "",
    )
