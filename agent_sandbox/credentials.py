"""pi credential discovery, copy, and export helpers."""

from __future__ import annotations


class CredentialError(RuntimeError):
    """Raised for credential copy/export failures."""
