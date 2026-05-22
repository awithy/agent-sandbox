"""Lifecycle orchestration entry points.

The CLI intentionally delegates here so parsing stays separate from sandbox
behavior. Later tasks will replace these placeholders with real orchestration.
"""

from __future__ import annotations

from collections.abc import Sequence

from .state import StatePaths


def _not_implemented(command: str) -> int:
    raise NotImplementedError(f"{command} is not implemented yet")


def init() -> int:
    StatePaths.default().ensure_base_dirs()
    return 0


def create(name: str) -> int:
    del name
    return _not_implemented("create")


def start(name: str) -> int:
    del name
    return _not_implemented("start")


def attach(name: str) -> int:
    del name
    return _not_implemented("attach")


def stop(name: str) -> int:
    del name
    return _not_implemented("stop")


def rm(name: str) -> int:
    del name
    return _not_implemented("rm")


def list_sandboxes() -> int:
    return _not_implemented("list")


def status(name: str) -> int:
    del name
    return _not_implemented("status")


def run(name: str | None, *, profiles: Sequence[str], command: Sequence[str]) -> int:
    del name, profiles, command
    return _not_implemented("run")


def logs(name_or_run: str) -> int:
    del name_or_run
    return _not_implemented("logs")


def auth_export(name: str) -> int:
    del name
    return _not_implemented("auth export")


def prune() -> int:
    return _not_implemented("prune")
