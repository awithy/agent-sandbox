from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

import pytest

from agent_sandbox.state import DEFAULT_RETENTION_DAYS, StateError, StatePaths, generate_run_id


def fixed_now() -> datetime:
    return datetime(2026, 5, 22, 8, 30, 5, tzinfo=timezone.utc)


def test_default_roots_are_derived_from_home(tmp_path: Path):
    home = tmp_path / "home"

    paths = StatePaths.for_home(home)

    assert paths.data_root == home / ".local" / "share" / "agent-sandbox"
    assert paths.state_root == home / ".local" / "state" / "agent-sandbox"
    assert paths.config_root == home / ".config" / "agent-sandbox"


def test_init_creates_base_directories(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path)

    paths.ensure_base_dirs()

    assert paths.data_root.is_dir()
    assert paths.state_root.is_dir()
    assert paths.config_root.is_dir()


def test_named_sandbox_layout_and_metadata(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path)

    sandbox = paths.create_named_sandbox("dev", clock=fixed_now, retention_days=14)

    assert sandbox.data_dir == paths.data_root / "sandboxes" / "dev"
    assert sandbox.log_dir == paths.state_root / "sandboxes" / "dev"
    assert sandbox.credentials_dir.is_dir()
    assert sandbox.pi_sessions_dir.is_dir()
    assert sandbox.home_dir == sandbox.data_dir / "home"
    assert sandbox.home_dir.is_dir()
    assert sandbox.effective_config_path == sandbox.data_dir / "effective-config.yaml"

    metadata = json.loads(sandbox.metadata_path.read_text(encoding="utf-8"))
    assert metadata == {
        "created_at": "2026-05-22T08:30:05Z",
        "kind": "sandbox",
        "name": "dev",
        "retention_days": 14,
    }


def test_ephemeral_run_layout_and_generated_id(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path)

    run = paths.create_run(clock=fixed_now, suffix_factory=lambda: "a1b2c3")

    assert run.identifier == "20260522T083005Z-a1b2c3"
    assert run.data_dir == paths.data_root / "runs" / run.identifier
    assert run.log_dir == paths.state_root / "runs" / run.identifier
    assert run.credentials_dir.is_dir()
    assert run.pi_sessions_dir.is_dir()
    assert run.home_dir is None

    metadata = json.loads(run.metadata_path.read_text(encoding="utf-8"))
    assert metadata["kind"] == "run"
    assert metadata["run_id"] == run.identifier
    assert metadata["retention_days"] == DEFAULT_RETENTION_DAYS


def test_run_id_generation_is_unique_for_concurrent_calls():
    lock = Lock()
    counter = 0

    def next_suffix() -> str:
        nonlocal counter
        with lock:
            counter += 1
            return f"{counter:06x}"

    with ThreadPoolExecutor(max_workers=8) as executor:
        run_ids = list(
            executor.map(
                lambda _: generate_run_id(clock=fixed_now, suffix_factory=next_suffix),
                range(100),
            )
        )

    assert len(run_ids) == len(set(run_ids))
    assert all(run_id.startswith("20260522T083005Z-") for run_id in run_ids)


def test_metadata_is_not_overwritten_without_explicit_permission(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path)
    sandbox = paths.create_named_sandbox("dev", clock=fixed_now)

    with pytest.raises(StateError, match="metadata already exists"):
        paths.write_metadata(sandbox, clock=fixed_now)

    paths.write_metadata(sandbox, clock=fixed_now, retention_days=7, overwrite=True)
    metadata = json.loads(sandbox.metadata_path.read_text(encoding="utf-8"))
    assert metadata["retention_days"] == 7


@pytest.mark.parametrize("name", ["../dev", "dev/work", ".", "", "dev space"])
def test_rejects_unsafe_sandbox_names(tmp_path: Path, name: str):
    paths = StatePaths.for_home(tmp_path)

    with pytest.raises(StateError):
        paths.named_sandbox(name)
