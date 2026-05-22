"""Configuration loading, merging, validation, and rendering helpers."""

from __future__ import annotations


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or validated."""
