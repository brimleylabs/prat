"""How the builder is told to test: focused tests while working when PRAT runs the gates as it
finishes, setup once rather than before every run, the old instruction when PRAT does not."""

from prat.domain import Autonomy
from prat.engine.prompts import builder_system_prompt
from prat.projects import ProjectSpec

SPEC = ProjectSpec.model_validate(
    {
        "name": "demo",
        "commands": {"setup": ["sh", ".prat/setup.sh"], "test": ["python", "-m", "pytest"]},
        "verify": {"gates": ["test"]},
    }
)


def prompt(finish_checks: bool) -> str:
    return builder_system_prompt(
        title="t", goal="g", acceptance_criteria="- a", spec=SPEC, autonomy=Autonomy.MEDIUM,
        finish_checks=finish_checks,
    )  # fmt: skip


def test_with_finish_checks_the_builder_runs_focused_tests():
    text = prompt(True)
    assert "run the tests for the code you changed" in text
    assert "PRAT runs the project's gates (test) itself" in text
    assert "Before you finish, run the project's test command" not in text


def test_setup_runs_once_not_before_every_test():
    text = prompt(True)
    assert "`sh .prat/setup.sh`) once" in text and "only after you change dependency" in text


def test_without_finish_checks_the_builder_still_runs_the_suite():
    text = prompt(False)
    assert "Before you finish, run the project's test command (`python -m pytest`)" in text
    assert "PRAT runs the project's gates" not in text
