from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_sandbox.audit import list_events
from agent_sandbox.docker import container_name
from agent_sandbox.lifecycle import (
    attach_named_sandbox,
    list_sandboxes,
    remove_named_sandbox,
    start_named_sandbox,
    status_named_sandbox,
    stop_named_sandbox,
    prepare_named_sandbox,
)
from agent_sandbox.state import StatePaths


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.existing: set[str] = set()
        self.running: set[str] = set()
        self.created_plans = []

    def network_create(self, name: str, *, internal: bool = False):
        self.calls.append(["network_create", name, str(internal)])

    def network_connect(self, network: str, container: str, *, aliases=()):
        self.calls.append(["network_connect", network, container, ",".join(aliases)])

    def create_container(self, plan):
        self.calls.append(["create_container", plan.name])
        self.created_plans.append(plan)
        self.existing.add(plan.name)

    def start_container(self, name: str):
        self.calls.append(["start_container", name])
        self.existing.add(name)
        self.running.add(name)

    def remove_container(self, name: str, *, force: bool = False):
        self.calls.append(["remove_container", name, str(force)])
        self.existing.discard(name)
        self.running.discard(name)

    def network_remove(self, name: str):
        self.calls.append(["network_remove", name])

    def attach_tmux(self, container: str):
        self.calls.append(["attach_tmux", container])

    def container_exists(self, name: str) -> bool:
        self.calls.append(["container_exists", name])
        return name in self.existing

    def container_running(self, name: str) -> bool:
        self.calls.append(["container_running", name])
        return name in self.running


class FailingNetworkDocker(FakeDocker):
    def __init__(self, *, fail_on: str) -> None:
        super().__init__()
        self.fail_on = fail_on

    def network_create(self, name: str, *, internal: bool = False):
        super().network_create(name, internal=internal)
        if name == self.fail_on:
            raise RuntimeError(f"failed to create {name}")

    def network_remove(self, name: str):
        super().network_remove(name)
        if name == self.fail_on:
            raise RuntimeError(f"failed to remove {name}")


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_interactive_start_orchestration_order_and_main_container_plan(tmp_path: Path):
    workspace = tmp_path / "project" / "workspace"
    workspace.mkdir(parents=True)
    project = write_yaml(
        tmp_path / "project" / "agent-sandbox.yaml",
        {
            "image": "agent-sandbox/base:test",
            "env": {"FOO": "bar"},
            "http_allowlist": ["api.example.com"],
            "mounts": [{"source": "workspace", "target": "/workspace", "mode": "rw"}],
            "credentials": {"mode": "none"},
            "sandboxes": {"dev": {}},
        },
    )
    paths = StatePaths.for_home(tmp_path / "home")
    prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    docker = FakeDocker()

    assert start_named_sandbox("dev", state_paths=paths, docker_client=docker) == 0

    main = container_name("sandbox", "dev")
    assert docker.calls[:9] == [
        ["network_create", "agent-sandbox-sandbox-dev-internal", "True"],
        ["network_create", "agent-sandbox-sandbox-dev-egress", "False"],
        ["create_container", "agent-sandbox-sandbox-dev-proxy"],
        ["network_connect", "agent-sandbox-sandbox-dev-egress", "agent-sandbox-sandbox-dev-proxy", ""],
        ["start_container", "agent-sandbox-sandbox-dev-proxy"],
        ["container_exists", main],
        ["create_container", main],
        ["container_running", main],
        ["start_container", main],
    ]
    main_plan = next(plan for plan in docker.created_plans if plan.name == main)
    assert main_plan.network == "agent-sandbox-sandbox-dev-internal"
    assert "HTTP_PROXY" in main_plan.env
    events = [event["action"] for event in list_events(paths.named_sandbox("dev"))]
    assert "sandbox.start" in events


