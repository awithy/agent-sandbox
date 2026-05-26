from __future__ import annotations

from pathlib import Path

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

    def network_create(self, name: str):
        self.calls.append(["network_create", name])

    def create_container(self, plan):
        self.calls.append(["create_container", plan.name])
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
    assert docker.calls[:7] == [
        ["network_create", "agent-sandbox-sandbox-dev"],
        ["create_container", "agent-sandbox-sandbox-dev-proxy"],
        ["start_container", "agent-sandbox-sandbox-dev-proxy"],
        ["container_exists", main],
        ["create_container", main],
        ["container_running", main],
        ["start_container", main],
    ]
    events = [event["action"] for event in list_events(paths.named_sandbox("dev"))]
    assert "sandbox.start" in events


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
