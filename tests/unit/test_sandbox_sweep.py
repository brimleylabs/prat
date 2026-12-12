from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from prat.sandbox import sweep

shell_docker = pytest.mark.skipif(
    sys.platform == "win32", reason="the fake docker is a shell script"
)


def fake_docker(tmp_path: Path, labels: list[str], networks: list[str]) -> tuple[str, Path]:
    calls = tmp_path / "calls"
    script = tmp_path / "docker"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {calls}\n'
        'case "$1 $2" in\n'
        f'  "ps -a") printf "{chr(10).join(labels)}\\n";;\n'
        f'  "network ls") printf "{chr(10).join(networks)}\\n";;\n'
        '  "ps -aq") echo c1;;\n'
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script), calls


@shell_docker
def test_sweep_removes_leftovers_but_not_running_or_kept_sandboxes(tmp_path: Path) -> None:
    docker, calls = fake_docker(
        tmp_path,
        ["prat-kennel-card-51", "prat-kennel-card-53", "prat-kennel-card-2147483647", ""],
        ["bridge", "prat-kennel-card-51-net", "prat-kennel-card-53-net", "prat-hearth-card-0-net"],
    )
    removed = sweep(docker, active={53})
    assert removed == ["prat-hearth-card-0", "prat-kennel-card-51"]
    log = calls.read_text()
    assert "network rm prat-kennel-card-51-net" in log
    assert "network rm prat-hearth-card-0-net" in log
    assert "card-53" not in log.split("network ls")[-1]
    assert "2147483647" not in log.split("network ls")[-1]


def test_sweep_does_nothing_when_docker_fails(tmp_path: Path) -> None:
    assert sweep(str(tmp_path / "missing-docker"), active=set()) == []


@shell_docker
def test_sweep_asks_again_before_each_removal_and_skips_the_card_just_ended(tmp_path: Path) -> None:
    docker, calls = fake_docker(
        tmp_path,
        ["prat-a-card-1", "prat-a-card-2", "prat-a-card-3"],
        ["prat-a-card-1-net", "prat-a-card-2-net", "prat-a-card-3-net"],
    )
    running: set[int] = set()

    def active() -> set[int]:
        running.add(3)  # card 3 starts a new run while the sweep works
        return running

    assert sweep(docker, active, skip=(2,)) == ["prat-a-card-1"]
    assert "card-2-net" not in calls.read_text().split("network ls")[-1]
    assert "card-3-net" not in calls.read_text().split("network ls")[-1]
