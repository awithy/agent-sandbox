"""Lifecycle orchestration entry points.

The CLI intentionally delegates here so parsing stays separate from sandbox
behavior. Later tasks will replace these placeholders with real orchestration.
"""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

import yaml

from .audit import append_event, append_prune_event, artifact_path, print_log_artifacts, write_command_log, write_exit_status
from .config import (
    ConfigOverrides,
    docker_bind_mounts_from_config,
    resolve_ephemeral_run_config,
    resolve_named_sandbox_config,
    write_effective_config,
)
from .credentials import copy_credentials, export_credentials, runtime_credential_env, runtime_credential_mounts
from .docker import DEFAULT_TMUX_SESSION, DockerClient, DockerError, container_name, create_container_plan
from .images import select_image
from .network import plan_network_resources, proxy_environment, start_network_resources, stop_network_resources, write_network_artifacts
from .state import InstancePaths, PruneCandidate, StateError, StatePaths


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


def _load_effective_config(instance: InstancePaths) -> dict[str, Any]:
    if not instance.effective_config_path.exists():
        raise StateError(f"effective config not found for sandbox {instance.identifier!r}; run create first")
    loaded = yaml.safe_load(instance.effective_config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise StateError(f"effective config must be a mapping: {instance.effective_config_path}")
    return loaded


def _main_container_command() -> list[str]:
    return ["tmux", "new-session", "-A", "-s", DEFAULT_TMUX_SESSION]


def _container_plan(instance: InstancePaths, config: dict[str, Any], command: Sequence[str]):
    resources = plan_network_resources(
        kind=instance.kind,
        identifier=instance.identifier,
        config=config,
        data_dir=instance.data_dir,
    )
    env = {str(key): str(value) for key, value in dict(config.get("env", {}) or {}).items()}
    env.update(runtime_credential_env(config))
    env.update(proxy_environment(resources.proxy))
    mounts = [*docker_bind_mounts_from_config(config), *runtime_credential_mounts(config, instance)]
    return create_container_plan(
        kind=instance.kind,
        identifier=instance.identifier,
        image=select_image(config),
        mounts=mounts,
        env=env,
        command=command,
        network=resources.internal_network_name,
    )


def _main_container_plan(instance: InstancePaths, config: dict[str, Any]):
    return _container_plan(instance, config, _main_container_command())


def _ephemeral_container_plan(instance: InstancePaths, config: dict[str, Any], command: Sequence[str]):
    return _container_plan(instance, config, command)


def start_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
) -> int:
    """Start network sidecars and the main tmux container for a named sandbox."""

    paths = state_paths or StatePaths.default()
    instance = paths.named_sandbox(name)
    config = _load_effective_config(instance)
    resources = plan_network_resources(
        kind="sandbox",
        identifier=instance.identifier,
        config=config,
        data_dir=instance.data_dir,
    )
    client = docker_client or DockerClient()
    append_event(instance, action="sandbox.start", status="starting", details={"name": name})
    try:
        start_network_resources(resources, docker_client=client)
        plan = _main_container_plan(instance, config)
        if not client.container_exists(plan.name):
            client.create_container(plan)
        if not client.container_running(plan.name):
            client.start_container(plan.name)
    except Exception as exc:
        append_event(
            instance,
            action="sandbox.start",
            status="failed",
            details={"name": name, "error_type": type(exc).__name__},
        )
        raise
    append_event(instance, action="sandbox.start", details={"name": name, "container": plan.name})
    return 0


def attach_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
) -> int:
    """Attach the user's terminal to the sandbox tmux session."""

    paths = state_paths or StatePaths.default()
    instance = paths.named_sandbox(name)
    if not instance.effective_config_path.exists():
        raise StateError(f"sandbox {name!r} has not been created")
    client = docker_client or DockerClient()
    main = container_name("sandbox", instance.identifier)
    append_event(instance, action="sandbox.attach", status="starting", details={"container": main})
    client.attach_tmux(main)
    append_event(instance, action="sandbox.attach", details={"container": main})
    return 0


def stop_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
) -> int:
    """Stop runtime resources while preserving sandbox state."""

    paths = state_paths or StatePaths.default()
    instance = paths.named_sandbox(name)
    config = _load_effective_config(instance)
    resources = plan_network_resources(
        kind="sandbox",
        identifier=instance.identifier,
        config=config,
        data_dir=instance.data_dir,
    )
    client = docker_client or DockerClient()
    main = container_name("sandbox", instance.identifier)
    append_event(instance, action="sandbox.stop", status="starting", details={"container": main})
    if client.container_running(main):
        client.stop_container(main)
    stop_network_resources(resources, docker_client=client)
    append_event(instance, action="sandbox.stop", details={"container": main, "state_preserved": True})
    return 0


