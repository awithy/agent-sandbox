"""pi credential discovery, copy, and export helpers."""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .audit import append_event
from .docker import DockerBindMount
from .state import InstancePaths


class CredentialError(RuntimeError):
    """Raised for credential copy/export failures."""


DEFAULT_CREDENTIAL_CONTAINER_PATH = "/home/agent/.pi"
DEFAULT_SESSION_CONTAINER_PATH = "/home/agent/.pi/sessions"
DEFAULT_CREDENTIAL_CANDIDATES = (".config/pi", ".pi")


@dataclass(frozen=True)
class CredentialSource:
    """One host credential source selected for copying."""

    path: Path
    target: Path | None = None
    discovered: bool = False


@dataclass(frozen=True)
class CredentialCopyResult:
    """Summary of a credential copy/export operation."""

    copied_count: int
    destination: Path


def select_credential_sources(
    config: Mapping[str, Any],
    *,
    project_dir: str | Path,
    home_dir: str | Path | None = None,
) -> list[CredentialSource]:
    """Select configured or discovered host pi credential sources.

    Explicit ``credentials.sources`` entries must exist and may be relative to
    the project config directory. With no explicit sources, known pi locations
    under the host home are discovered opportunistically; missing discovered
    defaults are ignored because exact pi credential locations remain an MVP
    open decision.
    """

    credentials = _credentials_mapping(config)
    if credentials.get("mode", "copy") == "none":
        return []

    project_base = Path(project_dir).expanduser().resolve()
    home_base = Path(home_dir).expanduser().resolve() if home_dir is not None else Path.home().resolve()
    raw_sources = credentials.get("sources")
    if raw_sources is None:
        selected: list[CredentialSource] = []
        for candidate in DEFAULT_CREDENTIAL_CANDIDATES:
            path = (home_base / candidate).resolve()
            if path.exists():
                selected.append(CredentialSource(path=path, discovered=True))
        return selected

    if not isinstance(raw_sources, Sequence) or isinstance(raw_sources, (str, bytes)):
        raise CredentialError("credentials.sources: must be a list")

    selected = []
    for index, source in enumerate(raw_sources):
        raw_path: str
        raw_target: str | None = None
        if isinstance(source, str):
            raw_path = source
        elif isinstance(source, Mapping):
            if not isinstance(source.get("path"), str) or not source.get("path"):
                raise CredentialError(f"credentials.sources[{index}].path: must be a non-empty string")
            raw_path = source["path"]
            if "target" in source:
                if not isinstance(source["target"], str) or not source["target"]:
                    raise CredentialError(f"credentials.sources[{index}].target: must be a non-empty string")
                raw_target = source["target"]
        else:
            raise CredentialError(f"credentials.sources[{index}]: must be a string or mapping")

        path = _resolve_source_path(raw_path, project_base)
        if not path.exists():
            raise CredentialError(f"credential source does not exist: {path}")
        selected.append(
            CredentialSource(
                path=path,
                target=_safe_relative_target(raw_target, f"credentials.sources[{index}].target") if raw_target else None,
                discovered=False,
            )
        )
    return selected


def copy_credentials(
    config: Mapping[str, Any],
    instance: InstancePaths,
    *,
    project_dir: str | Path,
    home_dir: str | Path | None = None,
    audit: bool = True,
) -> CredentialCopyResult:
    """Copy selected host pi credentials into instance state.

    Directory sources are copied by contents into ``instance.credentials_dir``
    unless a source-level ``target`` is configured. Copies use ``shutil.copy2``
    to preserve file modes where practical. Host sources are never mounted or
    modified by this helper.
    """

    credentials = _credentials_mapping(config)
    instance.credentials_dir.mkdir(parents=True, exist_ok=True)
    if credentials.get("mode", "copy") == "none":
        if audit:
            append_event(instance, action="credentials.copy", details={"mode": "none", "copied_count": 0})
        return CredentialCopyResult(copied_count=0, destination=instance.credentials_dir)

    sources = select_credential_sources(config, project_dir=project_dir, home_dir=home_dir)
    copied_count = 0
    for source in sources:
        copied_count += _copy_source_to_credentials(source, instance.credentials_dir)

    if audit:
        append_event(
            instance,
            action="credentials.copy",
            details={"mode": "copy", "source_count": len(sources), "copied_count": copied_count},
        )
    return CredentialCopyResult(copied_count=copied_count, destination=instance.credentials_dir)


