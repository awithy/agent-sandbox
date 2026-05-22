"""Host state path and metadata helpers."""

from __future__ import annotations


class StateError(RuntimeError):
    """Raised when sandbox state cannot be prepared or inspected."""
