from __future__ import annotations

from pathlib import Path

import pytest

from agent_sandbox.sessions import list_session_artifacts, resolve_session_dir
from agent_sandbox.state import StateError, StatePaths


def test_sessions_lookup_finds_named_sandbox_artifacts(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_named_sandbox("dev")
    session = instance.pi_sessions_dir / "session.jsonl"
    session.write_text("{}\n", encoding="utf-8")

    assert resolve_session_dir("dev", state_paths=paths) == instance.pi_sessions_dir
    assert list_session_artifacts("dev", state_paths=paths) == [session]


def test_sessions_lookup_finds_run_artifacts(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    instance = paths.create_run("20260101T000000Z-abcdef")
    nested = instance.pi_sessions_dir / "nested"
    nested.mkdir()
    session = nested / "session.jsonl"
    session.write_text("{}\n", encoding="utf-8")

    assert resolve_session_dir("20260101T000000Z-abcdef", state_paths=paths) == instance.pi_sessions_dir
    assert list_session_artifacts("20260101T000000Z-abcdef", state_paths=paths) == [session]


def test_sessions_lookup_requires_existing_instance(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")

    with pytest.raises(StateError, match="no retained sessions"):
        resolve_session_dir("missing", state_paths=paths)