def export_credentials(
    config: Mapping[str, Any],
    instance: InstancePaths,
    *,
    audit: bool = True,
) -> CredentialCopyResult:
    """Explicitly export sandbox credential copies to a configured destination.

    Write-back is deliberately disabled unless ``credentials.export_destination``
    is set in the effective config. This keeps host credential mutation explicit.
    """

    credentials = _credentials_mapping(config)
    raw_destination = credentials.get("export_destination")
    if not isinstance(raw_destination, str) or not raw_destination:
        raise CredentialError("credentials.export_destination is required for auth export")

    destination = Path(raw_destination).expanduser().resolve()
    if _is_relative_to(destination, instance.data_dir.resolve()):
        raise CredentialError("credentials.export_destination must not be inside sandbox state")
    destination.mkdir(parents=True, exist_ok=True)
    copied_count = _copy_directory_contents(instance.credentials_dir, destination)
    if audit:
        append_event(instance, action="credentials.export", details={"copied_count": copied_count})
    return CredentialCopyResult(copied_count=copied_count, destination=destination)


def runtime_credential_mounts(config: Mapping[str, Any], instance: InstancePaths) -> list[DockerBindMount]:
    """Return Docker bind mounts for copied credentials and pi sessions."""

    mounts: list[DockerBindMount] = []
    credentials = _credentials_mapping(config)
    if credentials.get("mode", "copy") != "none":
        mounts.append(
            DockerBindMount(
                source=instance.credentials_dir,
                target=_credential_container_path(config),
                read_only=False,
            )
        )

    sessions = _sessions_mapping(config)
    if sessions.get("persist", True):
        mounts.append(
            DockerBindMount(
                source=instance.pi_sessions_dir,
                target=_session_container_path(config),
                read_only=False,
            )
        )
    return mounts


def runtime_credential_env(config: Mapping[str, Any]) -> dict[str, str]:
    """Return environment variables that point pi at copied credential state."""

    credentials = _credentials_mapping(config)
    if credentials.get("mode", "copy") == "none":
        return {}
    container_path = _credential_container_path(config)
    return {
        "PI_HOME": container_path,
        "AGENT_SANDBOX_CREDENTIALS_DIR": container_path,
    }


def _credentials_mapping(config: Mapping[str, Any]) -> Mapping[str, Any]:
    value = config.get("credentials", {})
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise CredentialError("credentials: must be a mapping")
    return value


def _sessions_mapping(config: Mapping[str, Any]) -> Mapping[str, Any]:
    value = config.get("sessions", {})
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise CredentialError("sessions: must be a mapping")
    return value


def _credential_container_path(config: Mapping[str, Any]) -> str:
    credentials = _credentials_mapping(config)
    value = credentials.get("container_path", DEFAULT_CREDENTIAL_CONTAINER_PATH)
    return str(value)


def _session_container_path(config: Mapping[str, Any]) -> str:
    sessions = _sessions_mapping(config)
    value = sessions.get("container_path", DEFAULT_SESSION_CONTAINER_PATH)
    return str(value)


def _resolve_source_path(raw_path: str, project_dir: Path) -> Path:
    path = Path(raw_path).expanduser()
    candidate = path if path.is_absolute() else project_dir / path
    try:
        return candidate.resolve(strict=False)
    except OSError as exc:
        raise CredentialError(f"cannot resolve credential source {candidate}: {exc}") from exc


def _safe_relative_target(raw_target: str | None, key_path: str) -> Path | None:
    if raw_target is None:
        return None
    target = Path(raw_target)
    if target.is_absolute() or any(part == ".." for part in target.parts):
        raise CredentialError(f"{key_path}: must be a relative path within the credential directory")
    return target


def _copy_source_to_credentials(source: CredentialSource, destination_root: Path) -> int:
    source_path = source.path.resolve()
    destination_root = destination_root.resolve()
    if _is_relative_to(source_path, destination_root):
        raise CredentialError("credential source must not be inside the sandbox credential directory")

    if source.target is not None:
        destination = destination_root / source.target
        if source_path.is_dir():
            return _copy_directory_contents(source_path, destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination)
        return 1

    if source_path.is_dir():
        return _copy_directory_contents(source_path, destination_root)
    shutil.copy2(source_path, destination_root / source_path.name)
    return 1


def _copy_directory_contents(source_dir: Path, destination_dir: Path) -> int:
    if not source_dir.exists():
        raise CredentialError(f"credential source does not exist: {source_dir}")
    if not source_dir.is_dir():
        raise CredentialError(f"credential source is not a directory: {source_dir}")

    destination_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for child in sorted(source_dir.iterdir(), key=lambda path: path.name):
        destination = destination_dir / child.name
        if child.is_dir():
            shutil.copytree(child, destination, dirs_exist_ok=True, copy_function=shutil.copy2)
            copied += _count_files(child)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(child, destination)
            copied += 1
    return copied


def _count_files(path: Path) -> int:
    return sum(1 for child in path.rglob("*") if child.is_file())


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False
