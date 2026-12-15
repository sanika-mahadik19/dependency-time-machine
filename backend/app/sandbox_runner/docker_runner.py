from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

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
    run_id: str | None = None


def _normalize_target_specifier(package: str, specifier: str) -> str:
    raw = specifier.strip()
    if not raw:
        return ""
    if raw[0].isdigit():
        return f"=={raw}"
    return raw


def _expand_requirements_lines(
    req_file: Path,
    worktree_dir: Path,
    visited: set[Path] | None = None,
) -> list[str]:
    """Read requirements.txt lines, joining continuations and safely expanding local -r includes."""
    visited = visited if visited is not None else set()
    resolved = req_file.resolve()
    root_resolved = worktree_dir.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError:
        return []
    if resolved in visited or not resolved.is_file():
        return []
    visited.add(resolved)

    raw_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    joined: list[str] = []
    buf = ""
    for line in raw_lines:
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            joined.append((buf + stripped).strip())
            buf = ""
    if buf:
        joined.append(buf.strip())

    expanded: list[str] = []
    for line in joined:
        if not line or line.startswith("#"):
            continue
        inc = re.match(r"^(?:-r|--requirement)\s+(.+)$", line)
        if inc:
            target_file = (resolved.parent / inc.group(1).strip()).resolve()
            expanded.extend(_expand_requirements_lines(target_file, root_resolved, visited))
            continue
        expanded.append(line)
    return expanded


def _build_target_requirements(
    worktree_dir: Path,
    target_packages: dict[str, str] | None,
) -> str:
    """Build target requirements text without modifying original repo files."""
    base_lines: list[str] = []
    req_file = worktree_dir / "requirements.txt"
    if req_file.is_file():
        base_lines = _expand_requirements_lines(req_file, worktree_dir)

    updated: list[str] = []
    targets: dict[str, Requirement] = {}
    for package, specifier in (target_packages or {}).items():
        norm_spec = _normalize_target_specifier(package, specifier)
        try:
            target = Requirement(f"{package}{norm_spec}")
        except InvalidRequirement as exc:
            raise ValueError(
                f"Invalid target requirement for {package!r}: {specifier!r}"
            ) from exc
        normalized_name = canonicalize_name(target.name)
        if normalized_name in targets:
            raise ValueError(
                f"Multiple target requirements use the package name {target.name!r}."
            )
        targets[normalized_name] = target

    seen: set[str] = set()

    for line in base_lines:
        requirement_text = line.partition(" #")[0].strip()
        try:
            requirement = Requirement(requirement_text)
        except InvalidRequirement:
            updated.append(line)
            continue

        normalized_name = canonicalize_name(requirement.name)
        target = targets.get(normalized_name)
        if target is None:
            updated.append(line)
            continue

        if normalized_name in seen and not requirement.marker:
            continue
        seen.add(normalized_name)
        extras = sorted(set(requirement.extras) | set(target.extras))
        marker = target.marker
        if requirement.marker and marker:
            marker = Marker(f"({requirement.marker}) and ({marker})")
        elif requirement.marker:
            marker = requirement.marker
        target_text = f"{requirement.name}"
        if extras:
            target_text += f"[{','.join(extras)}]"
        if target.url:
            target_text += f" @ {target.url}"
        else:
            target_text += str(target.specifier)
        if marker:
            target_text += f"; {marker}"
        updated.append(str(Requirement(target_text)))

    for normalized_name, target in targets.items():
        if normalized_name not in seen:
            updated.append(str(target))

    return "\n".join(updated) + "\n"


def _ensure_docker_available() -> bool:
    return shutil.which("docker") is not None