def remove_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
    delete_state: bool = False,
) -> int:
    """Remove runtime resources, preserving retained state unless explicitly requested."""

    paths = state_paths or StatePaths.default()
    instance = paths.named_sandbox(name)
    config = _load_effective_config(instance)
    resources = plan_network_resources(
        kind="sandbox",
        identifier=instance.identifier,
        config=config,
        data_dir=instance.data_dir,
    )
    client = docker_client or DockerClient()
    main = container_name("sandbox", instance.identifier)
    append_event(instance, action="sandbox.rm", status="starting", details={"delete_state": delete_state})
    client.remove_container(main, force=True)
    stop_network_resources(resources, docker_client=client)
    append_event(instance, action="sandbox.rm", details={"delete_state": delete_state})
    if delete_state:
        _remove_instance_state(instance)
    return 0


def list_sandboxes(*, state_paths: StatePaths | None = None, stdout: TextIO | None = None) -> int:
    """Print retained named sandboxes in deterministic order."""

    paths = state_paths or StatePaths.default()
    output = stdout or None
    root = paths.data_root / "sandboxes"
    if not root.exists():
        return 0
    for sandbox_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        try:
            identifier = sandbox_dir.name
            metadata = _read_metadata(sandbox_dir / "metadata.json")
            created_at = metadata.get("created_at", "unknown")
            print(f"{identifier}\t{created_at}", file=output)
        except StateError:
            print(f"{sandbox_dir.name}\tmetadata-invalid", file=output)
    return 0


