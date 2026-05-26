"""pi session artifact lookup helpers."""

from __future__ import annotations

from pathlib import Path

from .state import StateError, StatePaths, validate_identifier


def resolve_session_dir(name_or_run: str, *, state_paths: StatePaths | None = None) -> Path:
    """Return the retained pi session directory for a sandbox name or run id."""

    identifier = validate_identifier(name_or_run, field="sandbox name or run id")
    paths = state_paths or StatePaths.default()
    sandbox = paths.named_sandbox(identifier)
    if sandbox.data_dir.exists():
        return sandbox.pi_sessions_dir
    run = paths.run(identifier)
    if run.data_dir.exists():
        return run.pi_sessions_dir
    raise StateError(f"no retained sessions for {name_or_run!r}")


def list_session_artifacts(name_or_run: str, *, state_paths: StatePaths | None = None) -> list[Path]:
    """List retained pi session files for a sandbox or run, sorted by path."""

    session_dir = resolve_session_dir(name_or_run, state_paths=state_paths)
    if not session_dir.exists():
        return []
    return sorted(path for path in session_dir.rglob("*") if path.is_file())


def list_sessions(name_or_run: str) -> int:
    """Print retained pi session artifacts for a sandbox or run."""

    session_dir = resolve_session_dir(name_or_run)
    artifacts = list_session_artifacts(name_or_run)
    if artifacts:
        for artifact in artifacts:
            print(artifact)
    else:
        print(session_dir)
    return 0
