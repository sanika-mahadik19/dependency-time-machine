from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import get_settings


@contextmanager
def temporary_worktree(
    repo_workspace: Path,
    run_id: str,
    commit_sha: str | None = None,
) -> Iterator[Path]:
    """Create an isolated working directory or Git worktree and clean it up unconditionally."""
    settings = get_settings()
    settings.sandbox_worktree_root.mkdir(parents=True, exist_ok=True)
    wt_dir = (settings.sandbox_worktree_root / run_id).resolve()

    if wt_dir.exists():
        shutil.rmtree(wt_dir, ignore_errors=True)

    used_git_worktree = False
    if (repo_workspace / ".git").exists():
        ref = commit_sha or "HEAD"
        proc = subprocess.run(
            ["git", "-C", str(repo_workspace), "worktree", "add", "--detach", str(wt_dir), ref],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            used_git_worktree = True

    if not used_git_worktree:
        shutil.copytree(
            repo_workspace,
            wt_dir,
            ignore=shutil.ignore_patterns(".venv", "venv", "__pycache__", ".pytest_cache"),
        )

    try:
        yield wt_dir
    finally:
        if used_git_worktree:
            subprocess.run(
                ["git", "-C", str(repo_workspace), "worktree", "remove", "--force", str(wt_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
        shutil.rmtree(wt_dir, ignore_errors=True)
