"""Tests for updater file-integrity, locking and publication-boundary fixes.

Audit findings benchmarks#5 (shared temporary filename, no update lock) and
benchmarks#6 (unattended updater pushes the whole branch).
"""

import subprocess
from pathlib import Path

import pytest

from benchmark_dashboard import update
from benchmark_dashboard.update import (
    UpdateLockedError,
    atomic_write_text,
    commit_and_push,
    update_lock,
)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], text=True, capture_output=True, check=True
    )


def _git_init(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.email", "tests@example.com")
    _git(repo, "config", "user.name", "Tests")


def _repo_with_upstream(tmp_path: Path) -> tuple[Path, Path]:
    """Return (work clone, bare origin) where main tracks origin/main."""
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(origin)],
        check=True,
        capture_output=True,
        text=True,
    )
    work = tmp_path / "work"
    subprocess.run(
        ["git", "clone", str(origin), str(work)], check=True, capture_output=True, text=True
    )
    _git(work, "config", "user.email", "tests@example.com")
    _git(work, "config", "user.name", "Tests")
    (work / "data.txt").write_text("first\n", encoding="utf-8")
    _git(work, "add", "data.txt")
    _git(work, "commit", "-m", "initial")
    _git(work, "push", "-u", "origin", "main")
    return work, origin


# ── benchmarks#5: atomic writes and the update lock ──────────────────────────


def test_atomic_write_text_leaves_no_temp_file_behind(tmp_path):
    target = tmp_path / "data.json"
    atomic_write_text(target, "ours")
    assert target.read_text(encoding="utf-8") == "ours"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_text_does_not_touch_another_writers_temp_file(tmp_path):
    """A concurrent updater's in-progress temp file must never be reused or renamed away."""
    target = tmp_path / "data.json"
    other_writer_tmp = tmp_path / "data.json.tmp"
    other_writer_tmp.write_text("other-process-partial", encoding="utf-8")

    atomic_write_text(target, "ours")

    assert target.read_text(encoding="utf-8") == "ours"
    assert other_writer_tmp.read_text(encoding="utf-8") == "other-process-partial"


def test_update_lock_is_exclusive_and_reusable(tmp_path):
    lock_path = tmp_path / "update.lock"
    with update_lock(lock_path):
        with pytest.raises(UpdateLockedError):
            with update_lock(lock_path):
                pass
    # Released on exit: a later run can take the lock again.
    with update_lock(lock_path):
        pass


def test_update_files_refuses_to_run_while_another_update_holds_the_lock(tmp_path, monkeypatch):
    lock_path = tmp_path / "update.lock"
    called = {"build": False}

    def fake_build():
        called["build"] = True
        raise AssertionError("build_dashboard must not run while the lock is held")

    monkeypatch.setattr(update, "build_dashboard", fake_build)
    with update_lock(lock_path):
        with pytest.raises(UpdateLockedError):
            update.update_files(commit=False, lock_path=lock_path)
    assert called["build"] is False


def test_update_files_takes_the_lock_itself(tmp_path, monkeypatch):
    lock_path = tmp_path / "update.lock"
    data_path = tmp_path / "data" / "benchmarks.json"
    html_path = tmp_path / "public" / "index.html"
    monkeypatch.setattr(update, "DATA_PATH", data_path)
    monkeypatch.setattr(update, "PUBLIC_PATH", html_path)

    def fake_build():
        # While the updater runs, the lock is held: a second updater must refuse.
        with pytest.raises(UpdateLockedError):
            with update_lock(lock_path):
                pass
        return update.DashboardData(generated_at="2026-11-28T00:00:00Z", benchmarks=[], notes=[])

    monkeypatch.setattr(update, "build_dashboard", fake_build)
    monkeypatch.setattr(update, "is_usable_snapshot", lambda data, minimum_ok=3: True)
    update.update_files(commit=False, lock_path=lock_path)
    assert data_path.exists()


# ── benchmarks#6: publication boundary ──────────────────────────────────────


def test_commit_and_push_refuses_when_local_commits_are_ahead_of_upstream(tmp_path):
    work, origin = _repo_with_upstream(tmp_path)
    # An unrelated local commit that must never be published by the unattended updater.
    (work / "unrelated.txt").write_text("private work in progress\n", encoding="utf-8")
    _git(work, "add", "unrelated.txt")
    _git(work, "commit", "-m", "wip: unrelated")
    origin_head_before = _git(origin, "rev-parse", "main").stdout.strip()

    data = work / "data.txt"
    data.write_text("snapshot\n", encoding="utf-8")

    with pytest.raises(update.PushRefusedError):
        commit_and_push(work, [data], "chore: snapshot")

    assert _git(origin, "rev-parse", "main").stdout.strip() == origin_head_before
    assert _git(work, "log", "-1", "--format=%s").stdout.strip() == "wip: unrelated"


def test_commit_and_push_refuses_when_branch_has_no_upstream(tmp_path):
    repo = tmp_path / "solo"
    _git_init(repo)
    (repo / "data.txt").write_text("first\n", encoding="utf-8")
    _git(repo, "add", "data.txt")
    _git(repo, "commit", "-m", "initial")
    (repo / "data.txt").write_text("snapshot\n", encoding="utf-8")

    with pytest.raises(update.PushRefusedError):
        commit_and_push(repo, [repo / "data.txt"], "chore: snapshot")


def test_commit_and_push_pushes_head_to_the_upstream_branch_only(tmp_path, monkeypatch):
    work, origin = _repo_with_upstream(tmp_path)
    data = work / "data.txt"
    data.write_text("snapshot\n", encoding="utf-8")

    real_run_git = update.run_git
    calls: list[list[str]] = []

    def recording_run_git(repo: Path, args: list[str], check: bool = True):
        calls.append(list(args))
        return real_run_git(repo, args, check=check)

    monkeypatch.setattr(update, "run_git", recording_run_git)
    assert commit_and_push(work, [data], "chore: snapshot") is True

    pushes = [c for c in calls if c and c[0] == "push"]
    assert len(pushes) == 1
    assert pushes[0][0:3] == ["push", "origin", "HEAD:refs/heads/main"]
    assert _git(origin, "rev-parse", "main").stdout.strip() == _git(work, "rev-parse", "HEAD").stdout.strip()


def test_commit_and_push_needs_no_push_when_snapshot_is_identical(tmp_path):
    work, origin = _repo_with_upstream(tmp_path)
    data = work / "data.txt"
    assert commit_and_push(work, [data], "chore: snapshot") is False
    assert _git(origin, "rev-parse", "main").stdout.strip() == _git(work, "rev-parse", "HEAD").stdout.strip()
