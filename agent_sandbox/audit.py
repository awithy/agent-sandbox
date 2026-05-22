"""Audit event and artifact helpers."""

from __future__ import annotations


class AuditError(RuntimeError):
    """Raised when audit artifacts cannot be written or read."""
