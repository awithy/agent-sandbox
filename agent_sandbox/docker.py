"""Docker command planning and execution abstractions."""

from __future__ import annotations


class DockerError(RuntimeError):
    """Raised for Docker planning or execution failures."""
