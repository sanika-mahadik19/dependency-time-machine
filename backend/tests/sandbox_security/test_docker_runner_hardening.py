from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from app.sandbox_runner import docker_runner
from app.sandbox_runner.worktree_manager import temporary_worktree


def test_invalid_run_id_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("pytest\n")
    result = docker_runner.run_in_hardened_sandbox(
        tmp_path,
        "../escape",
    )
    assert result.error_reason == "invalid_run_id"
    assert result.test_exit_code == 64


@pytest.mark.parametrize(
    "command",
    ["bash -c 'pytest' ", "python app.py", "pytest; rm -rf /"],
)
def test_supported_test_commands_reject_shell_and_other_executables(
    command: str,
) -> None:
    if command == "pytest; rm -rf /":
        with pytest.raises(ValueError):
            docker_runner._validate_test_command(command)
    else:
        with pytest.raises(ValueError):
            docker_runner._validate_test_command(command)


def test_supported_test_command_forms() -> None:
    assert docker_runner._validate_test_command("pytest -q") == ["-q"]
    assert docker_runner._validate_test_command("python -m pytest -q") == ["-q"]
    assert docker_runner._validate_test_command("python3 -m pytest tests/test_a.py") == [
        "tests/test_a.py"
    ]


def test_docker_cli_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(docker_runner, "_ensure_docker_available", lambda: False)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    result = docker_runner.run_in_hardened_sandbox(
        worktree,
        "valid-run",
        test_command="pytest",
    )
    assert result.error_reason == "docker_unavailable"
    assert result.run_id == "valid-run"
    assert len(list(tmp_path.glob("valid-run-*-out"))) == 1


def test_same_run_id_gets_distinct_execution_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(docker_runner, "_ensure_docker_available", lambda: False)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    result1 = docker_runner.run_in_hardened_sandbox(worktree, "repeat-run")
    result2 = docker_runner.run_in_hardened_sandbox(worktree, "repeat-run")

    output_dirs = list(tmp_path.glob("repeat-run-*-out"))
    assert len(output_dirs) == 2
    assert output_dirs[0] != output_dirs[1]
    assert result1.run_id == result2.run_id == "repeat-run"


def test_target_requirements_keep_extras_specifiers_and_markers(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text(
        "--index-url https://pypi.org/simple\n"
        "Foo_Bar[base]>=1.0; python_version < '3.13'\n"
        "untouched_pkg~=2.0; sys_platform == 'linux'\n",
        encoding="utf-8",
    )

    generated = docker_runner._build_target_requirements(
        tmp_path,
        {
            "foo-bar[feature]": ">=2.0,<3.0; python_version >= '3.10'",
            "new_pkg[extra]": "==4.5",
        },
    )
    requirements = [
        Requirement(line)
        for line in generated.splitlines()
        if line and not line.startswith("--")
    ]

    updated = next(req for req in requirements if req.name.lower() == "foo_bar")
    assert updated.extras == {"base", "feature"}
    assert str(updated.specifier) == "<3.0,>=2.0"
    assert updated.marker is not None
    assert updated.marker.evaluate({"python_version": "3.12"})
    assert not updated.marker.evaluate({"python_version": "3.9"})
    assert not updated.marker.evaluate({"python_version": "3.13"})
    assert any(req.name == "untouched_pkg" for req in requirements)
    added = next(req for req in requirements if req.name == "new_pkg")
    assert added.extras == {"extra"}
    assert str(added.specifier) == "==4.5"
    assert "--index-url https://pypi.org/simple" in generated


def test_target_requirements_reject_invalid_specifier(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid target requirement"):
        docker_runner._build_target_requirements(tmp_path, {"requests": ">>=1.0"})


def test_target_requirements_expands_includes_and_normalizes_bare_versions(tmp_path: Path) -> None:
    (tmp_path / "base.txt").write_text("requests==2.31.0\nrequests==2.31.0\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("-r base.txt\n", encoding="utf-8")

    generated = docker_runner._build_target_requirements(tmp_path, {"requests": "2.32.3"})
    lines = [line for line in generated.splitlines() if line]
    assert lines == ["requests==2.32.3"]


def test_output_copy_uses_fallback_and_surfaces_all_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []
    responses = [
        subprocess.CompletedProcess(["docker"], 1, "", "container not available"),
        subprocess.CompletedProcess(["docker"], 0, "", ""),
    ]

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
        calls.append(args)
        return responses.pop(0)

    monkeypatch.setattr(docker_runner.subprocess, "run", fake_run)
    docker_runner._copy_sandbox_output(("test-container", "copy-container"), tmp_path)
    assert [call[2] for call in calls] == [
        "test-container:/out/.",
        "copy-container:/out/.",
    ]

    monkeypatch.setattr(
        docker_runner.subprocess,
        "run",
        lambda args, **_kwargs: subprocess.CompletedProcess(
            args, 1, "", "docker cp denied"
        ),
    )
    with pytest.raises(RuntimeError, match="test-container.*copy-container"):
        docker_runner._copy_sandbox_output(("test-container", "copy-container"), tmp_path)


def test_cleanup_failures_are_reported_and_saved_outside_volumes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        docker_runner.subprocess,
        "run",
        lambda args, **_kwargs: subprocess.CompletedProcess(
            args, 1, "", "resource is still in use"
        ),
    )
    failures = docker_runner._cleanup_sandbox_resources(
        ["sandbox-container"], ["sandbox-volume"]
    )
    output_dir = tmp_path / "host-output"
    output_dir.mkdir()
    persistence_errors = docker_runner._persist_cleanup_failures(output_dir, failures)

    assert not persistence_errors
    cleanup_log = (output_dir / "cleanup.log").read_text(encoding="utf-8")
    assert "container sandbox-container" in cleanup_log
    assert "volume sandbox-volume" in cleanup_log


def test_docker_daemon_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(docker_runner, "_ensure_docker_available", lambda: True)
    monkeypatch.setattr(
        docker_runner.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", "daemon unavailable"),
    )
    result = docker_runner.run_in_hardened_sandbox(
        tmp_path,
        "valid-run",
        test_command="pytest",
    )
    assert result.error_reason == "docker_daemon_unavailable"


def test_worktree_rejects_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "sandbox_worktree_root", tmp_path / "worktrees")
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(ValueError):
        with temporary_worktree(repo, "../escape"):
            pass
