"""Network allowlist, proxy, and explicit service planning helpers."""

from __future__ import annotations


class NetworkError(RuntimeError):
    """Raised for network planning or lifecycle failures."""