def _validate_run_id(run_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError(
            "Invalid sandbox run_id; use 1-64 ASCII letters, digits, '.', '_' or '-' "
            "and begin with a letter or digit."
        )


def _copy_sandbox_output(
    container_names: tuple[str, ...],
    out_dir: Path,
) -> None:
    """Copy the shared output volume to the host, trying each available container."""
    failures: list[str] = []
    for container in container_names:
        try:
            copied = subprocess.run(
                ["docker", "cp", f"{container}:/out/.", str(out_dir)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"{container}: {exc}")
            continue
        if copied.returncode == 0:
            return
        detail = copied.stderr or copied.stdout or "docker cp failed without details"
        failures.append(f"{container}: {detail[-500:]}")
    raise RuntimeError(
        "Sandbox output retrieval failed for every container: " + "; ".join(failures)
    )


def _cleanup_sandbox_resources(
    containers: list[str],
    volumes: list[str],
) -> list[str]:
    """Remove sandbox resources and return every cleanup failure."""
    failures: list[str] = []
    for container in reversed(containers):
        try:
            cleanup = subprocess.run(
                ["docker", "rm", "-f", container],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"container {container}: {exc}")
            continue
        if cleanup.returncode != 0:
            detail = cleanup.stderr or cleanup.stdout or "docker rm failed without details"
            failures.append(f"container {container}: {detail[-300:]}")

    for volume in reversed(volumes):
        try:
            cleanup = subprocess.run(
                ["docker", "volume", "rm", "-f", volume],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"volume {volume}: {exc}")
            continue
        if cleanup.returncode != 0:
            detail = cleanup.stderr or cleanup.stdout or "docker volume rm failed without details"
            failures.append(f"volume {volume}: {detail[-300:]}")
    return failures


def _persist_cleanup_failures(out_dir: Path, failures: list[str]) -> list[str]:
    """Persist cleanup diagnostics in the host output directory, not a Docker volume."""
    try:
        (out_dir / "cleanup.log").write_text("\n".join(failures) + "\n", encoding="utf-8")
    except OSError as exc:
        return [f"Could not persist cleanup.log outside Docker volumes: {exc}"]
    return []


def _new_execution_id() -> str:
    return uuid.uuid4().hex


def _validate_test_command(test_command: str) -> list[str]:
    try:
        parts = shlex.split(test_command)
    except ValueError as exc:
        raise ValueError("Test command is invalid and cannot be parsed.") from exc
    if not parts:
        raise ValueError("Test command must not be empty.")
    if parts[:3] in (["python", "-m", "pytest"], ["python3", "-m", "pytest"]):
        args = parts[3:]
    elif parts[0] == "pytest":
        args = parts[1:]
    else:
        raise ValueError(
            "Unsupported test command. Use 'pytest ...', 'python -m pytest ...', "
            "or 'python3 -m pytest ...'."
        )
    return args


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
    try:
        _validate_run_id(run_id)
        test_args = _validate_test_command(test_command)
        req_text = _build_target_requirements(worktree_dir, target_packages)
    except ValueError as exc:
        return SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=test_command,
            install_exit_code=64,
            test_exit_code=64,
            duration_ms=0,
            junit=ParsedJUnitResult(),
            logs_excerpt=str(exc),
            error_reason=(
                "invalid_test_command"
                if "Test command" in str(exc) or "Unsupported" in str(exc)
                else "invalid_run_id"
                if "run_id" in str(exc)
                else "invalid_target_requirements"
            ),
            run_id=run_id,
        )

    worktree_dir = worktree_dir.resolve()
    execution_id = _new_execution_id()
    out_dir = (worktree_dir.parent / f"{run_id}-{execution_id}-out").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if req_text.strip():
        (out_dir / "target-requirements.txt").write_text(req_text, encoding="utf-8")

    if selected_nodeids:
        test_args.extend(selected_nodeids)
    cmd_str = " ".join(["python", "-m", "pytest", *test_args])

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
            run_id=run_id,
        )

    try:
        daemon = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=cmd_str,
            install_exit_code=127,
            test_exit_code=127,
            duration_ms=0,
            junit=ParsedJUnitResult(),
            logs_excerpt="Docker daemon could not be reached.",
            error_reason="docker_daemon_unavailable",
            run_id=run_id,
        )
    if daemon.returncode != 0:
        detail = daemon.stderr[-1000:] if daemon.stderr else "docker info failed"
        return SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=cmd_str,
            install_exit_code=127,
            test_exit_code=127,
            duration_ms=0,
            junit=ParsedJUnitResult(),
            logs_excerpt=f"Docker daemon unavailable: {detail}",
            error_reason="docker_daemon_unavailable",
            run_id=run_id,
        )

    resource_id = f"{run_id}-{execution_id}"
    venv_vol = f"dtm-venv-{resource_id}"
    work_vol = f"dtm-work-{resource_id}"
    out_vol = f"dtm-out-{resource_id}"
    install_container = f"dtm-install-{resource_id}"
    test_container = f"dtm-test-{resource_id}"
    copy_container = f"dtm-copy-{resource_id}"
    volumes_created: list[str] = []
    containers_started: list[str] = []
    start = time.monotonic()
    result: SandboxExecutionResult
    try:
        for volume in (venv_vol, work_vol, out_vol):
            created = subprocess.run(
                ["docker", "volume", "create", volume],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if created.returncode != 0:
                raise RuntimeError(
                    f"Docker volume creation failed for {volume}: "
                    f"{created.stderr[-500:]}"
                )
            volumes_created.append(volume)

        for volume in (venv_vol, out_vol):
            chown = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--entrypoint",
                    "sh",
                    "--mount",
                    f"type=volume,source={volume},target={'/opt/target-venv' if volume == venv_vol else '/out'}",
                    "alpine:3.20",
                    "-c",
                    f"mkdir -p {'/opt/target-venv' if volume == venv_vol else '/out'} && chown -R 10001:10001 {'/opt/target-venv' if volume == venv_vol else '/out'}",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if chown.returncode != 0:
                raise RuntimeError(
                    f"Docker output/venv initialization failed: {chown.stderr[-500:]}"
                )

        copy_ttl = str(max(600, settings.sandbox_timeout_seconds * 2 + 120))
        copy_container_proc = subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                copy_container,
                "--network",
                "none",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "--mount",
                f"type=volume,source={work_vol},target=/workspace",
                "--mount",
                f"type=volume,source={out_vol},target=/out",
                "alpine:3.20",
                "sleep",
                copy_ttl,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if copy_container_proc.returncode != 0:
            raise RuntimeError(
                f"Docker workspace copy container failed: "
                f"{copy_container_proc.stderr[-500:]}"
            )
        containers_started.append(copy_container)
        copied = subprocess.run(
            ["docker", "cp", f"{worktree_dir}/.", f"{copy_container}:/workspace/"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if copied.returncode != 0:
            raise RuntimeError(
                f"Docker workspace copy failed: {copied.stderr[-500:]}"
            )
        copied_out = subprocess.run(
            ["docker", "cp", f"{out_dir}/.", f"{copy_container}:/out/"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if copied_out.returncode != 0:
            raise RuntimeError(
                f"Docker output copy failed: {copied_out.stderr[-500:]}"
            )

        install_cmd = [
            "docker",
            "run",
            "--name",
            install_container,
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
            f"type=volume,source={work_vol},target=/workspace,readonly",
            "--mount",
            f"type=volume,source={out_vol},target=/out",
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
        containers_started.append(install_container)
        try:
            inst_proc = subprocess.run(
                install_cmd,
                capture_output=True,
                text=True,
                timeout=settings.sandbox_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            inst_proc = None

        if inst_proc is None:
            subprocess.run(["docker", "kill", install_container], capture_output=True, check=False)
            _copy_sandbox_output((copy_container, install_container), out_dir)
        else:
            _copy_sandbox_output((copy_container, install_container), out_dir)

        if inst_proc is not None and inst_proc.returncode != 0:
            elapsed = int((time.monotonic() - start) * 1000)
            err_log = _read_bounded_logs(out_dir, inst_proc.stderr)
            result = SandboxExecutionResult(
                container_image=settings.sandbox_image,
                command=cmd_str,
                install_exit_code=inst_proc.returncode,
                test_exit_code=inst_proc.returncode,
                duration_ms=elapsed,
                junit=ParsedJUnitResult(),
                logs_excerpt=err_log,
                error_reason="install_failed",
                run_id=run_id,
            )

        elif inst_proc is not None:
            test_cmd = [
                "docker",
                "run",
                "--name",
                test_container,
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
                f"type=volume,source={work_vol},target=/workspace,readonly",
                "--mount",
                f"type=volume,source={out_vol},target=/out",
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
                *test_args,
            ]
            containers_started.append(test_container)
            try:
                test_proc = subprocess.run(
                    test_cmd,
                    capture_output=True,
                    text=True,
                    timeout=settings.sandbox_timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                elapsed = int((time.monotonic() - start) * 1000)
                subprocess.run(["docker", "kill", test_container], capture_output=True, check=False)
                _copy_sandbox_output((copy_container, test_container), out_dir)
                result = SandboxExecutionResult(
                    container_image=settings.sandbox_image,
                    command=cmd_str,
                    install_exit_code=0,
                    test_exit_code=124,
                    duration_ms=elapsed,
                    junit=ParsedJUnitResult(),
                    logs_excerpt=_read_bounded_logs(out_dir, "Sandbox test execution timed out."),
                    error_reason="sandbox_timeout",
                    run_id=run_id,
                )
            else:
                elapsed = int((time.monotonic() - start) * 1000)
                _copy_sandbox_output((copy_container, test_container), out_dir)

                junit = parse_junit_xml(out_dir / "junit.xml")
                collected = []
                if (out_dir / "collected.txt").is_file():
                    collected = [
                        line.strip()
                        for line in (out_dir / "collected.txt")
                        .read_text(encoding="utf-8", errors="replace")
                        .splitlines()
                        if "::" in line
                    ]
                freeze = []
                if (out_dir / "pip-freeze.txt").is_file():
                    freeze = (out_dir / "pip-freeze.txt").read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines()

                cov_summary = {}
                if (out_dir / "coverage.json").is_file():
                    try:
                        cov_data = json.loads(
                            (out_dir / "coverage.json").read_text(encoding="utf-8")
                        )
                        cov_summary = cov_data.get("totals", {})
                    except (OSError, json.JSONDecodeError):
                        pass

                result = SandboxExecutionResult(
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
                    run_id=run_id,
                )

        else:
            elapsed = int((time.monotonic() - start) * 1000)
            result = SandboxExecutionResult(
                container_image=settings.sandbox_image,
                command=cmd_str,
                install_exit_code=124,
                test_exit_code=124,
                duration_ms=elapsed,
                junit=ParsedJUnitResult(),
                logs_excerpt=_read_bounded_logs(out_dir, "Sandbox installation timed out."),
                error_reason="sandbox_timeout",
                run_id=run_id,
            )
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        elapsed = int((time.monotonic() - start) * 1000)
        result = SandboxExecutionResult(
            container_image=settings.sandbox_image,
            command=cmd_str,
            install_exit_code=127,
            test_exit_code=127,
            duration_ms=elapsed,
            junit=ParsedJUnitResult(),
            logs_excerpt=str(exc)[:8000],
            error_reason="docker_execution_failed",
            run_id=run_id,
        )
    finally:
        cleanup_failures = _cleanup_sandbox_resources(containers_started, volumes_created)
        if cleanup_failures:
            cleanup_failures.extend(_persist_cleanup_failures(out_dir, cleanup_failures))
            cleanup_summary = "=== cleanup failures ===\n" + "\n".join(cleanup_failures)
            result.logs_excerpt = f"{result.logs_excerpt}\n{cleanup_summary}".strip()[-8000:]
            if result.error_reason is None:
                result.error_reason = "cleanup_failed"

    return result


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
