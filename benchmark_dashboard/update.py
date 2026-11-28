from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, TextIO

from .models import DashboardData
from .render import render_dashboard
from .sources import collect_all, now_iso

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "benchmarks.json"
PUBLIC_PATH = ROOT / "public" / "index.html"
LOCK_PATH = ROOT / ".update.lock"


class UpdateLockedError(RuntimeError):
    """Another updater process already holds the exclusive update lock."""


class PushRefusedError(RuntimeError):
    """The unattended updater must not publish the current branch state."""

DEFAULT_NOTES = [
    "If a source parser fails, the dashboard marks that benchmark as failed rather than silently fabricating data.",
    "Public benchmark rows often combine model + scaffold + settings. Treat them as model-selection signals, not absolute truth.",
    "DeepSWE, GDPval-AA, the Artificial Analysis Agentic Index, Terminal-Bench, BrowseComp and OSWorld are the strongest fits for day-to-day agent/tool-use choices; LongBench v2 and LMArena are supporting signals for long-context and writing tasks.",
]


@contextmanager
def update_lock(lock_path: Path = LOCK_PATH) -> Iterator[TextIO]:
    """Hold an exclusive, non-blocking advisory lock for the whole update run.

    A manual run and the systemd timer run must never interleave. The lock is
    released when the handle is closed (including on any exception).
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "w", encoding="utf-8")
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise UpdateLockedError(
                f"Another benchmark update is already running (lock file: {lock_path})"
            ) from exc
        yield handle
    finally:
        handle.close()


def atomic_write_text(path: Path, content: str) -> None:
    """Write `content` to `path` atomically via a unique temporary sibling.

    The temporary file name is unique per writer, so two concurrent updaters can
    never write into (or rename away) each other's temporary file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    )
    try:
        with tmp as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp.name, path)
    except BaseException:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, payload: dict) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def run_git(repo: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=check)


def should_commit(repo: Path, paths: list[Path]) -> bool:
    existing = [str(path.relative_to(repo)) for path in paths if path.exists()]
    if not existing:
        return False
    result = run_git(repo, ["status", "--porcelain", "--", *existing], check=False)
    return bool(result.stdout.strip())


def upstream_ref(repo: Path) -> tuple[str, str] | None:
    """Return (remote, branch) for the checked-out branch's upstream, or None."""
    result = run_git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], check=False)
    if result.returncode != 0:
        return None
    ref = result.stdout.strip()
    if "/" not in ref:
        return None
    remote, branch = ref.split("/", 1)
    return remote, branch


def commits_ahead_of_upstream(repo: Path) -> int | None:
    """Count local commits not yet on the upstream branch (None if unknowable)."""
    result = run_git(repo, ["rev-list", "--count", "@{u}..HEAD"], check=False)
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


def ensure_ready_to_publish(repo: Path) -> tuple[str, str]:
    """Refuse to publish when the branch carries commits beyond its upstream.

    The unattended updater may only ever publish the snapshot commit it creates,
    so nothing already committed locally for another purpose can leave the host.
    """
    upstream = upstream_ref(repo)
    if upstream is None:
        raise PushRefusedError(
            f"Refusing to publish: branch in {repo} has no upstream, so the snapshot "
            "commit cannot be pushed to a known remote branch"
        )
    ahead = commits_ahead_of_upstream(repo)
    if ahead is None:
        raise PushRefusedError(
            f"Refusing to publish: cannot count commits ahead of the upstream of {repo}"
        )
    if ahead > 0:
        raise PushRefusedError(
            f"Refusing to publish: {ahead} local commit(s) ahead of {upstream[0]}/{upstream[1]}. "
            "Push or remove them yourself first; the unattended updater only publishes its own snapshot commit"
        )
    return upstream


def commit_and_push(repo: Path, paths: list[Path], message: str) -> bool:
    existing = [str(path.relative_to(repo)) for path in paths if path.exists()]
    if not existing:
        return False
    remote, branch = ensure_ready_to_publish(repo)
    run_git(repo, ["add", *existing])
    if not should_commit(repo, paths):
        return False
    run_git(repo, ["commit", "-m", message])
    run_git(repo, ["push", remote, f"HEAD:refs/heads/{branch}"])
    return True


def build_dashboard() -> DashboardData:
    return DashboardData(generated_at=now_iso(), benchmarks=collect_all(), notes=DEFAULT_NOTES)


def is_usable_snapshot(data: DashboardData, minimum_ok: int = 3) -> bool:
    return sum(1 for benchmark in data.benchmarks if benchmark.status == "ok" and benchmark.rows) >= minimum_ok


def update_files(commit: bool = False, lock_path: Path = LOCK_PATH) -> DashboardData:
    with update_lock(lock_path):
        if commit:
            # Fail before spending a network run if this branch is not clean against its upstream.
            ensure_ready_to_publish(ROOT)
        data = build_dashboard()
        if not is_usable_snapshot(data) and DATA_PATH.exists() and PUBLIC_PATH.exists():
            # Preserve the last good dashboard if a transient network or upstream outage breaks most sources.
            raise RuntimeError("Refusing to overwrite existing dashboard because fewer than 3 benchmark sources succeeded")
        atomic_write_json(DATA_PATH, data.to_dict())
        atomic_write_text(PUBLIC_PATH, render_dashboard(data))
        if commit:
            changed = commit_and_push(ROOT, [DATA_PATH, PUBLIC_PATH], f"chore: update benchmark snapshot {data.generated_at}")
            print(f"git_commit={'yes' if changed else 'no_changes'}")
        return data


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch benchmark data and render the private dashboard.")
    parser.add_argument("--commit", action="store_true", help="Commit and push data/public changes if git is configured.")
    args = parser.parse_args()
    data = update_files(commit=args.commit)
    ok = sum(1 for benchmark in data.benchmarks if benchmark.status == "ok")
    print(f"generated_at={data.generated_at} sources_ok={ok}/{len(data.benchmarks)} data={DATA_PATH} html={PUBLIC_PATH}")


if __name__ == "__main__":
    main()
