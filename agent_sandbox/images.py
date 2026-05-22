"""Container image selection and build planning helpers."""

from __future__ import annotations


class ImageError(RuntimeError):
    """Raised for image selection or build planning failures."""
