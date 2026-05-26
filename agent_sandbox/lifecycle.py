"""Lifecycle orchestration entry points.

The CLI intentionally delegates here so parsing stays separate from sandbox
behavior. Later tasks will replace these placeholders with real orchestration.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import yaml

from .audit import append_event, print_log_artifacts
from .config import (
    ConfigOverrides,
    resolve_ephemeral_run_config,
    resolve_named_sandbox_config,
    write_effective_config,
)
from .credentials import copy_credentials, export_credentials
from .network import plan_network_resources, write_network_artifacts
from .state import InstancePaths, StateError, StatePaths


def _not_implemented(command: str) -> int:
    raise NotImplementedError(f"{command} is not implemented yet")


def init() -> int:
    StatePaths.default().ensure_base_dirs()
    return 0


def prepare_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
    cli_overrides: ConfigOverrides | None = None,
) -> InstancePaths:
    """Resolve config, create state, and persist effective config for a sandbox."""

    paths = state_paths or StatePaths.default()
    resolved = resolve_named_sandbox_config(
        name,
        host_config_path=host_config_path,
        project_config_path=project_config_path,
        cli_overrides=cli_overrides,
    )
    retention_days = int(resolved.config.get("retention", {}).get("days", 30))
    instance = paths.create_named_sandbox(name, retention_days=retention_days)
    write_effective_config(instance.effective_config_path, resolved.config)
    copy_credentials(resolved.config, instance, project_dir=resolved.project_dir)
    resources = plan_network_resources(
        kind="sandbox",
        identifier=instance.identifier,
        config=resolved.config,
        data_dir=instance.data_dir,
    )
    write_network_artifacts(resources)
    append_event(instance, action="network.prepare", details=resources.audit_details())
    append_event(instance, action="sandbox.create", details={"name": name})
    return instance


def prepare_ephemeral_run(
    name: str | None = None,
    *,
    state_paths: StatePaths | None = None,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
    cli_overrides: ConfigOverrides | None = None,
) -> InstancePaths:
    """Resolve config, create state, and persist effective config for a run."""

    paths = state_paths or StatePaths.default()
    resolved = resolve_ephemeral_run_config(
        name,
        host_config_path=host_config_path,
        project_config_path=project_config_path,
        cli_overrides=cli_overrides,
    )
    retention_days = int(resolved.config.get("retention", {}).get("days", 30))
    instance = paths.create_run(retention_days=retention_days)
    write_effective_config(instance.effective_config_path, resolved.config)
    copy_credentials(resolved.config, instance, project_dir=resolved.project_dir)
    resources = plan_network_resources(
        kind="run",
        identifier=instance.identifier,
        config=resolved.config,
        data_dir=instance.data_dir,
    )
    write_network_artifacts(resources)
    append_event(instance, action="network.prepare", details=resources.audit_details())
    append_event(instance, action="run.prepare", details={"name": name} if name else None)
    return instance


def create(name: str) -> int:
    prepare_named_sandbox(name)
    return 0


def start(name: str) -> int:
    del name
    return _not_implemented("start")


def attach(name: str) -> int:
    del name
    return _not_implemented("attach")


def stop(name: str) -> int:
    del name
    return _not_implemented("stop")


def rm(name: str) -> int:
    del name
    return _not_implemented("rm")


def list_sandboxes() -> int:
    return _not_implemented("list")


def status(name: str) -> int:
    del name
    return _not_implemented("status")


def run(name: str | None, *, profiles: Sequence[str], command: Sequence[str]) -> int:
    del name, profiles, command
    return _not_implemented("run")


def logs(name_or_run: str, *, state_paths: StatePaths | None = None) -> int:
    return print_log_artifacts(name_or_run, state_paths=state_paths)


def auth_export(name: str) -> int:
    instance = StatePaths.default().named_sandbox(name)
    if not instance.effective_config_path.exists():
        raise StateError(f"effective config not found for sandbox {name!r}")
    loaded = yaml.safe_load(instance.effective_config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise StateError(f"effective config must be a mapping: {instance.effective_config_path}")
    export_credentials(loaded, instance)
    append_event(instance, action="auth.export", details={"name": name})
    return 0


def prune() -> int:
    return _not_implemented("prune")
