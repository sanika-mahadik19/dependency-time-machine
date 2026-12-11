from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.config import get_settings
from app.sandbox_runner.junit_parser import ParsedJUnitResult, parse_junit_xml


@dataclass
class SandboxExecutionResult:
    """Captured result of one sandboxed baseline or upgraded run."""

    container_image: str
    command: str
    install_exit_code: int
    test_exit_code: int
    duration_ms: int
    junit: ParsedJUnitResult
    collected_nodeids: list[str] = field(default_factory=list)
    coverage_summary: dict = field(default_factory=dict)
    pip_freeze: list[str] = field(default_factory=list)
    logs_excerpt: str = ""
    error_reason: str | None = None


def _build_target_requirements(
    worktree_dir: Path,
    target_packages: dict[str, str] | None,
) -> str:
    """Build target requirements text without modifying original repo files."""
    base_lines: list[str] = []
    req_file = worktree_dir / "requirements.txt"
    if req_file.is_file():
        base_lines = [
            line.strip()
            for line in req_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

    if not target_packages:
        return "\n".join(base_lines) + ("\n" if base_lines else "")

    updated: list[str] = []
    seen: set[str] = set()
    norm_targets = {k.lower().replace("_", "-"): v for k, v in target_packages.items()}

    for line in base_lines:
        pkg_key = line.split("==")[0].split(">=")[0].split("<=")[0].split("<")[0].split(">")[0].split("[")[0].strip().lower().replace("_", "-")
        if pkg_key in norm_targets:
            spec = norm_targets[pkg_key]
            updated.append(f"{pkg_key}{spec}")
            seen.add(pkg_key)
        else:
            updated.append(line)

    for pkg_key, spec in norm_targets.items():
        if pkg_key not in seen:
            updated.append(f"{pkg_key}{spec}")

    return "\n".join(updated) + "\n"


def _ensure_docker_available() -> bool:
    return shutil.which("docker") is not None


def run_in_hardened_sandbox(
    worktree_dir: Path,
    run_id: str,
    *,
    target_packages: dict[str, str] | None = None,
    test_command: str = "pytest",
    selected_nodeids: list[str] | None = None,
) -> SandboxExecutionResult:
    """Execute install (egress allowlist) + test (--network=none) inside hardened Docker containers."""
    settings = get_settings()
    out_dir = (worktree_dir.parent / f"{run_id}-out").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    req_text = _build_target_requirements(worktree_dir, target_packages)
    if req_text.strip():
        (out_dir / "target-requirements.txt").write_text(req_text, encoding="utf-8")

    safe_cmd_parts = shlex.split(test_command) or ["pytest"]
    if selected_nodeids:
        safe_cmd_parts.extend(selected_nodeids)
    cmd_str = " ".join(safe_cmd_parts)

    if not _ensure_docker_available():
        return SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=cmd_str,
            install_exit_code=127,
            test_exit_code=127,
            duration_ms=0,
            junit=ParsedJUnitResult(),
            logs_excerpt="Docker CLI is unavailable in this environment; sandbox execution requires Docker.",
            error_reason="docker_unavailable",
        )

    venv_vol = f"dtm-venv-{run_id}"
    start = time.monotonic()
    try:
        subprocess.run(["docker", "volume", "create", venv_vol], capture_output=True, check=True)

        install_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            f"dtm-install-{run_id}",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m",
            "--mount",
            f"type=volume,source={venv_vol},target=/opt/target-venv",
            "--mount",
            f"type=bind,source={worktree_dir},target=/workspace,readonly",
            "--mount",
            f"type=bind,source={out_dir},target=/out",
            "--network",
            "dtm_egress_internal",
            "-e",
            f"HTTP_PROXY={settings.sandbox_egress_proxy_url}",
            "-e",
            f"HTTPS_PROXY={settings.sandbox_egress_proxy_url}",
            "-e",
            "PIP_NO_CACHE_DIR=1",
            "--cpus",
            str(settings.sandbox_cpu_limit),
            "--memory",
            settings.sandbox_memory_limit,
            "--memory-swap",
            settings.sandbox_memory_limit,
            "--pids-limit",
            str(settings.sandbox_pids_limit),
            settings.sandbox_image,
            "install",
        ]
        inst_proc = subprocess.run(
            install_cmd,
            capture_output=True,
            text=True,
            timeout=settings.sandbox_timeout_seconds,
            check=False,
        )

        if inst_proc.returncode != 0:
            elapsed = int((time.monotonic() - start) * 1000)
            err_log = _read_bounded_logs(out_dir, inst_proc.stderr)
            return SandboxExecutionResult(
                container_image=settings.sandbox_image,
                command=cmd_str,
                install_exit_code=inst_proc.returncode,
                test_exit_code=inst_proc.returncode,
                duration_ms=elapsed,
                junit=ParsedJUnitResult(),
                logs_excerpt=err_log,
                error_reason="install_failed",
            )

        test_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            f"dtm-test-{run_id}",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=256m",
            "--mount",
            f"type=volume,source={venv_vol},target=/opt/target-venv,readonly",
            "--mount",
            f"type=bind,source={worktree_dir},target=/workspace,readonly",
            "--mount",
            f"type=bind,source={out_dir},target=/out",
            "--network",
            "none",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-e",
            "HOME=/tmp",
            "--cpus",
            str(settings.sandbox_cpu_limit),
            "--memory",
            settings.sandbox_memory_limit,
            "--memory-swap",
            settings.sandbox_memory_limit,
            "--pids-limit",
            str(settings.sandbox_pids_limit),
            settings.sandbox_image,
            "test",
            *safe_cmd_parts[1:],
        ]
        test_proc = subprocess.run(
            test_cmd,
            capture_output=True,
            text=True,
            timeout=settings.sandbox_timeout_seconds,
            check=False,
        )
        elapsed = int((time.monotonic() - start) * 1000)

        junit = parse_junit_xml(out_dir / "junit.xml")
        collected = []
        if (out_dir / "collected.txt").is_file():
            collected = [
                line.strip()
                for line in (out_dir / "collected.txt").read_text(encoding="utf-8", errors="replace").splitlines()
                if "::" in line
            ]
        freeze = []
        if (out_dir / "pip-freeze.txt").is_file():
            freeze = (out_dir / "pip-freeze.txt").read_text(encoding="utf-8", errors="replace").splitlines()

        cov_summary = {}
        if (out_dir / "coverage.json").is_file():
            try:
                cov_data = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                cov_summary = cov_data.get("totals", {})
            except Exception:
                pass

        return SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=cmd_str,
            install_exit_code=0,
            test_exit_code=test_proc.returncode,
            duration_ms=elapsed,
            junit=junit,
            collected_nodeids=collected,
            coverage_summary=cov_summary,
            pip_freeze=freeze,
            logs_excerpt=_read_bounded_logs(out_dir, test_proc.stderr),
        )
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", venv_vol], capture_output=True, check=False)
        shutil.rmtree(out_dir, ignore_errors=True)


def _read_bounded_logs(out_dir: Path, fallback: str) -> str:
    parts: list[str] = []
    for fname in ("install.stderr.log", "stdout.log", "stderr.log"):
        p = out_dir / fname
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace")
            if txt.strip():
                parts.append(f"=== {fname} ===\n{txt[-3000:]}")
    if not parts and fallback:
        parts.append(fallback[-3000:])
    return "\n".join(parts)[:8000]
