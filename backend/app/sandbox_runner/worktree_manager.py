from __future__ import annotations

import re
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
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError("Invalid sandbox run identifier.")

    root = settings.sandbox_worktree_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    wt_dir = (root / run_id).resolve()
    try:
        wt_dir.relative_to(root)
    except ValueError as exc:
        raise ValueError("Worktree path escapes the sandbox worktree root.") from exc
    if wt_dir == root:
        raise ValueError("Worktree path must be a child of the sandbox worktree root.")
    if wt_dir.exists():
        raise FileExistsError("A worktree with this run identifier already exists.")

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
        for path in repo_workspace.rglob("*"):
            if path.is_symlink():
                raise ValueError("Repository contains a symlink; refusing unsafe fallback copy.")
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
