from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_sandbox.config import ConfigError, load_builtin_profiles, resolve_ephemeral_run_config, resolve_named_sandbox_config


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_builtin_profile_files_are_loaded_as_named_profile_definitions():
    builtins = load_builtin_profiles()

    assert set(builtins["profiles"]) >= {"openai", "anthropic", "npm", "github", "public-http"}
    assert "api.openai.com" in builtins["profiles"]["openai"]["http_allowlist"]
    assert "api.anthropic.com" in builtins["profiles"]["anthropic"]["http_allowlist"]
    assert "registry.npmjs.org" in builtins["profiles"]["npm"]["http_allowlist"]
    assert "api.github.com" in builtins["profiles"]["github"]["http_allowlist"]
    assert builtins["profiles"]["public-http"]["network"]["http"] == {"mode": "open", "deny_private": True}


def test_builtin_profiles_can_be_selected_by_named_sandbox(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"sandboxes": {"dev": {"profiles": ["openai", "github"]}}},
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["selected_profiles"] == ["openai", "github"]
    assert "api.openai.com" in resolved.config["http_allowlist"]
    assert "api.github.com" in resolved.config["http_allowlist"]


def test_builtin_public_http_profile_can_be_selected_for_open_http_policy(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"sandboxes": {"web": {"profiles": ["public-http"]}}},
    )

    resolved = resolve_named_sandbox_config(
        "web",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["selected_profiles"] == ["public-http"]
    assert resolved.config["network"]["http"] == {"mode": "open", "deny_private": True}
    assert resolved.config["http_allowlist"] == []


def test_public_http_profile_rejects_allowlist_profile_combinations(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {"sandboxes": {"web": {"profiles": ["public-http", "github"]}}},
    )

    with pytest.raises(ConfigError, match="cannot be combined with http_allowlist"):
        resolve_named_sandbox_config(
            "web",
            host_config_path=tmp_path / "missing-host.yaml",
            project_config_path=project,
        )


def test_profiles_contribute_network_http_fragments_in_selected_order(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "profiles": {
                "loose-private": {"network": {"http": {"deny_private": False}}},
                "disable-http": {"network": {"http": {"mode": "none"}}},
            },
            "sandboxes": {"dev": {"profiles": ["loose-private", "disable-http"]}},
        },
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    assert resolved.config["network"]["http"] == {"deny_private": False, "mode": "none"}


def test_builtin_profiles_merge_in_selected_order_and_allowlist_dedupes(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "profiles": {
                "github-extra": {
                    "http_allowlist": ["api.github.com", "example.invalid"],
                    "env": {"FROM_EXTRA": "1"},
                }
            },
            "runs": {"check": {"profiles": ["github", "github-extra", "npm"]}},
        },
    )

    resolved = resolve_ephemeral_run_config(
        "check",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    allowlist = resolved.config["http_allowlist"]
    assert resolved.config["selected_profiles"] == ["github", "github-extra", "npm"]
    assert allowlist.count("api.github.com") == 1
    assert allowlist.index("api.github.com") < allowlist.index("example.invalid")
    assert allowlist.index("example.invalid") < allowlist.index("registry.npmjs.org")
    assert resolved.config["env"]["FROM_EXTRA"] == "1"
