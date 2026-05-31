from __future__ import annotations

from pathlib import Path

from agent_sandbox.config import resolve_ephemeral_run_config, resolve_named_sandbox_config


REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = REPO_ROOT / "examples" / "agent-sandbox.yaml"
INTERNET_WORKSPACE_CONFIG = REPO_ROOT / "examples" / "internet-workspace" / "agent-sandbox.yaml"


def test_example_config_validates_for_named_sandbox():
    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=REPO_ROOT / "missing-host-config.yaml",
        project_config_path=EXAMPLE_CONFIG,
    )

    assert resolved.config["sandbox"] == "dev"
    assert resolved.config["network"]["http"] == {"mode": "allowlist", "deny_private": True}
    assert resolved.config["selected_profiles"] == ["openai", "github"]
    assert resolved.config["mounts"][0]["source"] == str((REPO_ROOT / "examples").resolve())


def test_example_config_validates_for_ephemeral_run():
    resolved = resolve_ephemeral_run_config(
        "review",
        host_config_path=REPO_ROOT / "missing-host-config.yaml",
        project_config_path=EXAMPLE_CONFIG,
    )

    assert resolved.config["run"] == "review"
    assert resolved.config["selected_profiles"] == ["anthropic", "docs-only"]
    assert "docs.python.org" in resolved.config["http_allowlist"]


def test_internet_workspace_sample_uses_open_public_http_policy_and_workspace_mount():
    resolved = resolve_named_sandbox_config(
        "web",
        host_config_path=REPO_ROOT / "missing-host-config.yaml",
        project_config_path=INTERNET_WORKSPACE_CONFIG,
    )

    assert resolved.config["sandbox"] == "web"
    assert resolved.config["network"]["http"] == {"mode": "open", "deny_private": True}
    assert resolved.config["selected_profiles"] == []
    assert resolved.config["mounts"] == [
        {
            "name": "workspace",
            "source": str((INTERNET_WORKSPACE_CONFIG.parent / "workspace").resolve()),
            "target": "/workspace",
            "mode": "rw",
        }
    ]


def test_internet_workspace_sample_ephemeral_run_uses_same_workspace_mount():
    resolved = resolve_ephemeral_run_config(
        "web-check",
        host_config_path=REPO_ROOT / "missing-host-config.yaml",
        project_config_path=INTERNET_WORKSPACE_CONFIG,
    )

    assert resolved.config["run"] == "web-check"
    assert resolved.config["network"]["http"]["mode"] == "open"
    assert resolved.config["network"]["http"]["deny_private"] is True
    assert resolved.config["mounts"][0]["source"] == str((INTERNET_WORKSPACE_CONFIG.parent / "workspace").resolve())
