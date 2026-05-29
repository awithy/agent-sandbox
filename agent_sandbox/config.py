"""Configuration loading, merging, validation, and rendering helpers."""

from __future__ import annotations

import copy
import sysconfig
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .docker import DockerBindMount
from .state import DEFAULT_RETENTION_DAYS


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or validated."""


ConfigDict = dict[str, Any]

_COLLECTION_KEYS = {"profiles", "sandboxes", "runs"}
_HTTP_MODES = {"allowlist", "open", "none"}
_DEFAULT_HTTP_DENY_PRIVATE = True
_DEFAULT_CONFIG: ConfigDict = {
    "retention": {"days": DEFAULT_RETENTION_DAYS},
    "http_allowlist": [],
    "network": {},
    "mounts": [],
    "env": {},
    "credentials": {"mode": "copy"},
    "sessions": {"persist": True},
    "services": [],
    "profiles": {},
    "sandboxes": {},
    "runs": {},
}
_BUILTIN_PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"


@dataclass(frozen=True)
class ConfigOverrides:
    """CLI-derived configuration additions.

    ``values`` is a normal configuration fragment. ``profiles`` represents
    repeated CLI ``--profile`` flags and is appended to any profiles selected by
    a sandbox/run definition.
    """

    values: Mapping[str, Any] = field(default_factory=dict)
    profiles: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True)
class ResolvedConfig:
    """Effective configuration plus source context for one sandbox/run."""

    config: ConfigDict
    project_dir: Path
    source_config: ConfigDict
    selected_profiles: list[str]


def built_in_defaults() -> ConfigDict:
    """Return a copy of the built-in default configuration."""

    return copy.deepcopy(_DEFAULT_CONFIG)


def load_yaml_config(path: str | Path | None) -> ConfigDict:
    """Load one YAML config file.

    Missing files are treated as empty config fragments. Existing files must
    contain a YAML mapping at the document root.
    """

    if path is None:
        return {}
    config_path = Path(path).expanduser()
    if not config_path.exists():
        return {}
    try:
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:  # pragma: no cover - message shape is PyYAML-specific
        raise ConfigError(f"failed to parse YAML config {config_path}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigError(f"config root in {config_path} must be a mapping")
    return copy.deepcopy(loaded)


def merge_config(base: Mapping[str, Any], override: Mapping[str, Any]) -> ConfigDict:
    """Merge two config fragments without mutating either input.

    Merge rules are deterministic and match the MVP design: scalars replace,
    maps recursively merge, primitive lists append/de-duplicate preserving first
    occurrence, and lists of named objects merge by ``name``.
    """

    if not isinstance(base, Mapping) or not isinstance(override, Mapping):
        raise TypeError("merge_config expects mapping inputs")
    result = copy.deepcopy(dict(base))
    for key, override_value in override.items():
        if key in result:
            result[key] = _merge_value(result[key], override_value)
        else:
            result[key] = copy.deepcopy(override_value)
    return result


def _merge_value(base_value: Any, override_value: Any) -> Any:
    if isinstance(base_value, Mapping) and isinstance(override_value, Mapping):
        return merge_config(base_value, override_value)
    if isinstance(base_value, list) and isinstance(override_value, list):
        return _merge_list(base_value, override_value)
    return copy.deepcopy(override_value)


def _merge_list(base_list: list[Any], override_list: list[Any]) -> list[Any]:
    if _is_named_object_list(base_list) or _is_named_object_list(override_list):
        return _merge_named_object_list(base_list, override_list)
    merged: list[Any] = []
    for item in [*base_list, *override_list]:
        item_copy = copy.deepcopy(item)
        if item_copy not in merged:
            merged.append(item_copy)
    return merged


def _is_named_object_list(values: list[Any]) -> bool:
    return any(isinstance(item, Mapping) and "name" in item for item in values)


def _merge_named_object_list(base_list: list[Any], override_list: list[Any]) -> list[Any]:
    merged = copy.deepcopy(base_list)
    name_to_index = {
        item["name"]: index
        for index, item in enumerate(merged)
        if isinstance(item, Mapping) and isinstance(item.get("name"), str)
    }
    for item in override_list:
        item_copy = copy.deepcopy(item)
        if isinstance(item_copy, Mapping) and isinstance(item_copy.get("name"), str):
            name = item_copy["name"]
            if name in name_to_index and isinstance(merged[name_to_index[name]], Mapping):
                merged[name_to_index[name]] = merge_config(merged[name_to_index[name]], item_copy)
            else:
                name_to_index[name] = len(merged)
                merged.append(item_copy)
        else:
            merged.append(item_copy)
    return merged


def default_host_config_path() -> Path:
    """Return the documented host config path for the current user."""

    return Path.home() / ".config" / "agent-sandbox" / "config.yaml"


def default_project_config_path(project_dir: str | Path | None = None) -> Path:
    """Return the project config path under ``project_dir`` or CWD."""

    return Path(project_dir or Path.cwd()) / "agent-sandbox.yaml"


def builtin_profile_dirs() -> list[Path]:
    """Return candidate directories for bundled built-in profile YAML files."""

    candidates = [_BUILTIN_PROFILE_DIR]
    data_root = sysconfig.get_path("data")
    if data_root:
        candidates.append(Path(data_root) / "share" / "agent-sandbox" / "profiles")
    unique: list[Path] = []
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved not in unique:
            unique.append(resolved)
    return unique


def load_builtin_profiles(profile_dirs: Sequence[str | Path] | None = None) -> ConfigDict:
    """Load bundled optional profiles from ``profiles/*.yaml``.

    Profile files may either contain a normal ``profiles:`` mapping or a single
    profile body, in which case the profile name is taken from the file stem.
    The loader only contributes profile definitions; selecting them remains
    explicit in sandbox/run config or CLI flags.
    """

    config: ConfigDict = {"profiles": {}}
    dirs = [Path(path) for path in profile_dirs] if profile_dirs is not None else builtin_profile_dirs()
    for profile_dir in dirs:
        if not profile_dir.exists():
            continue
        for profile_file in sorted(profile_dir.glob("*.yaml")):
            loaded = load_yaml_config(profile_file)
            if not loaded:
                continue
            fragment = _profile_fragment_from_file(profile_file, loaded)
            config = merge_config(config, fragment)
    return config


def _profile_fragment_from_file(profile_file: Path, loaded: Mapping[str, Any]) -> ConfigDict:
    if "profiles" in loaded:
        profiles = _optional_mapping(loaded.get("profiles"), f"{profile_file}:profiles")
        for name, profile in profiles.items():
            if not isinstance(name, str) or not name:
                raise ConfigError(f"{profile_file}: profile names must be non-empty strings")
            _optional_mapping(profile, f"{profile_file}:profiles.{name}")
        return {"profiles": copy.deepcopy(dict(profiles))}

    # Convenience form for one-file-per-profile built-ins.
    _optional_mapping(loaded, str(profile_file))
    return {"profiles": {profile_file.stem: copy.deepcopy(dict(loaded))}}


def _load_file_source_config(
    *,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
) -> ConfigDict:
    """Load and merge built-ins, built-in profiles, host config, and project config."""

    config = built_in_defaults()
    config = merge_config(config, load_builtin_profiles())
    host_path = default_host_config_path() if host_config_path is None else host_config_path
    project_path = default_project_config_path() if project_config_path is None else project_config_path
    config = merge_config(config, load_yaml_config(host_path))
    config = merge_config(
        config,
        load_yaml_config(project_path),
    )
    return config


def load_source_config(
    *,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
    cli_overrides: ConfigOverrides | None = None,
) -> ConfigDict:
    """Load sources in documented order: built-ins, host, project, CLI."""

    overrides = cli_overrides or ConfigOverrides()
    config = _load_file_source_config(
        host_config_path=host_config_path,
        project_config_path=project_config_path,
    )
    if overrides.values:
        config = merge_config(config, dict(overrides.values))
    return config


def resolve_named_sandbox_config(
    name: str,
    *,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
    cli_overrides: ConfigOverrides | None = None,
) -> ResolvedConfig:
    """Resolve effective configuration for a named sandbox."""

    source = _load_file_source_config(
        host_config_path=host_config_path,
        project_config_path=project_config_path,
    )
    sandboxes = _mapping_at(source, "sandboxes")
    sandbox_fragment = (
        _optional_mapping(sandboxes.get(name), f"sandboxes.{name}")
        if name in sandboxes
        else {}
    )
    return _resolve_instance(
        source,
        instance_fragment=sandbox_fragment,
        instance_key="sandbox",
        identifier=name,
        project_config_path=project_config_path,
        cli_overrides=cli_overrides,
    )


def resolve_ephemeral_run_config(
    name: str | None = None,
    *,
    host_config_path: str | Path | None = None,
    project_config_path: str | Path | None = None,
    cli_overrides: ConfigOverrides | None = None,
) -> ResolvedConfig:
    """Resolve effective configuration for an ephemeral run."""

    source = _load_file_source_config(
        host_config_path=host_config_path,
        project_config_path=project_config_path,
    )
    runs = _mapping_at(source, "runs")
    run_fragment = (
        _optional_mapping(runs.get(name), f"runs.{name}")
        if name and name in runs
        else {}
    )
    return _resolve_instance(
        source,
        instance_fragment=run_fragment,
        instance_key="run",
        identifier=name,
        project_config_path=project_config_path,
        cli_overrides=cli_overrides,
    )


def _resolve_instance(
    source: ConfigDict,
    *,
    instance_fragment: Mapping[str, Any],
    instance_key: str,
    identifier: str | None,
    project_config_path: str | Path | None,
    cli_overrides: ConfigOverrides | None,
) -> ResolvedConfig:
    overrides = cli_overrides or ConfigOverrides()
    profiles = _selected_profiles(instance_fragment, overrides.profiles)
    effective = _global_fragment(source)
    profile_definitions = _mapping_at(source, "profiles")
    for profile in profiles:
        if profile not in profile_definitions:
            raise ConfigError(f"profiles.{profile}: selected profile is not defined")
        effective = merge_config(
            effective,
            _optional_mapping(profile_definitions[profile], f"profiles.{profile}"),
        )
    effective = merge_config(effective, _strip_selection_keys(instance_fragment))
    if overrides.values:
        effective = merge_config(effective, dict(overrides.values))
    effective["selected_profiles"] = profiles
    if identifier is not None:
        effective[instance_key] = identifier
    effective["network"] = _network_with_normalized_http_policy(effective)
    project_dir = _project_dir(project_config_path)
    validate_config(effective)
    effective["mounts"] = normalized_mount_config(effective.get("mounts", []), project_dir=project_dir)
    return ResolvedConfig(
        config=effective,
        project_dir=project_dir,
        source_config=copy.deepcopy(source),
        selected_profiles=profiles,
    )


def _global_fragment(source: Mapping[str, Any]) -> ConfigDict:
    return {key: copy.deepcopy(value) for key, value in source.items() if key not in _COLLECTION_KEYS}


def _strip_selection_keys(fragment: Mapping[str, Any]) -> ConfigDict:
    return {key: copy.deepcopy(value) for key, value in fragment.items() if key != "profiles"}


def _selected_profiles(fragment: Mapping[str, Any], cli_profiles: Sequence[str]) -> list[str]:
    raw_profiles = fragment.get("profiles", [])
    if raw_profiles is None:
        raw_profiles = []
    if not isinstance(raw_profiles, list):
        raise ConfigError("profiles: selected profiles must be a list of strings")
    selected: list[str] = []
    for profile in [*raw_profiles, *cli_profiles]:
        if not isinstance(profile, str) or not profile:
            raise ConfigError("profiles: selected profiles must be non-empty strings")
        if profile not in selected:
            selected.append(profile)
    return selected


def _mapping_at(config: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = config.get(key, {})
    return _optional_mapping(value, key)


def _optional_mapping(value: Any, key_path: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError(f"{key_path}: must be a mapping")
    return value


def _project_dir(project_config_path: str | Path | None) -> Path:
    if project_config_path is None:
        return default_project_config_path().parent.resolve()
    return Path(project_config_path).expanduser().resolve().parent


def normalized_http_policy(config: Mapping[str, Any]) -> ConfigDict:
    """Return normalized ``network.http`` policy for an effective config.

    Legacy ``http_allowlist`` remains supported. If ``network.http.mode`` is
    omitted, the policy is allowlist mode regardless of whether the allowlist is
    empty. Explicit ``open`` or ``none`` modes reject non-empty legacy
    allowlists because those entries would otherwise be ignored.
    """

    network = _optional_mapping(config.get("network", {}), "network")
    http = _optional_mapping(network.get("http", {}), "network.http")
    policy = copy.deepcopy(dict(http))

    raw_mode = policy.get("mode")
    if raw_mode is None:
        mode = "allowlist"
    elif isinstance(raw_mode, str) and raw_mode in _HTTP_MODES:
        mode = raw_mode
    else:
        allowed = ", ".join(sorted(_HTTP_MODES))
        raise ConfigError(f"network.http.mode: must be one of {allowed}")

    raw_deny_private = policy.get("deny_private", _DEFAULT_HTTP_DENY_PRIVATE)
    if not isinstance(raw_deny_private, bool):
        raise ConfigError("network.http.deny_private: must be a boolean")

    allowlist = config.get("http_allowlist", [])
    _validate_string_list(allowlist, "http_allowlist")
    if allowlist and mode in {"open", "none"}:
        raise ConfigError(
            f"network.http.mode: {mode!r} cannot be combined with http_allowlist; "
            "use mode 'allowlist' or remove the allowlist"
        )

    proxy_image = policy.get("proxy_image")
    if proxy_image is not None and (not isinstance(proxy_image, str) or not proxy_image):
        raise ConfigError("network.http.proxy_image: must be a non-empty string")

    policy["mode"] = mode
    policy["deny_private"] = raw_deny_private
    return policy


def _network_with_normalized_http_policy(config: Mapping[str, Any]) -> ConfigDict:
    network = copy.deepcopy(dict(_optional_mapping(config.get("network", {}), "network")))
    network["http"] = normalized_http_policy(config)
    return network


def _validate_network(config: Mapping[str, Any]) -> None:
    # Normalization performs all current network.http schema and compatibility
    # validation while preserving optional future network subsections.
    normalized_http_policy(config)


def validate_config(config: Mapping[str, Any]) -> None:
    """Validate the effective config and raise actionable errors."""

    retention = _optional_mapping(config.get("retention", {}), "retention")
    days = retention.get("days", DEFAULT_RETENTION_DAYS)
    if not isinstance(days, int) or days < 0:
        raise ConfigError("retention.days: must be a non-negative integer")

    _validate_string_list(config.get("http_allowlist", []), "http_allowlist")
    _validate_network(config)
    _validate_env(config.get("env", {}))
    _validate_credentials(config.get("credentials", {}))
    _validate_sessions(config.get("sessions", {}))
    _validate_mounts(config.get("mounts", []))
    _validate_services(config.get("services", []))
    selected = config.get("selected_profiles", [])
    _validate_string_list(selected, "selected_profiles")


def _validate_string_list(value: Any, key_path: str) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise ConfigError(f"{key_path}: must be a list of strings")
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item:
            raise ConfigError(f"{key_path}[{index}]: must be a non-empty string")


def _validate_env(value: Any) -> None:
    env = _optional_mapping(value, "env")
    for key, env_value in env.items():
        if not isinstance(key, str) or not key:
            raise ConfigError("env: keys must be non-empty strings")
        if not isinstance(env_value, (str, int, float, bool)) and env_value is not None:
            raise ConfigError(f"env.{key}: value must be scalar")


def _validate_credentials(value: Any) -> None:
    credentials = _optional_mapping(value, "credentials")
    mode = credentials.get("mode", "copy")
    if mode not in {"copy", "none"}:
        raise ConfigError("credentials.mode: must be 'copy' or 'none'")
    sources = credentials.get("sources")
    if sources is not None:
        if not isinstance(sources, list):
            raise ConfigError("credentials.sources: must be a list")
        for index, source in enumerate(sources):
            key = f"credentials.sources[{index}]"
            if isinstance(source, str):
                if not source:
                    raise ConfigError(f"{key}: must be a non-empty string")
            elif isinstance(source, Mapping):
                if not isinstance(source.get("path"), str) or not source.get("path"):
                    raise ConfigError(f"{key}.path: must be a non-empty string")
                if "target" in source:
                    if not isinstance(source["target"], str) or not source["target"]:
                        raise ConfigError(f"{key}.target: must be a non-empty string")
                    target = Path(source["target"])
                    if target.is_absolute() or any(part == ".." for part in target.parts):
                        raise ConfigError(f"{key}.target: must be relative within the credential directory")
            else:
                raise ConfigError(f"{key}: must be a string or mapping")
    container_path = credentials.get("container_path")
    if container_path is not None and (not isinstance(container_path, str) or not container_path.startswith("/")):
        raise ConfigError("credentials.container_path: must be an absolute container path")
    export_destination = credentials.get("export_destination")
    if export_destination is not None and (not isinstance(export_destination, str) or not export_destination):
        raise ConfigError("credentials.export_destination: must be a non-empty string")


def _validate_sessions(value: Any) -> None:
    sessions = _optional_mapping(value, "sessions")
    persist = sessions.get("persist", True)
    if not isinstance(persist, bool):
        raise ConfigError("sessions.persist: must be a boolean")
    container_path = sessions.get("container_path")
    if container_path is not None and (not isinstance(container_path, str) or not container_path.startswith("/")):
        raise ConfigError("sessions.container_path: must be an absolute container path")


def _validate_mounts(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise ConfigError("mounts: must be a list")
    for index, mount in enumerate(value):
        _validate_mount_schema(mount, index)


def _validate_mount_schema(mount: Any, index: int) -> Mapping[str, Any]:
    key = f"mounts[{index}]"
    if not isinstance(mount, Mapping):
        raise ConfigError(f"{key}: must be a mapping")
    for required in ("source", "target", "mode"):
        if required not in mount or mount[required] in (None, ""):
            raise ConfigError(f"{key}.{required}: is required")
        if not isinstance(mount[required], str):
            raise ConfigError(f"{key}.{required}: must be a string")
    if mount["mode"] not in {"ro", "rw"}:
        raise ConfigError(f"{key}.mode: must be 'ro' or 'rw'")
    if not mount["target"].startswith("/"):
        raise ConfigError(f"{key}.target: must be an absolute container path")
    if "name" in mount and (not isinstance(mount["name"], str) or not mount["name"]):
        raise ConfigError(f"{key}.name: must be a non-empty string")
    if "allow_home" in mount and not isinstance(mount["allow_home"], bool):
        raise ConfigError(f"{key}.allow_home: must be a boolean")
    return mount


def resolve_mounts(
    mounts: Any,
    *,
    project_dir: str | Path,
    home_dir: str | Path | None = None,
) -> list[DockerBindMount]:
    """Resolve and validate configured mounts into Docker-ready bind mounts.

    Relative host sources are resolved against the directory containing the
    project ``agent-sandbox.yaml``. Host paths must already exist; the resolver
    does not create them implicitly.
    """

    if mounts is None:
        return []
    if not isinstance(mounts, list):
        raise ConfigError("mounts: must be a list")

    resolved: list[DockerBindMount] = []
    project_base = Path(project_dir).expanduser().resolve()
    home_base = Path(home_dir).expanduser().resolve() if home_dir is not None else Path.home().resolve()

    for index, mount in enumerate(mounts):
        mount_map = _validate_mount_schema(mount, index)
        source = _resolve_mount_source(mount_map["source"], project_base, index)
        _reject_dangerous_mount_source(source, mount_map, index, home_base)
        resolved.append(
            DockerBindMount(
                source=source,
                target=mount_map["target"],
                read_only=mount_map["mode"] == "ro",
            )
        )
    return resolved


def normalized_mount_config(
    mounts: Any,
    *,
    project_dir: str | Path,
    home_dir: str | Path | None = None,
) -> list[ConfigDict]:
    """Return mount config with absolute host source paths after safety checks."""

    if mounts is None:
        return []
    if not isinstance(mounts, list):
        raise ConfigError("mounts: must be a list")

    project_base = Path(project_dir).expanduser().resolve()
    home_base = Path(home_dir).expanduser().resolve() if home_dir is not None else Path.home().resolve()
    normalized: list[ConfigDict] = []
    for index, mount in enumerate(mounts):
        mount_map = _validate_mount_schema(mount, index)
        source = _resolve_mount_source(mount_map["source"], project_base, index)
        _reject_dangerous_mount_source(source, mount_map, index, home_base)
        item = copy.deepcopy(dict(mount_map))
        item["source"] = str(source)
        normalized.append(item)
    return normalized


def _resolve_mount_source(raw_source: str, project_dir: Path, index: int) -> Path:
    source_path = Path(raw_source).expanduser()
    if _looks_like_docker_socket(source_path):
        raise ConfigError(f"mounts[{index}].source: Docker socket mounts are not allowed")
    candidate = source_path if source_path.is_absolute() else project_dir / source_path
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConfigError(f"mounts[{index}].source: host path does not exist: {candidate}") from exc
    except OSError as exc:
        raise ConfigError(f"mounts[{index}].source: cannot resolve host path {candidate}: {exc}") from exc
    return resolved


def _reject_dangerous_mount_source(
    source: Path,
    mount: Mapping[str, Any],
    index: int,
    home_dir: Path,
) -> None:
    if _looks_like_docker_socket(source):
        raise ConfigError(f"mounts[{index}].source: Docker socket mounts are not allowed")

    if source == Path(source.anchor):
        raise ConfigError(f"mounts[{index}].source: refusing to mount filesystem root")

    allow_home = mount.get("allow_home", False) is True
    if source == home_dir and not allow_home:
        raise ConfigError(
            f"mounts[{index}].source: refusing to mount the host home directory; "
            "set allow_home: true on this mount to opt in"
        )
    if source in home_dir.parents:
        raise ConfigError(f"mounts[{index}].source: refusing to mount a parent of the host home directory")


def _looks_like_docker_socket(path: Path) -> bool:
    return path.name == "docker.sock" or str(path) == "/var/run/docker.sock"


def docker_bind_mounts_from_config(config: Mapping[str, Any]) -> list[DockerBindMount]:
    """Convert an already-resolved effective config into Docker bind mounts."""

    mounts = config.get("mounts", [])
    # Effective configs have absolute sources. Passing '/' as project_dir avoids
    # dependence on the caller's current working directory while preserving
    # safety checks and source existence validation.
    return resolve_mounts(mounts, project_dir=Path("/"))


def _validate_services(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise ConfigError("services: must be a list")
    for index, service in enumerate(value):
        key = f"services[{index}]"
        if not isinstance(service, Mapping):
            raise ConfigError(f"{key}: must be a mapping")
        if "name" not in service or service["name"] in (None, ""):
            raise ConfigError(f"{key}.name: is required")
        if "host" not in service and "target_host" not in service:
            raise ConfigError(f"{key}.host: is required")
        if "port" not in service and "target_port" not in service:
            raise ConfigError(f"{key}.port: is required")
        if "sandbox_endpoint" not in service or service["sandbox_endpoint"] in (None, ""):
            raise ConfigError(f"{key}.sandbox_endpoint: is required")
        if "sandbox_port" not in service and "local_port" not in service:
            raise ConfigError(f"{key}.sandbox_port: is required")
        if not isinstance(service["name"], str) or not service["name"]:
            raise ConfigError(f"{key}.name: must be a non-empty string")
        if not isinstance(service["sandbox_endpoint"], str) or not service["sandbox_endpoint"]:
            raise ConfigError(f"{key}.sandbox_endpoint: must be a non-empty string")
        for port_key in ("port", "target_port", "sandbox_port", "local_port"):
            if port_key in service:
                _validate_port(service[port_key], f"{key}.{port_key}")
        if "enabled" in service and not isinstance(service["enabled"], bool):
            raise ConfigError(f"{key}.enabled: must be a boolean")


def _validate_port(value: Any, key_path: str) -> None:
    if not isinstance(value, int) or not (1 <= value <= 65535):
        raise ConfigError(f"{key_path}: must be an integer from 1 to 65535")


def write_effective_config(path: str | Path, config: Mapping[str, Any]) -> None:
    """Persist an effective configuration YAML file atomically enough for MVP."""

    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output.with_suffix(output.suffix + ".tmp")
    tmp_path.write_text(yaml.safe_dump(dict(config), sort_keys=False), encoding="utf-8")
    tmp_path.replace(output)
