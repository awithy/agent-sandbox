from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_sandbox.config import (
    ConfigError,
    ConfigOverrides,
    merge_config,
    resolve_ephemeral_run_config,
    resolve_named_sandbox_config,
    write_effective_config,
)
from agent_sandbox.lifecycle import prepare_named_sandbox
from agent_sandbox.state import StatePaths


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_config_source_precedence_for_scalars_and_maps(tmp_path: Path):
    host = write_yaml(
        tmp_path / "host.yaml",
        {
            "retention": {"days": 20},
            "env": {"FROM_HOST": "yes", "SHARED": "host"},
            "sandboxes": {"dev": {"image": "host-image"}},
        },
    )
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "retention": {"days": 10},
            "env": {"FROM_PROJECT": "yes", "SHARED": "project"},
            "sandboxes": {"dev": {"image": "project-image"}},
        },
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=host,
        project_config_path=project,
        cli_overrides=ConfigOverrides(values={"retention": {"days": 5}}),
    )

    assert resolved.config["retention"]["days"] == 5
    assert resolved.config["image"] == "project-image"
    assert resolved.config["env"] == {
        "FROM_HOST": "yes",
        "FROM_PROJECT": "yes",
        "SHARED": "project",
    }
    assert resolved.config["credentials"]["mode"] == "copy"


def test_profiles_merge_in_selected_order_and_allowlist_dedupes(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "http_allowlist": ["common.example"],
            "profiles": {
                "one": {"http_allowlist": ["api.example", "common.example"], "env": {"ORDER": "one"}},
                "two": {"http_allowlist": ["cdn.example", "api.example"], "env": {"ORDER": "two"}},
            },
            "sandboxes": {
                "dev": {
                    "profiles": ["one", "two"],
                    "http_allowlist": ["dev.example", "cdn.example"],
                }
            },
        },
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["selected_profiles"] == ["one", "two"]
    assert resolved.config["http_allowlist"] == [
        "common.example",
        "api.example",
        "cdn.example",
        "dev.example",
    ]
    assert resolved.config["env"]["ORDER"] == "two"


def test_named_object_lists_merge_by_name_without_mutating_sources():
    base = {
        "mounts": [
            {"name": "project", "source": ".", "target": "/workspace", "mode": "ro", "label": "base"},
            {"source": "/tmp/ref", "target": "/ref", "mode": "ro"},
        ]
    }
    override = {
        "mounts": [
            {"name": "project", "mode": "rw"},
            {"name": "cache", "source": "/tmp/cache", "target": "/cache", "mode": "rw"},
        ]
    }

    merged = merge_config(base, override)

    assert merged["mounts"] == [
        {"name": "project", "source": ".", "target": "/workspace", "mode": "rw", "label": "base"},
        {"source": "/tmp/ref", "target": "/ref", "mode": "ro"},
        {"name": "cache", "source": "/tmp/cache", "target": "/cache", "mode": "rw"},
    ]
    assert base["mounts"][0]["mode"] == "ro"


def test_service_rules_validate_design_shape(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "sandboxes": {
                "dev": {
                    "services": [
                        {
                            "name": "dev-postgres",
                            "host": "127.0.0.1",
                            "port": 5432,
                            "sandbox_endpoint": "dev-postgres",
                            "sandbox_port": 5432,
                            "enabled": True,
                        }
                    ]
                }
            }
        },
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["services"][0]["sandbox_endpoint"] == "dev-postgres"


def test_validation_errors_include_actionable_key_path(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "sandboxes": {
                "dev": {
                    "mounts": [
                        {"name": "project", "source": ".", "target": "/workspace"},
                    ]
                }
            }
        },
    )

    with pytest.raises(ConfigError, match=r"mounts\[0\]\.mode"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )


