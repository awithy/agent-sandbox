from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent_sandbox.audit import (
    append_event,
    artifact_path,
    list_artifacts,
    list_events,
    print_log_artifacts,
    redact,
    resolve_instance,
    write_exit_status,
)
from agent_sandbox.lifecycle import logs, prepare_named_sandbox
from agent_sandbox.state import StateError, StatePaths


def test_append_event_is_parseable_append_only_and_redacts_secrets(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")
    now = datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)

    append_event(
        instance,
        action="sandbox.create",
        status="ok",
        now=now,
        details={
            "token": "super-secret-token",
            "env": {"OPENAI_API_KEY": "sk-secret", "PATH": "/usr/bin"},
            "nested": {"password_file": "secret-bearing-name"},
        },
    )
    append_event(instance, action="sandbox.start", status="ok", now=now)

    events = list_events(instance)
    assert [event["action"] for event in events] == ["sandbox.create", "sandbox.start"]
    assert events[0]["timestamp"] == "2026-05-26T12:00:00Z"
    assert events[0]["kind"] == "sandbox"
    assert events[0]["id"] == "dev"
    serialized = (instance.log_dir / "events.log").read_text(encoding="utf-8")
    assert "super-secret-token" not in serialized
    assert "sk-secret" not in serialized
    assert "/usr/bin" not in serialized
    assert events[0]["details"]["token"] == "<redacted>"
    assert events[0]["details"]["env"] == {"OPENAI_API_KEY": "<redacted>", "PATH": "<redacted>"}


def test_redact_handles_environment_values_and_nested_secret_keys():
    assert redact({"environment": {"SAFE": "not logged"}, "nested": {"api_key": "secret"}}) == {
        "environment": {"SAFE": "<redacted>"},
        "nested": {"api_key": "<redacted>"},
    }


def test_artifact_lookup_lists_expected_existing_paths_for_sandbox_and_run(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    sandbox = paths.create_named_sandbox("dev")
    (sandbox.log_dir / "events.log").write_text("{}\n", encoding="utf-8")
    (sandbox.log_dir / "tmux.log").write_text("tmux output\n", encoding="utf-8")

    artifacts = list_artifacts(sandbox)

    assert [artifact.kind for artifact in artifacts] == ["metadata", "events", "tmux"]
    assert [artifact.path for artifact in artifacts] == [
        sandbox.data_dir / "metadata.json",
        sandbox.log_dir / "events.log",
        sandbox.log_dir / "tmux.log",
    ]
    assert artifact_path(sandbox, "container") == sandbox.log_dir / "container.log"

    run = paths.create_run("20260526T120000Z-abcdef")
    write_exit_status(run, 17, now=datetime(2026, 5, 26, 12, 1, tzinfo=timezone.utc))
    assert [artifact.kind for artifact in list_artifacts(run)] == ["metadata", "exit-status"]
    assert json.loads((run.log_dir / "exit-status.json").read_text(encoding="utf-8"))["exit_code"] == 17


def test_print_log_artifacts_prints_existing_artifacts_or_log_dir(tmp_path: Path, capsys):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")
    (instance.log_dir / "container.log").write_text("container output\n", encoding="utf-8")

    print_log_artifacts("dev", state_paths=paths)

    assert str(instance.log_dir / "container.log") in capsys.readouterr().out


def test_resolve_instance_can_find_log_only_artifacts_after_state_removal(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.named_sandbox("dev")
    instance.log_dir.mkdir(parents=True)
    (instance.log_dir / "events.log").write_text("{}\n", encoding="utf-8")

    assert resolve_instance("dev", state_paths=paths) == instance


def test_logs_command_uses_audit_lookup(tmp_path: Path, capsys):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_run("20260526T120000Z-abcdef")
    (instance.log_dir / "command.log").write_text("hello\n", encoding="utf-8")

    assert logs("20260526T120000Z-abcdef", state_paths=paths) == 0
    assert str(instance.log_dir / "command.log") in capsys.readouterr().out


def test_logs_lookup_requires_existing_artifacts(tmp_path: Path):
    with pytest.raises(StateError, match="no retained logs"):
        print_log_artifacts("missing", state_paths=StatePaths.for_home(tmp_path / "home"))


def test_prepare_named_sandbox_emits_lifecycle_event_without_secret_details(tmp_path: Path):
    project = tmp_path / "project" / "agent-sandbox.yaml"
    project.parent.mkdir()
    project.write_text("sandboxes:\n  dev:\n    credentials:\n      mode: none\n", encoding="utf-8")

    instance = prepare_named_sandbox(
        "dev",
        state_paths=StatePaths.for_home(tmp_path / "home"),
        host_config_path=tmp_path / "missing.yaml",
        project_config_path=project,
    )

    events = list_events(instance)
    assert "credentials.copy" in [event["action"] for event in events]
    assert events[-1]["action"] == "sandbox.create"
