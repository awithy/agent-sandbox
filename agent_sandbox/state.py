"""Host state path and metadata helpers."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

DEFAULT_RETENTION_DAYS = 30
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class StateError(RuntimeError):
    """Raised when sandbox state cannot be prepared or inspected."""


Clock = Callable[[], datetime]
SuffixFactory = Callable[[], str]
InstanceKind = Literal["sandbox", "run"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_metadata_time(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc).replace(microsecond=0)
    return value.isoformat().replace("+00:00", "Z")


def _format_run_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _random_suffix() -> str:
    # Three random bytes give a short six-character suffix while keeping run IDs
    # readable. Collisions are still improbable and callers can inject a factory
    # in tests or stronger uniqueness contexts.
    return secrets.token_hex(3)


def validate_identifier(value: str, *, field: str = "name") -> str:
    """Validate a filesystem-safe sandbox name or run identifier."""

    if not isinstance(value, str) or not _SAFE_NAME_RE.fullmatch(value):
        raise StateError(
            f"invalid {field!s} {value!r}; use letters, numbers, '.', '_' or '-' "
            "and do not include path separators"
        )
    if value in {".", ".."}:
        raise StateError(f"invalid {field!s} {value!r}")
    return value


def generate_run_id(*, clock: Clock | None = None, suffix_factory: SuffixFactory | None = None) -> str:
    """Generate a filesystem-safe ephemeral run ID.

    The ID includes a UTC timestamp and a short random suffix so concurrent runs
    started in the same second do not share a path.
    """

    now = (clock or _utc_now)()
    suffix = (suffix_factory or _random_suffix)()
    suffix = validate_identifier(suffix, field="run id suffix")
    run_id = f"{_format_run_timestamp(now)}-{suffix}"
    return validate_identifier(run_id, field="run id")


@dataclass(frozen=True)
class InstancePaths:
    """Data and log paths for one named sandbox or ephemeral run."""

    kind: InstanceKind
    identifier: str
    data_dir: Path
    log_dir: Path
    credentials_dir: Path
    pi_sessions_dir: Path
    metadata_path: Path
    effective_config_path: Path
    home_dir: Path | None = None

    @property
    def name(self) -> str | None:
        """Return the sandbox name for named sandboxes, otherwise ``None``."""

        return self.identifier if self.kind == "sandbox" else None

    @property
    def run_id(self) -> str | None:
        """Return the ephemeral run ID for runs, otherwise ``None``."""

        return self.identifier if self.kind == "run" else None


@dataclass(frozen=True)
class PruneCandidate:
    """One retained sandbox/run artifact tree considered by prune."""

    instance: InstancePaths
    eligible: bool
    reason: str
    created_at: datetime | None = None
    retention_days: int = DEFAULT_RETENTION_DAYS


@dataclass(frozen=True)
class StatePaths:
    """Resolved agent-sandbox host roots and per-instance path helpers."""

    data_root: Path
    state_root: Path
    config_root: Path

    @classmethod
    def for_home(cls, home: str | Path) -> "StatePaths":
        """Build default roots under a specific home directory."""

        home_path = Path(home).expanduser()
        return cls(
            data_root=home_path / ".local" / "share" / "agent-sandbox",
            state_root=home_path / ".local" / "state" / "agent-sandbox",
            config_root=home_path / ".config" / "agent-sandbox",
        )

    @classmethod
    def default(cls) -> "StatePaths":
        """Build roots for the current user using the documented defaults."""

        return cls.for_home(Path.home())

    def ensure_base_dirs(self) -> None:
        """Create the base data, log/state, and config directories."""

        for root in (self.data_root, self.state_root, self.config_root):
            root.mkdir(parents=True, exist_ok=True)

    def named_sandbox(self, name: str) -> InstancePaths:
        """Return the documented path layout for a named sandbox."""

        safe_name = validate_identifier(name, field="sandbox name")
        data_dir = self.data_root / "sandboxes" / safe_name
        return InstancePaths(
            kind="sandbox",
            identifier=safe_name,
            data_dir=data_dir,
            log_dir=self.state_root / "sandboxes" / safe_name,
            credentials_dir=data_dir / "credentials",
            pi_sessions_dir=data_dir / "pi-sessions",
            home_dir=data_dir / "home",
            metadata_path=data_dir / "metadata.json",
            effective_config_path=data_dir / "effective-config.yaml",
        )

    def run(self, run_id: str) -> InstancePaths:
        """Return the documented path layout for an ephemeral run."""

        safe_run_id = validate_identifier(run_id, field="run id")
        data_dir = self.data_root / "runs" / safe_run_id
        return InstancePaths(
            kind="run",
            identifier=safe_run_id,
            data_dir=data_dir,
            log_dir=self.state_root / "runs" / safe_run_id,
            credentials_dir=data_dir / "credentials",
            pi_sessions_dir=data_dir / "pi-sessions",
            metadata_path=data_dir / "metadata.json",
            effective_config_path=data_dir / "effective-config.yaml",
        )

    def create_named_sandbox(
        self,
        name: str,
        *,
        clock: Clock | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        overwrite_metadata: bool = False,
    ) -> InstancePaths:
        """Create directories and metadata for a named sandbox."""

        sandbox = self.named_sandbox(name)
        self.ensure_instance_dirs(sandbox)
        self.write_metadata(
            sandbox,
            clock=clock,
            retention_days=retention_days,
            overwrite=overwrite_metadata,
        )
        return sandbox

    def create_run(
        self,
        run_id: str | None = None,
        *,
        clock: Clock | None = None,
        suffix_factory: SuffixFactory | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        overwrite_metadata: bool = False,
    ) -> InstancePaths:
        """Create directories and metadata for an ephemeral run."""

        active_clock = clock or _utc_now
        resolved_run_id = run_id or generate_run_id(clock=active_clock, suffix_factory=suffix_factory)
        run = self.run(resolved_run_id)
        self.ensure_instance_dirs(run)
        self.write_metadata(
            run,
            clock=active_clock,
            retention_days=retention_days,
            overwrite=overwrite_metadata,
        )
        return run

    def ensure_instance_dirs(self, instance: InstancePaths) -> None:
        """Create data/log directories for a sandbox or run."""

        self.ensure_base_dirs()
        for directory in (instance.data_dir, instance.log_dir, instance.credentials_dir, instance.pi_sessions_dir):
            directory.mkdir(parents=True, exist_ok=True)
        if instance.home_dir is not None:
            instance.home_dir.mkdir(parents=True, exist_ok=True)

    def write_metadata(
        self,
        instance: InstancePaths,
        *,
        clock: Clock | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        overwrite: bool = False,
    ) -> None:
        """Write metadata required for later retention/prune decisions."""

        if retention_days < 0:
            raise StateError("retention_days must be non-negative")
        if instance.metadata_path.exists() and not overwrite:
            raise StateError(f"metadata already exists: {instance.metadata_path}")

        now = (clock or _utc_now)()
        metadata: dict[str, Any] = {
            "created_at": _format_metadata_time(now),
            "kind": instance.kind,
            "retention_days": retention_days,
        }
        if instance.kind == "sandbox":
            metadata["name"] = instance.identifier
        else:
            metadata["run_id"] = instance.identifier

        instance.metadata_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = instance.metadata_path.with_suffix(instance.metadata_path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(metadata, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(instance.metadata_path)

    def scan_prune_candidates(self, *, now: datetime | None = None) -> list[PruneCandidate]:
        """Return retained instance trees with prune eligibility decisions.

        Prune relies only on per-instance metadata, not current config. Missing
        or malformed metadata is reported as an ineligible candidate so callers
        can audit the skip without deleting anything conservatively.
        """

        active_now = now or _utc_now()
        if active_now.tzinfo is None:
            active_now = active_now.replace(tzinfo=timezone.utc)
        active_now = active_now.astimezone(timezone.utc)

        candidates: list[PruneCandidate] = []
        for kind, collection in (("sandbox", "sandboxes"), ("run", "runs")):
            data_collection = self.data_root / collection
            log_collection = self.state_root / collection
            identifiers = _child_directory_names(data_collection) | _child_directory_names(log_collection)
            for identifier in sorted(identifiers):
                try:
                    validate_identifier(identifier, field=f"{kind} identifier")
                except StateError:
                    # Invalid immediate child names are outside the supported
                    # state model. Do not attempt deletion or construct paths
                    # that validation intentionally rejects.
                    continue

                instance = self._instance_for_kind(kind, identifier)
                boundary_error = _instance_boundary_error(instance, self)
                if boundary_error is not None:
                    candidates.append(PruneCandidate(instance=instance, eligible=False, reason=boundary_error))
                    continue

                metadata, metadata_error = _load_prune_metadata(instance.metadata_path)
                if metadata_error is not None:
                    candidates.append(PruneCandidate(instance=instance, eligible=False, reason=metadata_error))
                    continue

                created_at, created_error = _metadata_created_at(metadata, instance.metadata_path)
                if created_error is not None:
                    candidates.append(PruneCandidate(instance=instance, eligible=False, reason=created_error))
                    continue

                retention_days, retention_error = _metadata_retention_days(metadata, instance.metadata_path)
                if retention_error is not None:
                    candidates.append(PruneCandidate(instance=instance, eligible=False, reason=retention_error))
                    continue

                identity_error = _metadata_identity_error(metadata, instance)
                if identity_error is not None:
                    candidates.append(
                        PruneCandidate(
                            instance=instance,
                            eligible=False,
                            reason=identity_error,
                            created_at=created_at,
                            retention_days=retention_days,
                        )
                    )
                    continue

                eligible_at = created_at + timedelta(days=retention_days)
                eligible = active_now >= eligible_at
                candidates.append(
                    PruneCandidate(
                        instance=instance,
                        eligible=eligible,
                        reason="retention expired" if eligible else "retention not expired",
                        created_at=created_at,
                        retention_days=retention_days,
                    )
                )
        return candidates

    def _instance_for_kind(self, kind: str, identifier: str) -> InstancePaths:
        if kind == "sandbox":
            return self.named_sandbox(identifier)
        if kind == "run":
            return self.run(identifier)
        raise StateError(f"invalid instance kind: {kind}")


def _child_directory_names(path: Path) -> set[str]:
    if not path.exists():
        return set()
    names: set[str] = set()
    for child in path.iterdir():
        if child.is_dir() or child.is_symlink():
            names.add(child.name)
    return names


def _load_prune_metadata(path: Path) -> tuple[dict[str, Any], str | None]:
    if not path.exists():
        return {}, "metadata missing"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {}, f"invalid metadata JSON at {path}: {exc.msg}"
    except OSError as exc:
        return {}, f"metadata unreadable at {path}: {exc}"
    if not isinstance(loaded, dict):
        return {}, f"metadata must be a JSON object: {path}"
    return loaded, None


def _metadata_created_at(metadata: dict[str, Any], path: Path) -> tuple[datetime | None, str | None]:
    raw_created_at = metadata.get("created_at")
    if not isinstance(raw_created_at, str) or not raw_created_at:
        return None, f"metadata missing created_at: {path}"
    try:
        value = datetime.fromisoformat(raw_created_at.replace("Z", "+00:00"))
    except ValueError:
        return None, f"metadata has invalid created_at: {path}"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc), None


def _metadata_retention_days(metadata: dict[str, Any], path: Path) -> tuple[int, str | None]:
    raw_retention = metadata.get("retention_days", DEFAULT_RETENTION_DAYS)
    if isinstance(raw_retention, bool):
        return DEFAULT_RETENTION_DAYS, f"metadata retention_days must be a non-negative integer: {path}"
    try:
        retention_days = int(raw_retention)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS, f"metadata retention_days must be a non-negative integer: {path}"
    if retention_days < 0:
        return DEFAULT_RETENTION_DAYS, f"metadata retention_days must be a non-negative integer: {path}"
    return retention_days, None


def _metadata_identity_error(metadata: dict[str, Any], instance: InstancePaths) -> str | None:
    if metadata.get("kind") != instance.kind:
        return f"metadata kind does not match path for {instance.identifier}"
    key = "name" if instance.kind == "sandbox" else "run_id"
    if metadata.get(key) != instance.identifier:
        return f"metadata {key} does not match path for {instance.identifier}"
    return None


def _instance_boundary_error(instance: InstancePaths, roots: StatePaths) -> str | None:
    for path, root in ((instance.data_dir, roots.data_root), (instance.log_dir, roots.state_root)):
        if path.is_symlink():
            return f"refusing to prune symlinked instance path: {path}"
        try:
            resolved_path = path.resolve()
            resolved_root = root.resolve()
        except OSError as exc:
            return f"could not resolve prune path {path}: {exc}"
        if resolved_path == resolved_root or not _is_relative_to(resolved_path, resolved_root):
            return f"refusing to prune outside agent-sandbox roots: {path}"
    return None


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
