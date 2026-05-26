from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from agent_sandbox.docker import DockerClient, container_name, network_name
from agent_sandbox.lifecycle import prepare_named_sandbox, remove_named_sandbox, run_ephemeral, start_named_sandbox, stop_named_sandbox
from agent_sandbox.state import StatePaths

pytestmark = pytest.mark.integration

if os.environ.get("AGENT_SANDBOX_RUN_DOCKER_TESTS") != "1":
    pytest.skip(
        "set AGENT_SANDBOX_RUN_DOCKER_TESTS=1 to run Docker integration tests",
        allow_module_level=True,
    )


BUSYBOX_IMAGE = "busybox:1.36"
TEST_IMAGE = "agent-sandbox/integration-smoke:pytest"


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        text=True,
        capture_output=True,
        check=check,
    )


@pytest.fixture(scope="session", autouse=True)
def docker_rootless_available() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker CLI is not installed")

    info = _docker("info", check=False)
    if info.returncode != 0:
        pytest.skip(f"Docker daemon is not available: {info.stderr.strip() or info.stdout.strip()}")

    security = _docker("info", "--format", "{{json .SecurityOptions}}", check=False)
    security_text = (security.stdout + security.stderr).lower()
    if "rootless" not in security_text:
        pytest.skip("Docker integration tests require a rootless Docker daemon")


@pytest.fixture(scope="session")
def docker_test_image(tmp_path_factory: pytest.TempPathFactory) -> str:
    if _docker("image", "inspect", BUSYBOX_IMAGE, check=False).returncode != 0:
        pulled = _docker("pull", BUSYBOX_IMAGE, check=False)
        if pulled.returncode != 0:
            pytest.skip(f"could not pull {BUSYBOX_IMAGE}: {pulled.stderr.strip() or pulled.stdout.strip()}")

    context = tmp_path_factory.mktemp("docker-smoke-image")
    (context / "Dockerfile").write_text(
        f"""
FROM {BUSYBOX_IMAGE}
COPY tinyproxy /usr/local/bin/tinyproxy
COPY tmux /usr/local/bin/tmux
RUN chmod 0755 /usr/local/bin/tinyproxy /usr/local/bin/tmux \\
    && mkdir -p /home/agent/.pi/sessions /workspace \\
    && chmod -R 0777 /home/agent /workspace
WORKDIR /workspace
ENTRYPOINT []
""".lstrip(),
        encoding="utf-8",
    )
    (context / "tinyproxy").write_text("#!/bin/sh\nwhile true; do sleep 3600; done\n", encoding="utf-8")
    (context / "tmux").write_text("#!/bin/sh\nwhile true; do sleep 3600; done\n", encoding="utf-8")

    _docker("build", "-t", TEST_IMAGE, str(context))
    yield TEST_IMAGE
    _docker("image", "rm", "-f", TEST_IMAGE, check=False)


@pytest.fixture()
def isolated_paths(tmp_path: Path) -> StatePaths:
    return StatePaths(
        data_root=tmp_path / "data",
        state_root=tmp_path / "state",
        config_root=tmp_path / "config",
    )


def _write_project_config(path: Path, config: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return path


def _cleanup_instance(kind: str, identifier: str) -> None:
    for role in ("main", "proxy"):
        _docker("rm", "-f", container_name(kind, identifier, role=role), check=False)
    _docker("network", "rm", network_name(kind, identifier), check=False)


def _cleanup_runs(paths: StatePaths) -> None:
    runs_root = paths.data_root / "runs"
    if not runs_root.exists():
        return
    for run_dir in runs_root.iterdir():
        if run_dir.is_dir():
            _cleanup_instance("run", run_dir.name)


def _inspect_container(name: str) -> dict:
    result = _docker("inspect", name)
    return json.loads(result.stdout)[0]


def test_ephemeral_run_executes_command_and_retains_artifacts(
    tmp_path: Path,
    isolated_paths: StatePaths,
    docker_test_image: str,
) -> None:
    project = _write_project_config(
        tmp_path / "project" / "agent-sandbox.yaml",
        {
            "image": docker_test_image,
            "credentials": {"mode": "none"},
            "sessions": {"persist": False},
        },
    )

    try:
        exit_code = run_ephemeral(
            None,
            profiles=[],
            command=["sh", "-c", "echo integration-ok; exit 7"],
            state_paths=isolated_paths,
            docker_client=DockerClient(),
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )

        assert exit_code == 7
        run_dir = next((isolated_paths.data_root / "runs").iterdir())
        run = isolated_paths.run(run_dir.name)
        assert (run.metadata_path).exists()
        assert (run.effective_config_path).exists()
        assert "integration-ok" in (run.log_dir / "command.log").read_text(encoding="utf-8")
        assert json.loads((run.log_dir / "exit-status.json").read_text(encoding="utf-8"))["exit_code"] == 7
        assert _docker("container", "inspect", container_name("run", run.identifier), check=False).returncode != 0
        assert _docker("network", "inspect", network_name("run", run.identifier), check=False).returncode != 0
    finally:
        _cleanup_runs(isolated_paths)


def test_named_sandbox_start_stop_uses_hardened_container_flags(
    tmp_path: Path,
    isolated_paths: StatePaths,
    docker_test_image: str,
) -> None:
    sandbox = "it-smoke"
    _cleanup_instance("sandbox", sandbox)
    project = _write_project_config(
        tmp_path / "project" / "agent-sandbox.yaml",
        {
            "image": docker_test_image,
            "credentials": {"mode": "none"},
            "sessions": {"persist": False},
            "sandboxes": {sandbox: {}},
        },
    )

    try:
        instance = prepare_named_sandbox(
            sandbox,
            state_paths=isolated_paths,
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )
        start_named_sandbox(sandbox, state_paths=isolated_paths, docker_client=DockerClient())

        main = container_name("sandbox", sandbox)
        inspected = _inspect_container(main)
        host_config = inspected["HostConfig"]
        assert inspected["State"]["Running"] is True
        assert "ALL" in host_config.get("CapDrop", [])
        assert "no-new-privileges" in " ".join(host_config.get("SecurityOpt") or [])
        assert host_config["NetworkMode"] == network_name("sandbox", sandbox)
        assert host_config["NetworkMode"] != "host"
        assert inspected["Config"].get("User") == "1000:1000"

        stop_named_sandbox(sandbox, state_paths=isolated_paths, docker_client=DockerClient())
        assert instance.data_dir.exists()
        assert instance.log_dir.exists()
    finally:
        try:
            remove_named_sandbox(sandbox, state_paths=isolated_paths, docker_client=DockerClient(), delete_state=True)
        except Exception:
            pass
        _cleanup_instance("sandbox", sandbox)
