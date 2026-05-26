from __future__ import annotations

from pathlib import Path

import pytest

from agent_sandbox.config import ConfigError, resolve_mounts, resolve_named_sandbox_config
from agent_sandbox.docker import DockerBindMount


def write_project_config(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_relative_mount_sources_resolve_against_project_config_dir_not_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project_dir = tmp_path / "project"
    workspace = project_dir / "workspace"
    workspace.mkdir(parents=True)
    other_cwd = tmp_path / "other-cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    config = write_project_config(
        project_dir / "agent-sandbox.yaml",
        """
sandboxes:
  dev:
    mounts:
      - name: workspace
        source: workspace
        target: /workspace
        mode: rw
""",
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=config,
    )

    assert resolved.config["mounts"][0]["source"] == str(workspace.resolve())


def test_mount_validation_rejects_missing_required_fields(tmp_path: Path):
    project = write_project_config(
        tmp_path / "agent-sandbox.yaml",
        """
sandboxes:
  dev:
    mounts:
      - source: .
        target: /workspace
""",
    )

    with pytest.raises(ConfigError, match=r"mounts\[0\]\.mode"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )


def test_mount_validation_rejects_invalid_modes(tmp_path: Path):
    project = write_project_config(
        tmp_path / "agent-sandbox.yaml",
        """
sandboxes:
  dev:
    mounts:
      - source: .
        target: /workspace
        mode: write
""",
    )

    with pytest.raises(ConfigError, match=r"mounts\[0\]\.mode"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )


def test_mount_validation_rejects_host_home_directory_by_default(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()

    with pytest.raises(ConfigError, match="host home directory"):
        resolve_mounts(
            [{"source": str(home), "target": "/host-home", "mode": "ro"}],
            project_dir=tmp_path,
            home_dir=home,
        )


def test_mount_validation_allows_home_directory_only_with_explicit_opt_in(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()

    mounts = resolve_mounts(
        [{"source": str(home), "target": "/host-home", "mode": "ro", "allow_home": True}],
        project_dir=tmp_path,
        home_dir=home,
    )

    assert mounts == [DockerBindMount(source=home.resolve(), target="/host-home", read_only=True)]


def test_mount_validation_rejects_docker_socket_mounts(tmp_path: Path):
    docker_sock = tmp_path / "docker.sock"
    docker_sock.touch()

    with pytest.raises(ConfigError, match="Docker socket"):
        resolve_mounts(
            [{"source": str(docker_sock), "target": "/var/run/docker.sock", "mode": "ro"}],
            project_dir=tmp_path,
            home_dir=tmp_path / "home",
        )


def test_mount_validation_rejects_missing_host_source_paths(tmp_path: Path):
    with pytest.raises(ConfigError, match="does not exist"):
        resolve_mounts(
            [{"source": "missing", "target": "/workspace", "mode": "ro"}],
            project_dir=tmp_path,
            home_dir=tmp_path / "home",
        )


def test_valid_mounts_render_docker_bind_arguments_with_read_only_marker(tmp_path: Path):
    source = tmp_path / "workspace"
    source.mkdir()

    mounts = resolve_mounts(
        [{"source": str(source), "target": "/workspace", "mode": "ro"}],
        project_dir=tmp_path,
        home_dir=tmp_path / "home",
    )

    assert mounts[0].to_mount_flag() == f"type=bind,src={source.resolve()},dst=/workspace,readonly"
    assert mounts[0].as_docker_args() == ["--mount", mounts[0].to_mount_flag()]


def test_read_write_mount_rendering_omits_readonly_marker(tmp_path: Path):
    source = tmp_path / "workspace"
    source.mkdir()

    mounts = resolve_mounts(
        [{"source": str(source), "target": "/workspace", "mode": "rw"}],
        project_dir=tmp_path,
        home_dir=tmp_path / "home",
    )

    assert mounts[0].to_mount_flag() == f"type=bind,src={source.resolve()},dst=/workspace"
