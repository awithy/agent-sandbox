"""Docker command planning and execution abstractions."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .state import StateError, validate_identifier


class DockerError(RuntimeError):
    """Raised for Docker planning or execution failures."""


InstanceKind = Literal["sandbox", "run"]
NetworkRole = Literal["internal", "egress"]
Executor = Callable[[list[str]], Any]
DEFAULT_CONTAINER_USER = "1000:1000"
DEFAULT_TMUX_SESSION = "agent-sandbox"
_RESOURCE_PREFIX = "agent-sandbox"


@dataclass(frozen=True)
class DockerBindMount:
    """Docker-ready bind mount description.

    The object is intentionally small and independent of Docker availability so
    unit tests can verify command generation without invoking Docker.
    """

    source: Path
    target: str
    read_only: bool

    def to_mount_flag(self) -> str:
        """Render the value passed after Docker's ``--mount`` flag."""

        flag = f"type=bind,src={self.source},dst={self.target}"
        if self.read_only:
            flag += ",readonly"
        return flag

    def as_docker_args(self) -> list[str]:
        """Render this mount as Docker CLI argv elements."""

        return ["--mount", self.to_mount_flag()]


@dataclass(frozen=True)
class DockerRunPlan:
    """A hardened, Docker-CLI-ready main container plan.

    This class performs only command planning and validation. It does not call
    Docker, which keeps hardening behavior unit-testable on hosts without a
    Docker daemon.
    """

    name: str
    image: str
    network: str
    mounts: Sequence[DockerBindMount] = field(default_factory=tuple)
    env: Mapping[str, str] = field(default_factory=dict)
    command: Sequence[str] = field(default_factory=tuple)
    user: str = DEFAULT_CONTAINER_USER
    labels: Mapping[str, str] = field(default_factory=dict)
    network_aliases: Sequence[str] = field(default_factory=tuple)

    def create_args(self) -> list[str]:
        """Return ``docker create`` argv for this plan."""

        self._validate()
        args = [
            "docker",
            "create",
            "--name",
            self.name,
            "--network",
            self.network,
            "--user",
            self.user,
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
        ]
        for alias in self.network_aliases:
            args.extend(["--network-alias", alias])
        for key, value in sorted(self.labels.items()):
            args.extend(["--label", f"{key}={value}"])
        for key, value in sorted(self.env.items()):
            args.extend(["--env", f"{key}={value}"])
        args.extend(bind_mount_args(list(self.mounts)))
        args.append(self.image)
        args.extend(str(part) for part in self.command)
        return args

    def run_args(self, *, remove: bool = False) -> list[str]:
        """Return ``docker run`` argv with the same hardened options."""

        args = self.create_args()
        args[1] = "run"
        if remove:
            args.insert(2, "--rm")
        return args

    def _validate(self) -> None:
        _validate_resource_name(self.name, "container name")
        _validate_resource_name(self.network, "network name")
        if not self.image or not isinstance(self.image, str):
            raise DockerError("image must be a non-empty string")
        if not self.user or not isinstance(self.user, str):
            raise DockerError("container user must be a non-empty string")
        if self.network == "host":
            raise DockerError("host networking is not allowed")
        for alias in self.network_aliases:
            _validate_resource_name(alias, "network alias")
        for mount in self.mounts:
            _validate_mount(mount)
        for key, value in self.env.items():
            if not isinstance(key, str) or not key:
                raise DockerError("environment variable names must be non-empty strings")
            if not isinstance(value, str):
                raise DockerError(f"environment variable {key} must have a string value")


class DockerClient:
    """Small Docker CLI wrapper with injectable execution for tests."""

    def __init__(self, *, executor: Executor | None = None) -> None:
        self._uses_default_executor = executor is None
        self._executor = executor or _default_executor

    def execute(self, args: Sequence[str]) -> Any:
        """Execute Docker argv through the configured executor."""

        return self._executor([str(arg) for arg in args])

    def create_container(self, plan: DockerRunPlan) -> Any:
        return self.execute(plan.create_args())

    def run_container(self, plan: DockerRunPlan, *, remove: bool = False) -> Any:
        return self.execute(plan.run_args(remove=remove))

    def run_container_with_logging(self, plan: DockerRunPlan, *, log_path: str | Path) -> int:
        """Run a container, teeing combined stdout/stderr to console and command.log."""

        args = plan.run_args(remove=False)
        output_path = Path(log_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if self._uses_default_executor:
            return _run_args_streaming(args, output_path)

        result = self.execute(args)
        with output_path.open("a", encoding="utf-8") as handle:
            for stream_name in ("stdout", "stderr"):
                content = getattr(result, stream_name, "")
                if isinstance(content, bytes):
                    content = content.decode(errors="replace")
                if isinstance(content, str) and content:
                    handle.write(content)
        return _result_exit_code(result)

    def start_container(self, name: str) -> Any:
        _validate_resource_name(name, "container name")
        return self.execute(["docker", "start", name])

    def stop_container(self, name: str) -> Any:
        _validate_resource_name(name, "container name")
        return self.execute(["docker", "stop", name])

    def remove_container(self, name: str, *, force: bool = False) -> Any:
        _validate_resource_name(name, "container name")
        args = ["docker", "rm"]
        if force:
            args.append("--force")
        args.append(name)
        return self.execute(args)

    def container_exists(self, name: str) -> bool:
        """Return whether a Docker container exists."""

        _validate_resource_name(name, "container name")
        result = self.execute(["docker", "container", "inspect", name])
        return _result_success(result)

    def container_running(self, name: str) -> bool:
        """Return whether a Docker container is currently running."""

        _validate_resource_name(name, "container name")
        result = self.execute(["docker", "inspect", "-f", "{{.State.Running}}", name])
        stdout = _result_stdout(result).strip().lower()
        if stdout in {"true", "false"}:
            return stdout == "true"
        return bool(result) if isinstance(result, bool) else _result_success(result)

    def network_create(self, name: str, *, internal: bool = False) -> Any:
        return self.execute(network_create_args(name, internal=internal))

    def network_connect(self, network: str, container: str, *, aliases: Sequence[str] = ()) -> Any:
        return self.execute(network_connect_args(network, container, aliases=aliases))

    def network_remove(self, name: str) -> Any:
        return self.execute(network_remove_args(name))

    def attach_tmux(self, container: str, *, session: str = DEFAULT_TMUX_SESSION) -> Any:
        return self.execute(attach_tmux_args(container, session=session))


def network_create_args(name: str, *, internal: bool = False) -> list[str]:
    """Return argv for creating a per-instance Docker bridge network."""

    _validate_resource_name(name, "network name")
    args = ["docker", "network", "create", "--driver", "bridge"]
    if internal:
        args.append("--internal")
    args.append(name)
    return args


def network_connect_args(network: str, container: str, *, aliases: Sequence[str] = ()) -> list[str]:
    """Return argv for connecting a container to a Docker network."""

    _validate_resource_name(network, "network name")
    _validate_resource_name(container, "container name")
    args = ["docker", "network", "connect"]
    for alias in aliases:
        _validate_resource_name(alias, "network alias")
        args.extend(["--alias", alias])
    args.extend([network, container])
    return args


def network_remove_args(name: str) -> list[str]:
    """Return argv for removing a per-instance Docker network."""

    _validate_resource_name(name, "network name")
    return ["docker", "network", "rm", name]


def bind_mount_args(mounts: list[DockerBindMount]) -> list[str]:
    """Flatten Docker bind mounts into CLI arguments."""

    args: list[str] = []
    for mount in mounts:
        args.extend(mount.as_docker_args())
    return args


def create_container_plan(
    *,
    kind: InstanceKind,
    identifier: str,
    image: str = "agent-sandbox/base:latest",
    mounts: Sequence[DockerBindMount] = (),
    env: Mapping[str, str] | None = None,
    command: Sequence[str] = (),
    user: str = DEFAULT_CONTAINER_USER,
    network: str | None = None,
) -> DockerRunPlan:
    """Create a hardened main-container plan for a sandbox or run.

    ``network`` overrides the legacy single-network default. AS-1 callers pass
    the per-instance internal network so the main container is never attached
    to an egress-capable network.
    """

    return DockerRunPlan(
        name=container_name(kind, identifier),
        image=image,
        network=network or network_name(kind, identifier),
        mounts=tuple(mounts),
        env=dict(env or {}),
        command=tuple(command),
        user=user,
        labels={
            "org.agent-sandbox.kind": kind,
            "org.agent-sandbox.id": identifier,
            "org.agent-sandbox.role": "main",
        },
    )


def resource_base_name(kind: InstanceKind, identifier: str) -> str:
    """Return the common Docker resource name prefix for an instance."""

    _validate_kind(kind)
    try:
        safe_identifier = validate_identifier(identifier, field=f"{kind} identifier")
    except StateError as exc:
        raise DockerError(str(exc)) from exc
    return f"{_RESOURCE_PREFIX}-{kind}-{safe_identifier}"


def network_name(kind: InstanceKind, identifier: str, *, role: NetworkRole | None = None) -> str:
    """Return a Docker network name for an instance.

    With no role this preserves the legacy MVP single-network name. AS-1 uses
    role-aware names for the internal-only main-container network and the
    egress-capable sidecar network.
    """

    base = resource_base_name(kind, identifier)
    if role is None:
        return base
    _validate_network_role(role)
    return f"{base}-{role}"


def internal_network_name(kind: InstanceKind, identifier: str) -> str:
    """Return the AS-1 internal-only network name for an instance."""

    return network_name(kind, identifier, role="internal")


def egress_network_name(kind: InstanceKind, identifier: str) -> str:
    """Return the AS-1 egress-capable sidecar network name for an instance."""

    return network_name(kind, identifier, role="egress")


def container_name(kind: InstanceKind, identifier: str, *, role: str = "main") -> str:
    """Return a Docker container name for an instance resource."""

    try:
        safe_role = validate_identifier(role, field="container role")
    except StateError as exc:
        raise DockerError(str(exc)) from exc
    return f"{resource_base_name(kind, identifier)}-{safe_role}"


def attach_tmux_args(container: str, *, session: str = DEFAULT_TMUX_SESSION) -> list[str]:
    """Return argv for attaching to a tmux session inside a container."""

    _validate_resource_name(container, "container name")
    if not session or not isinstance(session, str):
        raise DockerError("tmux session must be a non-empty string")
    return ["docker", "exec", "-it", container, "tmux", "attach", "-t", session]


def _default_executor(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        # Capture only inspect output needed by status helpers. Other Docker
        # commands inherit stdio so interactive attach/exec remains usable.
        capture_output = args[1:2] == ["inspect"] or args[1:3] == ["container", "inspect"]
        return subprocess.run(args, text=True, capture_output=capture_output, check=False)
    except OSError as exc:  # pragma: no cover - depends on host Docker installation
        raise DockerError(f"failed to execute Docker CLI: {exc}") from exc


def _run_args_streaming(args: list[str], log_path: Path) -> int:
    try:
        with subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        ) as process:
            with log_path.open("a", encoding="utf-8") as handle:
                if process.stdout is not None:
                    for chunk in process.stdout:
                        sys.stdout.write(chunk)
                        sys.stdout.flush()
                        handle.write(chunk)
                        handle.flush()
            return int(process.wait())
    except OSError as exc:  # pragma: no cover - depends on host Docker installation
        raise DockerError(f"failed to execute Docker CLI: {exc}") from exc


def _result_success(result: Any) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, int):
        return result == 0
    returncode = getattr(result, "returncode", None)
    if isinstance(returncode, int):
        return returncode == 0
    return bool(result)


def _result_stdout(result: Any) -> str:
    stdout = getattr(result, "stdout", "")
    return stdout if isinstance(stdout, str) else ""


def _result_exit_code(result: Any) -> int:
    if isinstance(result, bool):
        return 0 if result else 1
    if isinstance(result, int):
        return result
    returncode = getattr(result, "returncode", None)
    if isinstance(returncode, int):
        return returncode
    return 0 if _result_success(result) else 1


def _validate_kind(kind: str) -> None:
    if kind not in {"sandbox", "run"}:
        raise DockerError(f"invalid instance kind: {kind}")


def _validate_network_role(role: str) -> None:
    if role not in {"internal", "egress"}:
        raise DockerError(f"invalid network role: {role}")


def _validate_resource_name(name: str, field: str) -> None:
    if not isinstance(name, str) or not name:
        raise DockerError(f"{field} must be a non-empty string")
    # Docker names are more permissive than state identifiers because they also
    # include the agent-sandbox prefix and role suffix. Keep this deliberately
    # narrow so planned names cannot smuggle CLI flag-like values.
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
    if any(ch not in allowed for ch in name) or name.startswith("-"):
        raise DockerError(f"invalid {field}: {name!r}")


def _validate_mount(mount: DockerBindMount) -> None:
    source = Path(mount.source)
    target = mount.target
    if source.name == "docker.sock" or str(source) == "/var/run/docker.sock" or target == "/var/run/docker.sock":
        raise DockerError("Docker socket mounts are not allowed")
    if not target.startswith("/"):
        raise DockerError(f"mount target must be absolute: {target}")