def test_interactive_start_orchestrates_service_sidecars_before_main(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "credentials": {"mode": "none"},
            "sandboxes": {
                "dev": {
                    "services": [
                        {
                            "name": "dev-postgres",
                            "host": "db.internal",
                            "port": 5432,
                            "sandbox_endpoint": "postgres",
                            "sandbox_port": 5432,
                        }
                    ]
                }
            },
        },
    )
    paths = StatePaths.for_home(tmp_path / "home")
    prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    docker = FakeDocker()

    start_named_sandbox("dev", state_paths=paths, docker_client=docker)

    main = container_name("sandbox", "dev")
    assert docker.calls[:12] == [
        ["network_create", "agent-sandbox-sandbox-dev-internal", "True"],
        ["network_create", "agent-sandbox-sandbox-dev-egress", "False"],
        ["create_container", "agent-sandbox-sandbox-dev-proxy"],
        ["network_connect", "agent-sandbox-sandbox-dev-egress", "agent-sandbox-sandbox-dev-proxy", ""],
        ["start_container", "agent-sandbox-sandbox-dev-proxy"],
        ["create_container", "agent-sandbox-sandbox-dev-svc-dev-postgres"],
        ["network_connect", "agent-sandbox-sandbox-dev-egress", "agent-sandbox-sandbox-dev-svc-dev-postgres", ""],
        ["start_container", "agent-sandbox-sandbox-dev-svc-dev-postgres"],
        ["container_exists", main],
        ["create_container", main],
        ["container_running", main],
        ["start_container", main],
    ]


def test_start_failure_emits_failed_audit_event(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"credentials": {"mode": "none"}, "sandboxes": {"dev": {}}},
    )
    paths = StatePaths.for_home(tmp_path / "home")
    instance = prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    docker = FailingNetworkDocker(fail_on="agent-sandbox-sandbox-dev-internal")

    with pytest.raises(RuntimeError, match="failed to create"):
        start_named_sandbox("dev", state_paths=paths, docker_client=docker)

    failed = [event for event in list_events(instance) if event["action"] == "sandbox.start" and event["status"] == "failed"]
    assert failed
    assert failed[-1]["details"] == {"error_type": "RuntimeError", "name": "dev"}


def test_stop_and_rm_attempt_legacy_network_cleanup_best_effort(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"credentials": {"mode": "none"}, "sandboxes": {"dev": {}}},
    )
    paths = StatePaths.for_home(tmp_path / "home")
    prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    stop_docker = FailingNetworkDocker(fail_on="agent-sandbox-sandbox-dev")
    rm_docker = FailingNetworkDocker(fail_on="agent-sandbox-sandbox-dev")

    stop_named_sandbox("dev", state_paths=paths, docker_client=stop_docker)
    remove_named_sandbox("dev", state_paths=paths, docker_client=rm_docker)

    assert ["network_remove", "agent-sandbox-sandbox-dev-egress"] in stop_docker.calls
    assert ["network_remove", "agent-sandbox-sandbox-dev-internal"] in stop_docker.calls
    assert stop_docker.calls[-1] == ["network_remove", "agent-sandbox-sandbox-dev"]
    assert rm_docker.calls[-1] == ["network_remove", "agent-sandbox-sandbox-dev"]


def test_attach_stop_and_rm_preserve_state_by_default(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"credentials": {"mode": "none"}, "sandboxes": {"dev": {}}},
    )
    paths = StatePaths.for_home(tmp_path / "home")
    instance = prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    docker = FakeDocker()

    attach_named_sandbox("dev", state_paths=paths, docker_client=docker)
    stop_named_sandbox("dev", state_paths=paths, docker_client=docker)
    remove_named_sandbox("dev", state_paths=paths, docker_client=docker)

    main = container_name("sandbox", "dev")
    assert ["attach_tmux", main] in docker.calls
    assert ["remove_container", main, "True"] in docker.calls
    assert instance.data_dir.exists()
    assert instance.log_dir.exists()


def test_rm_delete_state_requires_explicit_flag(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"credentials": {"mode": "none"}, "sandboxes": {"dev": {}}},
    )
    paths = StatePaths.for_home(tmp_path / "home")
    instance = prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)

    remove_named_sandbox("dev", state_paths=paths, docker_client=FakeDocker(), delete_state=True)

    assert not instance.data_dir.exists()
    assert not instance.log_dir.exists()


def test_list_and_status_report_named_sandboxes(tmp_path: Path, capsys):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"credentials": {"mode": "none"}, "sandboxes": {"dev": {}, "qa": {}}},
    )
    paths = StatePaths.for_home(tmp_path / "home")
    prepare_named_sandbox("dev", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)
    prepare_named_sandbox("qa", state_paths=paths, host_config_path=tmp_path / "missing.yaml", project_config_path=project)

    list_sandboxes(state_paths=paths)
    status_named_sandbox("dev", state_paths=paths, docker_client=FakeDocker())

    output = capsys.readouterr().out
    assert "dev" in output
    assert "qa" in output
    assert "container:" in output
