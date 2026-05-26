"""Audit event and artifact helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .state import InstancePaths, StateError, StatePaths, validate_identifier


class AuditError(RuntimeError):
    """Raised when audit artifacts cannot be written or read."""


_SECRETISH_KEYS = {"secret", "token", "password", "api_key", "apikey", "authorization", "credential"}
_ENV_KEYS = {"env", "environment", "environment_variables"}

_ARTIFACT_FILENAMES: dict[str, str] = {
    "events": "events.log",
    "container": "container.log",
    "tmux": "tmux.log",
    "proxy": "proxy.log",
    "services": "services.log",
    "command": "command.log",
    "exit-status": "exit-status.json",
    "metadata": "metadata.json",
    "effective-config": "effective-config.yaml",
}
_COMMON_LOG_KINDS = ("events", "container", "proxy", "services")
_SANDBOX_LOG_KINDS = ("tmux",)
_RUN_LOG_KINDS = ("command", "exit-status")


@dataclass(frozen=True)
class AuditArtifact:
    """One retained audit/log artifact path."""

    kind: str
    path: Path

    @property
    def exists(self) -> bool:
        """Return whether the artifact currently exists on disk."""

        return self.path.exists()


def append_event(
    instance: InstancePaths,
    *,
    action: str,
    status: str = "ok",
    details: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    """Append one redacted JSON-lines audit event for an instance.

    Task 7 expands audit coverage; this primitive is intentionally small so
    credential copy/export can already be recorded without secret contents.
    """

    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    event: dict[str, Any] = {
        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        "kind": instance.kind,
        "id": instance.identifier,
        "action": action,
        "status": status,
    }
    if details:
        event["details"] = redact(details)

    instance.log_dir.mkdir(parents=True, exist_ok=True)
    event_path = instance.log_dir / "events.log"
    with event_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_json_safe(event), sort_keys=True) + "\n")


def append_prune_event(
    state_paths: StatePaths,
    *,
    action: str,
    status: str = "ok",
    details: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    """Append one global prune audit event under the state root.

    Removed instance log directories disappear during prune, so removal audit
    entries must live outside the deleted artifact tree.
    """

    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    event: dict[str, Any] = {
        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        "action": action,
        "status": status,
    }
    if details:
        event["details"] = redact(details)
    state_paths.state_root.mkdir(parents=True, exist_ok=True)
    event_path = state_paths.state_root / "prune-events.log"
    with event_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_json_safe(event), sort_keys=True) + "\n")


def redact(value: Any) -> Any:
    """Return a copy of ``value`` with intentionally secret fields redacted."""

    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            lowered = key_str.lower()
            if lowered in _ENV_KEYS and isinstance(item, Mapping):
                # Environment values often contain tokens even when variable names
                # look innocuous. Record keys for audit context, never values.
                redacted[key_str] = {str(env_key): "<redacted>" for env_key in item}
            elif any(marker in lowered for marker in _SECRETISH_KEYS):
                redacted[key_str] = "<redacted>"
            else:
                redacted[key_str] = redact(item)
        return redacted
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    return value


def artifact_path(instance: InstancePaths, kind: str) -> Path:
    """Return the canonical path for a known artifact kind."""

    try:
        filename = _ARTIFACT_FILENAMES[kind]
    except KeyError as exc:
        raise AuditError(f"unknown audit artifact kind: {kind}") from exc
    if kind in {"metadata", "effective-config"}:
        return instance.data_dir / filename
    return instance.log_dir / filename


def expected_artifacts(instance: InstancePaths) -> list[AuditArtifact]:
    """Return expected artifact paths for an instance, including missing files."""

    kinds = ["metadata", "effective-config", *_COMMON_LOG_KINDS]
    if instance.kind == "sandbox":
        kinds.extend(_SANDBOX_LOG_KINDS)
    else:
        kinds.extend(_RUN_LOG_KINDS)
    return [AuditArtifact(kind=kind, path=artifact_path(instance, kind)) for kind in kinds]


def list_artifacts(instance: InstancePaths, *, include_missing: bool = False) -> list[AuditArtifact]:
    """List retained audit/log artifacts for an instance.

    Known artifacts are returned in deterministic order. Additional files under
    the log directory are included after known artifacts so future lifecycle
    steps can retain sidecar-specific logs without changing this helper.
    """

    known = expected_artifacts(instance)
    artifacts = [artifact for artifact in known if include_missing or artifact.exists]
    known_paths = {artifact.path for artifact in known}
    if instance.log_dir.exists():
        for path in sorted(item for item in instance.log_dir.rglob("*") if item.is_file()):
            if path not in known_paths:
                artifacts.append(AuditArtifact(kind="extra", path=path))
    return artifacts


def list_events(instance: InstancePaths) -> list[dict[str, Any]]:
    """Parse and return lifecycle audit events for an instance."""

    event_path = artifact_path(instance, "events")
    if not event_path.exists():
        return []
    events: list[dict[str, Any]] = []
    with event_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AuditError(f"invalid JSON event at {event_path}:{line_number}: {exc.msg}") from exc
            if not isinstance(event, dict):
                raise AuditError(f"invalid event at {event_path}:{line_number}: expected object")
            events.append(event)
    return events


def resolve_instance(name_or_run: str, *, state_paths: StatePaths | None = None) -> InstancePaths:
    """Resolve a sandbox name or run id to retained data/log paths."""

    identifier = validate_identifier(name_or_run, field="sandbox name or run id")
    paths = state_paths or StatePaths.default()
    sandbox = paths.named_sandbox(identifier)
    if sandbox.data_dir.exists() or sandbox.log_dir.exists():
        return sandbox
    run = paths.run(identifier)
    if run.data_dir.exists() or run.log_dir.exists():
        return run
    raise StateError(f"no retained logs for {name_or_run!r}")


def print_log_artifacts(name_or_run: str, *, state_paths: StatePaths | None = None) -> int:
    """Print retained log/artifact paths for a sandbox or run."""

    instance = resolve_instance(name_or_run, state_paths=state_paths)
    artifacts = list_artifacts(instance)
    if artifacts:
        for artifact in artifacts:
            print(artifact.path)
    else:
        print(instance.log_dir)
    return 0


def write_command_log(instance: InstancePaths, content: str, *, append: bool = True) -> Path:
    """Write or append ephemeral command output to ``command.log``."""

    path = artifact_path(instance, "command")
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with path.open(mode, encoding="utf-8") as handle:
        handle.write(content)
    return path


def write_exit_status(instance: InstancePaths, exit_code: int, *, now: datetime | None = None) -> Path:
    """Persist an ephemeral run exit-status artifact."""

    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    path = artifact_path(instance, "exit-status")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"exit_code": int(exit_code), "timestamp": timestamp.isoformat().replace("+00:00", "Z")}
    path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return path


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return value
