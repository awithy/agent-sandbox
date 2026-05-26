from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from agent_sandbox.lifecycle import prune_retained
from agent_sandbox.state import DEFAULT_RETENTION_DAYS, StatePaths


def fixed_now() -> datetime:
    return datetime(2026, 4, 26, 12, 0, 0, tzinfo=timezone.utc)


def make_time(day: int) -> datetime:
    return datetime(2026, 4, day, 12, 0, 0, tzinfo=timezone.utc)


def clock_for(day: int):
    return lambda: make_time(day)


class FakeDocker:
    def __init__(self, *, running: set[str] | None = None) -> None:
        self.running = running or set()

    def container_running(self, name: str) -> bool:
        return name in self.running


def test_prune_removes_eligible_artifacts_and_preserves_current(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    old = paths.create_run("old-run", clock=clock_for(1), retention_days=7)
    old_log = old.log_dir / "command.log"
    old_log.write_text("old", encoding="utf-8")
    current = paths.create_run("current-run", clock=clock_for(20), retention_days=30)
    current_log = current.log_dir / "command.log"
    current_log.write_text("current", encoding="utf-8")

    removed = prune_retained(state_paths=paths, now=fixed_now(), docker_client=FakeDocker())

    assert removed == 1
    assert not old.data_dir.exists()
    assert not old.log_dir.exists()
    assert current.data_dir.exists()
    assert current_log.exists()

    prune_events = (paths.state_root / "prune-events.log").read_text(encoding="utf-8").splitlines()
    assert any('"action": "prune.remove"' in line and '"id": "old-run"' in line for line in prune_events)
    assert any('"action": "prune.skip"' in line and '"id": "current-run"' in line for line in prune_events)


def test_prune_uses_default_retention_when_metadata_omits_retention(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    run = paths.create_run("default-retention", clock=clock_for(1), retention_days=3)
    metadata = json.loads(run.metadata_path.read_text(encoding="utf-8"))
    del metadata["retention_days"]
    run.metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    candidates = paths.scan_prune_candidates(now=fixed_now())

    [candidate] = candidates
    assert candidate.retention_days == DEFAULT_RETENTION_DAYS
    assert candidate.eligible is False


def test_prune_dry_run_reports_without_deleting(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    run = paths.create_run("old-run", clock=clock_for(1), retention_days=7)

    removed = prune_retained(state_paths=paths, now=fixed_now(), docker_client=FakeDocker(), dry_run=True)

    assert removed == 0
    assert run.data_dir.exists()
    events = (paths.state_root / "prune-events.log").read_text(encoding="utf-8")
    assert "prune.dry-run" in events


def test_prune_skips_missing_and_corrupt_metadata(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    missing = paths.data_root / "runs" / "missing-meta"
    missing.mkdir(parents=True)
    corrupt = paths.data_root / "runs" / "corrupt-meta"
    corrupt.mkdir(parents=True)
    (corrupt / "metadata.json").write_text("not-json", encoding="utf-8")

    removed = prune_retained(state_paths=paths, now=fixed_now(), docker_client=FakeDocker())

    assert removed == 0
    assert missing.exists()
    assert corrupt.exists()
    events = [json.loads(line) for line in (paths.state_root / "prune-events.log").read_text(encoding="utf-8").splitlines()]
    reasons = {event["details"]["id"]: event["details"]["reason"] for event in events}
    assert reasons["missing-meta"] == "metadata missing"
    assert reasons["corrupt-meta"].startswith("invalid metadata JSON")


def test_prune_does_not_delete_running_named_sandbox(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    sandbox = paths.create_named_sandbox("dev", clock=clock_for(1), retention_days=7)

    removed = prune_retained(
        state_paths=paths,
        now=fixed_now(),
        docker_client=FakeDocker(running={"agent-sandbox-sandbox-dev-main"}),
    )

    assert removed == 0
    assert sandbox.data_dir.exists()
    events = (paths.state_root / "prune-events.log").read_text(encoding="utf-8")
    assert "sandbox container is running" in events


def test_prune_skips_symlinked_candidate_to_preserve_deletion_boundary(tmp_path: Path):
    paths = StatePaths.for_home(tmp_path / "home")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    runs_root = paths.data_root / "runs"
    runs_root.mkdir(parents=True)
    (runs_root / "evil-link").symlink_to(outside, target_is_directory=True)

    removed = prune_retained(state_paths=paths, now=fixed_now(), docker_client=FakeDocker())

    assert removed == 0
    assert (outside / "keep.txt").exists()
    assert (runs_root / "evil-link").is_symlink()
