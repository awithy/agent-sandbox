from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_sandbox.config import ConfigError, resolve_named_sandbox_config
from agent_sandbox.credentials import (
    CredentialError,
    copy_credentials,
    export_credentials,
    runtime_credential_env,
    runtime_credential_mounts,
    select_credential_sources,
)
from agent_sandbox.lifecycle import prepare_named_sandbox
from agent_sandbox.state import StatePaths


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_configured_credential_sources_resolve_relative_to_project_dir(tmp_path: Path):
    project_dir = tmp_path / "project"
    source = project_dir / "pi-auth"
    source.mkdir(parents=True)
    (source / "token.json").write_text("secret", encoding="utf-8")
    project = write_yaml(
        project_dir / "agent-sandbox.yaml",
        {"sandboxes": {"dev": {"credentials": {"mode": "copy", "sources": ["pi-auth"]}}}},
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    sources = select_credential_sources(resolved.config, project_dir=resolved.project_dir)
    assert [item.path for item in sources] == [source.resolve()]
    assert not sources[0].discovered


def test_copy_credentials_copies_contents_without_mutating_host_source(tmp_path: Path):
    host_source = tmp_path / "host-pi"
    host_source.mkdir()
    token = host_source / "token.json"
    token.write_text("host-secret", encoding="utf-8")
    token.chmod(0o600)
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")

    result = copy_credentials(
        {"credentials": {"mode": "copy", "sources": [str(host_source)]}},
        instance,
        project_dir=tmp_path,
    )

    copied = instance.credentials_dir / "token.json"
    assert result.copied_count == 1
    assert copied.read_text(encoding="utf-8") == "host-secret"
    copied.write_text("sandbox-secret", encoding="utf-8")
    assert token.read_text(encoding="utf-8") == "host-secret"
    assert (copied.stat().st_mode & 0o777) == 0o600


def test_configured_missing_credential_source_fails_but_discovery_missing_is_noop(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")

    with pytest.raises(CredentialError, match="credential source does not exist"):
        copy_credentials(
            {"credentials": {"mode": "copy", "sources": [str(tmp_path / "missing")]}},
            instance,
            project_dir=tmp_path,
        )

    result = copy_credentials(
        {"credentials": {"mode": "copy"}},
        instance,
        project_dir=tmp_path,
        home_dir=tmp_path / "empty-home",
    )
    assert result.copied_count == 0


def test_credential_runtime_mounts_and_env_include_sessions(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")
    config = {"credentials": {"mode": "copy"}, "sessions": {"persist": True}}

    mounts = runtime_credential_mounts(config, instance)
    env = runtime_credential_env(config)

    assert [mount.source for mount in mounts] == [instance.credentials_dir, instance.pi_sessions_dir]
    assert [mount.target for mount in mounts] == ["/home/agent/.pi", "/home/agent/.pi/sessions"]
    assert all(not mount.read_only for mount in mounts)
    assert env["PI_HOME"] == "/home/agent/.pi"


def test_auth_export_requires_explicit_destination_and_copies_from_sandbox(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")
    (instance.credentials_dir / "token.json").write_text("sandbox-secret", encoding="utf-8")
    destination = tmp_path / "exported"

    with pytest.raises(CredentialError, match="export_destination"):
        export_credentials({"credentials": {"mode": "copy"}}, instance)

    result = export_credentials(
        {"credentials": {"mode": "copy", "export_destination": str(destination)}},
        instance,
    )

    assert result.copied_count == 1
    assert (destination / "token.json").read_text(encoding="utf-8") == "sandbox-secret"


def test_prepare_named_sandbox_copies_credentials_and_audits_without_secret_values(tmp_path: Path):
    source = tmp_path / "pi-auth"
    source.mkdir()
    (source / "token.txt").write_text("super-secret-token", encoding="utf-8")
    project = write_yaml(
        tmp_path / "project" / "agent-sandbox.yaml",
        {"sandboxes": {"dev": {"credentials": {"mode": "copy", "sources": [str(source)]}}}},
    )

    instance = prepare_named_sandbox(
        "dev",
        state_paths=StatePaths.for_home(tmp_path / "home"),
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert (instance.credentials_dir / "token.txt").read_text(encoding="utf-8") == "super-secret-token"
    events = (instance.log_dir / "events.log").read_text(encoding="utf-8")
    assert "credentials.copy" in events
    assert "super-secret-token" not in events


def test_credential_config_validation_rejects_unsafe_targets(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"sandboxes": {"dev": {"credentials": {"mode": "copy", "container_path": "relative"}}}},
    )

    with pytest.raises(ConfigError, match="credentials.container_path"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )
