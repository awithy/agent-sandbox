"""Docker command planning and execution abstractions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class DockerError(RuntimeError):
    """Raised for Docker planning or execution failures."""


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


def bind_mount_args(mounts: list[DockerBindMount]) -> list[str]:
    """Flatten Docker bind mounts into CLI arguments."""

    args: list[str] = []
    for mount in mounts:
        args.extend(mount.as_docker_args())
    return args
