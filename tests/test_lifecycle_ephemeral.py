from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from agent_sandbox.audit import list_events
from agent_sandbox.docker import container_name
from agent_sandbox.lifecycle import run_ephemeral
from agent_sandbox.state import StatePaths


class FakeDocker:
    def __init__(self, *, exit_code: int = 0, fail_run: bool = False, fail_first_network_create: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.exit_code = exit_code
        self.fail_run = fail_run
        self.fail_first_network_create = fail_first_network_create
        self.run_plans = []

    def network_create(self, name: str, *, internal: bool = False):
        self.calls.append(["network_create", name, str(internal)])
        if self.fail_first_network_create:
            self.fail_first_network_create = False
            raise RuntimeError(f"failed to create {name}")

    def network_connect(self, network: str, container: str, *, aliases=()):
        self.calls.append(["network_connect", network, container, ",".join(aliases)])

    def create_container(self, plan):
        self.calls.append(["create_container", plan.name])

    def start_container(self, name: str):
        self.calls.append(["start_container", name])

    def remove_container(self, name: str, *, force: bool = False):
        self.calls.append(["remove_container", name, str(force)])

    def network_remove(self, name: str):
        self.calls.append(["network_remove", name])

    def run_container_with_logging(self, plan, *, log_path: Path) -> int:
        self.calls.append(["run_container_with_logging", plan.name, *plan.command])
        self.run_plans.append(plan)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write("captured output\n")
        if self.fail_run:
            raise RuntimeError("boom")
        return self.exit_code


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_ephemeral_run_orchestrates_command_and_propagates_exit_code(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "image": "agent-sandbox/base:test",
            "credentials": {"mode": "none"},
            "runs": {"ci": {"env": {"CI": "1"}}},
        },
    )
    paths = StatePaths.for_home(tmp_path / "home")
    docker = FakeDocker(exit_code=17)

    exit_code = run_ephemeral(
        "ci",
        profiles=[],
        command=["python", "-c", "raise SystemExit(17)"],
        state_paths=paths,
        docker_client=docker,
        host_config_path=tmp_path / "missing.yaml",
        project_config_path=project,
    )

    assert exit_code == 17
    runs = sorted((paths.data_root / "runs").iterdir())
    assert len(runs) == 1
    run_id = runs[0].name
    main = container_name("run", run_id)
    assert docker.calls[:6] == [
        ["network_create", f"agent-sandbox-run-{run_id}-internal", "True"],
        ["network_create", f"agent-sandbox-run-{run_id}-egress", "False"],
        ["create_container", f"agent-sandbox-run-{run_id}-proxy"],
        ["network_connect", f"agent-sandbox-run-{run_id}-egress", f"agent-sandbox-run-{run_id}-proxy", ""],
        ["start_container", f"agent-sandbox-run-{run_id}-proxy"],
        ["run_container_with_logging", main, "python", "-c", "raise SystemExit(17)"],
    ]
    assert ["remove_container", main, "True"] in docker.calls
    assert ["remove_container", f"agent-sandbox-run-{run_id}-proxy", "True"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}-egress"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}-internal"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}"] in docker.calls
    assert docker.calls.index(["network_remove", f"agent-sandbox-run-{run_id}-egress"]) < docker.calls.index(["network_remove", f"agent-sandbox-run-{run_id}-internal"])
    assert docker.calls.index(["network_remove", f"agent-sandbox-run-{run_id}-internal"]) < docker.calls.index(["network_remove", f"agent-sandbox-run-{run_id}"])
    assert docker.run_plans[0].command == ("python", "-c", "raise SystemExit(17)")
    assert docker.run_plans[0].network == f"agent-sandbox-run-{run_id}-internal"
    assert docker.run_plans[0].env["CI"] == "1"

    instance_log = paths.run(run_id).log_dir
    assert "captured output" in (instance_log / "command.log").read_text(encoding="utf-8")
    assert json.loads((instance_log / "exit-status.json").read_text(encoding="utf-8"))["exit_code"] == 17
    actions = [event["action"] for event in list_events(paths.run(run_id))]
    assert "run.start" in actions
    assert "run.cleanup" in actions


def test_ephemeral_run_cleans_up_when_command_runner_fails(tmp_path: Path):
    project = write_yaml(tmp_path / "agent-sandbox.yaml", {"credentials": {"mode": "none"}})
    paths = StatePaths.for_home(tmp_path / "home")
    docker = FakeDocker(fail_run=True)

    with pytest.raises(RuntimeError, match="boom"):
        run_ephemeral(
            None,
            profiles=[],
            command=["false"],
            state_paths=paths,
            docker_client=docker,
            host_config_path=tmp_path / "missing.yaml",
            project_config_path=project,
        )

    run_id = next((paths.data_root / "runs").iterdir()).name
    main = container_name("run", run_id)
    assert ["remove_container", main, "True"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}-egress"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}-internal"] in docker.calls
    assert ["network_remove", f"agent-sandbox-run-{run_id}"] in docker.calls


def test_ephemeral_network_start_failure_is_audited_and_cleaned_up(tmp_path: Path):
    project = write_yaml(tmp_path / "agent-sandbox.yaml", {"credentials": {"mode": "none"}})
    paths = StatePaths.for_home(tmp_path / "home")
    docker = FakeDocker(fail_first_network_create=True)

    with pytest.raises(RuntimeError, match="failed to create"):
        run_ephemeral(
            None,
            profiles=[],
            command=["true"],
            state_paths=paths,
            docker_client=docker,
            host_config_path=tmp_path / "missing.yaml",
            project_config_path=project,
        )

    run_id = next((paths.data_root / "runs").iterdir()).name
    events = list_events(paths.run(run_id))
    assert any(event["action"] == "run.start" and event["status"] == "failed" for event in events)
    assert ["network_remove", f"agent-sandbox-run-{run_id}"] in docker.calls


def test_ephemeral_run_requires_command(tmp_path: Path):
    with pytest.raises(Exception, match="command is required"):
        run_ephemeral(None, profiles=[], command=[], state_paths=StatePaths.for_home(tmp_path / "home"))
