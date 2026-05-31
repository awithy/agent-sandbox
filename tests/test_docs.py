from __future__ import annotations

import re
from pathlib import Path

from agent_sandbox.config import resolve_ephemeral_run_config, resolve_named_sandbox_config


REPO_ROOT = Path(__file__).resolve().parents[1]
_HOST_CONFIG = REPO_ROOT / "missing-host-config.yaml"
_SNIPPET_RE = re.compile(
    r"<!--\s*agent-sandbox-config:\s*(?P<name>[A-Za-z0-9_.-]+)\s*-->\s*```yaml\n(?P<body>.*?)\n```",
    re.DOTALL,
)


def _extract_config_snippet(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    for match in _SNIPPET_RE.finditer(text):
        if match.group("name") == name:
            return match.group("body") + "\n"
    raise AssertionError(f"config snippet {name!r} not found in {path}")


def _write_project(tmp_path: Path, doc_path: Path, snippet_name: str) -> Path:
    project_dir = tmp_path / snippet_name
    project_dir.mkdir()
    (project_dir / "workspace").mkdir()
    config_path = project_dir / "agent-sandbox.yaml"
    config_path.write_text(_extract_config_snippet(doc_path, snippet_name), encoding="utf-8")
    return config_path


def test_readme_quickstart_config_snippet_validates(tmp_path: Path):
    config_path = _write_project(tmp_path, REPO_ROOT / "README.md", "quickstart")

    sandbox = resolve_named_sandbox_config("dev", host_config_path=_HOST_CONFIG, project_config_path=config_path)
    run = resolve_ephemeral_run_config("review", host_config_path=_HOST_CONFIG, project_config_path=config_path)

    assert sandbox.config["network"]["http"] == {"mode": "allowlist", "deny_private": True}
    assert sandbox.config["mounts"][0]["source"] == str(config_path.parent.resolve())
    assert run.config["mounts"][0]["mode"] == "ro"


def test_configuration_reference_safe_project_snippet_validates(tmp_path: Path):
    config_path = _write_project(tmp_path, REPO_ROOT / "docs" / "configuration.md", "safe-project")

    sandbox = resolve_named_sandbox_config("dev", host_config_path=_HOST_CONFIG, project_config_path=config_path)
    run = resolve_ephemeral_run_config("review", host_config_path=_HOST_CONFIG, project_config_path=config_path)

    assert sandbox.config["selected_profiles"] == ["github"]
    assert run.config["selected_profiles"] == ["docs-only"]
    assert "docs.python.org" in run.config["http_allowlist"]


def test_networking_open_public_http_snippet_validates(tmp_path: Path):
    config_path = _write_project(tmp_path, REPO_ROOT / "docs" / "networking.md", "open-public-http")

    sandbox = resolve_named_sandbox_config("web", host_config_path=_HOST_CONFIG, project_config_path=config_path)
    run = resolve_ephemeral_run_config("web-check", host_config_path=_HOST_CONFIG, project_config_path=config_path)

    assert sandbox.config["network"]["http"] == {"mode": "open", "deny_private": True}
    assert sandbox.config["mounts"][0]["source"] == str((config_path.parent / "workspace").resolve())
    assert run.config["network"]["http"]["mode"] == "open"