def status_named_sandbox(
    name: str,
    *,
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Print high-level state and container status for a named sandbox."""

    paths = state_paths or StatePaths.default()
    instance = paths.named_sandbox(name)
    output = stdout or None
    if not instance.metadata_path.exists():
        raise StateError(f"sandbox {name!r} has not been created")
    metadata = _read_metadata(instance.metadata_path)
    main = container_name("sandbox", instance.identifier)
    client = docker_client or DockerClient()
    container_state = "running" if client.container_running(main) else "stopped"
    print(f"name: {instance.identifier}", file=output)
    print(f"created_at: {metadata.get('created_at', 'unknown')}", file=output)
    print(f"container: {container_state}", file=output)
    print(f"data_dir: {instance.data_dir}", file=output)
    print(f"log_dir: {instance.log_dir}", file=output)
    return 0


def _read_metadata(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise StateError(f"metadata not found: {path}")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StateError(f"invalid metadata JSON at {path}: {exc.msg}") from exc
    if not isinstance(loaded, dict):
        raise StateError(f"metadata must be a JSON object: {path}")
    return loaded


def _remove_instance_state(instance: InstancePaths) -> None:
    for path in (instance.data_dir, instance.log_dir):
        if path.exists():
            shutil.rmtree(path)


def _remove_prune_candidate(candidate: PruneCandidate) -> None:
    for path in (candidate.instance.data_dir, candidate.instance.log_dir):
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink():
            raise StateError(f"refusing to prune symlinked instance path: {path}")
        shutil.rmtree(path)


def _candidate_details(candidate: PruneCandidate) -> dict[str, Any]:
    details: dict[str, Any] = {
        "kind": candidate.instance.kind,
        "id": candidate.instance.identifier,
        "reason": candidate.reason,
        "data_dir": candidate.instance.data_dir,
        "log_dir": candidate.instance.log_dir,
        "retention_days": candidate.retention_days,
    }
    if candidate.created_at is not None:
        details["created_at"] = candidate.created_at
    return details


def _running_skip_reason(candidate: PruneCandidate, docker_client: DockerClient) -> str | None:
    if candidate.instance.kind != "sandbox":
        return None
    main = container_name("sandbox", candidate.instance.identifier)
    try:
        if docker_client.container_running(main):
            return "sandbox container is running"
    except (DockerError, OSError) as exc:
        return f"could not determine sandbox running status: {exc}"
    return None


def prune_retained(
    *,
    state_paths: StatePaths | None = None,
    now: datetime | None = None,
    docker_client: DockerClient | None = None,
    dry_run: bool = False,
    stdout: TextIO | None = None,
) -> int:
    """Prune retained state/log artifacts whose metadata retention expired.

    Missing or malformed metadata is skipped. Named sandboxes are also skipped
    when their main container is running, or when running state cannot be
    determined, so prune does not remove active runtime resources.
    """

    paths = state_paths or StatePaths.default()
    client = docker_client or DockerClient()
    output = stdout or None
    removed = 0
    for candidate in paths.scan_prune_candidates(now=now):
        details = _candidate_details(candidate)
        if not candidate.eligible:
            append_prune_event(paths, action="prune.skip", status="skipped", details=details, now=now)
            if output is not None:
                print(f"skip\t{candidate.instance.kind}\t{candidate.instance.identifier}\t{candidate.reason}", file=output)
            continue

        running_reason = _running_skip_reason(candidate, client)
        if running_reason is not None:
            details["reason"] = running_reason
            append_prune_event(paths, action="prune.skip", status="skipped", details=details, now=now)
            if output is not None:
                print(f"skip\t{candidate.instance.kind}\t{candidate.instance.identifier}\t{running_reason}", file=output)
            continue

        if dry_run:
            append_prune_event(paths, action="prune.dry-run", status="ok", details=details, now=now)
            if output is not None:
                print(f"would-remove\t{candidate.instance.kind}\t{candidate.instance.identifier}", file=output)
            continue

        _remove_prune_candidate(candidate)
        removed += 1
        append_prune_event(paths, action="prune.remove", status="ok", details=details, now=now)
        if output is not None:
            print(f"removed\t{candidate.instance.kind}\t{candidate.instance.identifier}", file=output)
    return removed


def start(name: str) -> int:
    return start_named_sandbox(name)


def attach(name: str) -> int:
    return attach_named_sandbox(name)


def stop(name: str) -> int:
    return stop_named_sandbox(name)


def rm(name: str, *, delete_state: bool = False) -> int:
    return remove_named_sandbox(name, delete_state=delete_state)


def status(name: str) -> int:
    return status_named_sandbox(name)


def run_ephemeral(
    name: str | None,
    *,
    profiles: Sequence[str],
    command: Sequence[str],
    state_paths: StatePaths | None = None,
    docker_client: DockerClient | None = None,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
) -> int:
    """Run one isolated ephemeral command and retain its artifacts."""

    command_parts = [str(part) for part in command]
    if not command_parts:
        raise StateError("run command is required after --")

    paths = state_paths or StatePaths.default()
    client = docker_client or DockerClient()
    instance: InstancePaths | None = None
    resources = None
    main_container: str | None = None
    exit_code: int | None = None
    command_started = False
    cleanup_errors: list[str] = []

    try:
        instance = prepare_ephemeral_run(
            name,
            state_paths=paths,
            host_config_path=host_config_path,
            project_config_path=project_config_path,
            cli_overrides=ConfigOverrides(profiles=tuple(profiles)),
        )
        config = _load_effective_config(instance)
        resources = plan_network_resources(
            kind="run",
            identifier=instance.identifier,
            config=config,
            data_dir=instance.data_dir,
        )
        plan = _ephemeral_container_plan(instance, config, command_parts)
        main_container = plan.name
        write_command_log(instance, f"$ {shlex.join(command_parts)}\n", append=False)
        append_event(instance, action="run.start", status="starting", details={"name": name, "container": main_container})
        start_network_resources(resources, docker_client=client)
        command_started = True
        append_event(instance, action="run.command", status="starting", details={"container": main_container, "argc": len(command_parts)})
        exit_code = int(client.run_container_with_logging(plan, log_path=artifact_path(instance, "command")))
        append_event(
            instance,
            action="run.command",
            status="ok" if exit_code == 0 else "failed",
            details={"container": main_container, "exit_code": exit_code},
        )
        return exit_code
    except Exception as exc:
        if instance is not None:
            append_event(instance, action="run.command" if command_started else "run.start", status="failed", details={"error_type": type(exc).__name__})
        raise
    finally:
        if instance is not None:
            if exit_code is not None:
                write_exit_status(instance, exit_code)
            if main_container is not None:
                try:
                    client.remove_container(main_container, force=True)
                except Exception as exc:  # pragma: no cover - defensive cleanup path
                    cleanup_errors.append(f"main container: {exc}")
            if resources is not None:
                try:
                    stop_network_resources(resources, docker_client=client)
                except Exception as exc:  # pragma: no cover - defensive cleanup path
                    cleanup_errors.append(f"network resources: {exc}")
            append_event(
                instance,
                action="run.cleanup",
                status="ok" if not cleanup_errors else "failed",
                details={"errors": cleanup_errors} if cleanup_errors else {"runtime_resources_removed": True},
            )


def run(name: str | None, *, profiles: Sequence[str], command: Sequence[str]) -> int:
    return run_ephemeral(name, profiles=profiles, command=command)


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


def prune(*, dry_run: bool = False) -> int:
    prune_retained(dry_run=dry_run, stdout=sys.stdout)
    return 0
