"""Container image selection and build planning helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_BASE_IMAGE = "agent-sandbox/base:latest"


class ImageError(RuntimeError):
    """Raised for image selection or build planning failures."""


@dataclass(frozen=True)
class ImageBuildPlan:
    """Docker build command plan for an image asset."""

    tag: str
    dockerfile: Path
    context: Path
    build_args: Mapping[str, str] = field(default_factory=dict)

    def args(self) -> list[str]:
        """Return ``docker build`` argv for this image plan."""

        if not self.tag:
            raise ImageError("image tag must be a non-empty string")
        args = ["docker", "build", "-f", str(self.dockerfile), "-t", self.tag]
        for key, value in sorted(self.build_args.items()):
            args.extend(["--build-arg", f"{key}={value}"])
        args.append(str(self.context))
        return args


def select_image(config: Mapping[str, Any]) -> str:
    """Return the image configured for a sandbox/run, or the MVP default."""

    image = config.get("image", DEFAULT_BASE_IMAGE)
    if not isinstance(image, str) or not image.strip():
        raise ImageError("image must be a non-empty string")
    return image


def containers_dir() -> Path:
    """Return the repository/package container assets directory."""

    return Path(__file__).resolve().parent.parent / "containers"


def build_base_image_plan(
    *,
    tag: str = DEFAULT_BASE_IMAGE,
    build_args: Mapping[str, str] | None = None,
) -> ImageBuildPlan:
    """Plan a Docker build for the bundled base image."""

    assets = containers_dir()
    dockerfile = assets / "Dockerfile.base"
    if not dockerfile.exists():
        raise ImageError(f"base Dockerfile not found: {dockerfile}")
    return ImageBuildPlan(tag=tag, dockerfile=dockerfile, context=assets, build_args=dict(build_args or {}))