def test_ephemeral_config_accepts_cli_profiles_after_run_profiles(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "profiles": {
                "base": {"http_allowlist": ["base.example"]},
                "cli": {"http_allowlist": ["cli.example"]},
            },
            "runs": {"nightly": {"profiles": ["base"]}},
        },
    )

    resolved = resolve_ephemeral_run_config(
        "nightly",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
        cli_overrides=ConfigOverrides(profiles=["cli"]),
    )

    assert resolved.config["selected_profiles"] == ["base", "cli"]
    assert resolved.config["http_allowlist"] == ["base.example", "cli.example"]


def test_http_policy_defaults_to_allowlist_with_private_denial(tmp_path: Path):
    project = write_yaml(tmp_path / "agent-sandbox.yaml", {"sandboxes": {"dev": {}}})

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["network"]["http"]["mode"] == "allowlist"
    assert resolved.config["network"]["http"]["deny_private"] is True
    assert resolved.config["http_allowlist"] == []


def test_legacy_http_allowlist_implies_allowlist_policy(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"sandboxes": {"dev": {"http_allowlist": ["api.example"]}}},
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["network"]["http"]["mode"] == "allowlist"
    assert resolved.config["network"]["http"]["deny_private"] is True
    assert resolved.config["http_allowlist"] == ["api.example"]


def test_explicit_http_open_and_none_modes_are_normalized(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "sandboxes": {
                "open": {"network": {"http": {"mode": "open"}}},
                "none": {"network": {"http": {"mode": "none", "deny_private": False}}},
            }
        },
    )

    open_config = resolve_named_sandbox_config(
        "open",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    ).config
    none_config = resolve_named_sandbox_config(
        "none",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    ).config

    assert open_config["network"]["http"] == {"mode": "open", "deny_private": True}
    assert none_config["network"]["http"] == {"mode": "none", "deny_private": False}


def test_http_policy_rejects_invalid_values(tmp_path: Path):
    invalid_mode = write_yaml(
        tmp_path / "invalid-mode.yaml",
        {"sandboxes": {"dev": {"network": {"http": {"mode": "maybe"}}}}},
    )
    invalid_deny = write_yaml(
        tmp_path / "invalid-deny.yaml",
        {"sandboxes": {"dev": {"network": {"http": {"deny_private": "yes"}}}}},
    )

    with pytest.raises(ConfigError, match="network.http.mode"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=invalid_mode,
        )
    with pytest.raises(ConfigError, match="network.http.deny_private"):
        resolve_named_sandbox_config(
            "dev",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=invalid_deny,
        )


def test_http_policy_rejects_contradictory_allowlist_for_open_or_none(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "sandboxes": {
                "open": {
                    "http_allowlist": ["api.example"],
                    "network": {"http": {"mode": "open"}},
                },
                "none": {
                    "http_allowlist": ["api.example"],
                    "network": {"http": {"mode": "none"}},
                },
            }
        },
    )

    for name in ("open", "none"):
        with pytest.raises(ConfigError, match="network.http.mode"):
            resolve_named_sandbox_config(
                name,
                host_config_path=tmp_path / "missing-host.yaml",
                project_config_path=project,
            )


def test_effective_config_is_written_as_yaml(tmp_path: Path):
    output = tmp_path / "state" / "effective-config.yaml"

    write_effective_config(output, {"selected_profiles": [], "retention": {"days": 30}})

    assert yaml.safe_load(output.read_text(encoding="utf-8")) == {
        "selected_profiles": [],
        "retention": {"days": 30},
    }


def test_prepare_named_sandbox_persists_effective_config(tmp_path: Path):
    home = tmp_path / "home"
    project = write_yaml(
        tmp_path / "project" / "agent-sandbox.yaml",
        {
            "retention": {"days": 12},
            "sandboxes": {"dev": {"http_allowlist": ["api.example"]}},
        },
    )
    paths = StatePaths.for_home(home)

    instance = prepare_named_sandbox(
        "dev",
        state_paths=paths,
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    effective = yaml.safe_load(instance.effective_config_path.read_text(encoding="utf-8"))
    assert effective["retention"]["days"] == 12
    assert effective["http_allowlist"] == ["api.example"]
    assert effective["network"]["http"] == {"mode": "allowlist", "deny_private": True}
    assert instance.metadata_path.exists()
