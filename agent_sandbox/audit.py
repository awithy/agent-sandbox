"""Audit event and artifact helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from .state import InstancePaths


class AuditError(RuntimeError):
    """Raised when audit artifacts cannot be written or read."""


_SECRETISH_KEYS = {"secret", "token", "password", "api_key", "apikey", "authorization", "credential"}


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
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def redact(value: Any) -> Any:
    """Return a copy of ``value`` with intentionally secret fields redacted."""

    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            lowered = key_str.lower()
            if any(marker in lowered for marker in _SECRETISH_KEYS):
                redacted[key_str] = "<redacted>"
            else:
                redacted[key_str] = redact(item)
        return redacted
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    return value
