from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from packaging.utils import canonicalize_name
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers import osv_client as osv_client_module
from app.analyzers.ast_usage_scanner import scan_repository_usages
from app.analyzers.graph_builder import build_dependency_graph
from app.analyzers.manifest_parser import parse_repository_manifests
from app.analyzers.osv_client import query_osv_batch
from app.analyzers.pypi_client import fetch_pypi_package_info
from app.analyzers.resolver import resolve_dependency_groups, resolve_requirements
from app.config import get_settings
from app.models.analysis import ApiUsage, VulnerabilityRecord
from app.models.governance import Job
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Repository, Snapshot

logger = logging.getLogger(__name__)
_ORIGINAL_FETCH_PYPI_INFO = fetch_pypi_package_info
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_ARCHIVE_ENTRIES = 10_000


@contextmanager
def _git_auth_environment():
    """Provide temporary GitHub authentication without exposing the token in the URL."""
    token = get_settings().github_token.strip()
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"

    if not token:
        yield env
        return

    with tempfile.TemporaryDirectory(prefix="dtm-git-auth-") as temp_dir:
        helper_path = Path(temp_dir) / (
            "git-askpass.cmd" if os.name == "nt" else "git-askpass"
        )

        if os.name == "nt":
            helper_path.write_text(
                "@echo off\r\n"
                'echo %1 | findstr /I "Username" >nul && (echo x-access-token) || (echo %GITHUB_TOKEN%)\r\n',
                encoding="utf-8",
            )
        else:
            helper_path.write_text(
                "#!/bin/sh\n"
                'case "$1" in\n'
                '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
                '  *Password*) printf "%s\\n" "$GITHUB_TOKEN" ;;\n'
                '  *) exit 1 ;;\n'
                "esac\n",
                encoding="utf-8",
            )
            helper_path.chmod(0o700)

        env["GITHUB_TOKEN"] = token
        env["GIT_ASKPASS"] = str(helper_path)

        yield env


def safe_delete_repository_storage(storage_path: str | Path) -> None:
    """Delete a repository directory only when it is canonically inside the configured root."""
    settings = get_settings()
    root = settings.repo_storage_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    candidate = Path(storage_path).resolve(strict=False)
    if candidate == root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Refusing to delete the repository storage root.",
        )
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Repository storage path escapes the configured storage root.",
        ) from exc
    if not candidate.exists():
        return
    if not candidate.is_dir():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Repository storage path is not a directory.",
        )
    try:
        shutil.rmtree(candidate)
    except OSError as exc:
        logger.error("Failed to delete repository storage at %s", candidate)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete repository storage.",
        ) from exc


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "repo"
    return f"{base}-{uuid.uuid4().hex[:6]}"


def validate_repository_source(source_type: str, source_uri: str) -> str:
    """Validate local sources against configured roots and limit Git URLs to GitHub."""
    if source_uri != source_uri.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Repository source must not contain surrounding whitespace.",
        )

    if source_type == "local_path":
        try:
            source_path = Path(source_uri).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Local repository path does not exist or cannot be resolved.",
            ) from exc

        if not source_path.is_dir():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Local repository source must be a directory.",
            )

        allowed_roots = [root.expanduser().resolve() for root in get_settings().local_repository_roots]
        if not any(
            source_path == root or root in source_path.parents
            for root in allowed_roots
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Local repository path is outside the configured allowed roots.",
            )
        return str(source_path)

    if source_type == "git_url":
        try:
            parsed = urlsplit(source_uri)
            port = parsed.port
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Git URL.",
            ) from exc

        path_match = re.fullmatch(r"/([^/]+)/([^/]+?)(?:\.git)?", parsed.path)
        owner, repository = path_match.groups() if path_match else ("", "")
        valid_owner = re.fullmatch(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", owner)
        valid_repository = re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?",
            repository,
        )

        if (
            parsed.scheme != "https"
            or parsed.hostname != "github.com"
            or parsed.username is not None
            or parsed.password is not None
            or port not in (None, 443)
            or parsed.query
            or parsed.fragment
            or not valid_owner
            or len(owner) > 39
            or not valid_repository
            or ".." in repository
            or repository.lower().endswith(".git")
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Git source must be a GitHub HTTPS URL in owner/repository form.",
            )
        return source_uri

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unsupported repository source type.",
    )


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> None:
    """Extract ordinary files and directories without path escapes or special files."""
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        members = zf.infolist()
        if len(members) > MAX_ARCHIVE_ENTRIES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Archive contains too many entries.",
            )
        total_uncompressed = sum(info.file_size for info in members)
        if total_uncompressed > MAX_UPLOAD_BYTES * 4:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Archive uncompressed contents exceed safe limit.",
            )
        seen_targets: set[str] = set()
        reserved_names = {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            "CONIN$",
            "CONOUT$",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
        for member in members:
            name = member.filename
            posix_name = PurePosixPath(name)
            windows_name = PureWindowsPath(name)
            segments = name.rstrip("/").split("/")
            mode = (member.external_attr >> 16) & 0xFFFF
            file_type = stat.S_IFMT(mode)
            if (
                not name
                or "\x00" in name
                or "\\" in name
                or ":" in name
                or posix_name.is_absolute()
                or windows_name.is_absolute()
                or windows_name.drive
                or any(segment in {"", ".", ".."} for segment in segments)
                or any(segment.endswith((" ", ".")) for segment in segments)
                or any(segment.split(".", 1)[0].upper() in reserved_names for segment in segments)
                or file_type not in {0, stat.S_IFREG, stat.S_IFDIR}
                or (member.is_dir() and file_type == stat.S_IFREG)
                or (not member.is_dir() and file_type == stat.S_IFDIR)
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Blocked unsafe ZIP entry: {name}",
                )
            try:
                target = (dest_resolved / name).resolve()
                target.relative_to(dest_resolved)
            except (OSError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Blocked unsafe ZIP entry: {name}",
                ) from exc
            target_key = target.as_posix().casefold()
            if target_key in seen_targets:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Duplicate ZIP entry: {name}",
                )
            seen_targets.add(target_key)
        zf.extractall(dest_resolved)

    # Flatten a wrapper directory only when it contains recognizable project manifests.
    entries = [p for p in dest_resolved.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        inner = entries[0]
        manifest_names = {
            "requirements.txt",
            "pyproject.toml",
            "poetry.lock",
            "uv.lock",
            "setup.py",
            "setup.cfg",
            "pipfile",
        }
        if any(child.name.lower() in manifest_names for child in inner.iterdir()):
            for child in inner.iterdir():
                shutil.move(str(child), str(dest_resolved / child.name))
            inner.rmdir()


def create_repository_record(
    db: Session,
    *,
    name: str,
    source_type: str,
    source_uri: str,
    test_command: str = "pytest",
    python_version: str = "3.12",
    owner_id: uuid.UUID | None = None,
) -> tuple[Repository, Job]:
    """Create Repository + queued Job row prior to async ingestion."""
    settings = get_settings()
    repo_id = uuid.uuid4()
    storage_dir = (settings.repo_storage_root / str(repo_id)).resolve()
    storage_dir.mkdir(parents=True, exist_ok=True)

    repo = Repository(
        id=repo_id,
        owner_id=owner_id,
        name=name,
        slug=_slugify(name),
        ecosystem="python",
        source_type=source_type,
        source_uri=source_uri,
        storage_path=str(storage_dir),
        test_command=test_command,
        python_version=python_version,
    )
    job = Job(
        job_type="ingest",
        repository_id=repo.id,
        status="queued",
        progress_pct=0,
        current_step="queued",
    )
    db.add(repo)
    db.flush()  # Insert the repository before inserting its dependent job.
    db.add(job)
    db.commit()
    db.refresh(repo)
    db.refresh(job)
    return repo, job


def _checkout_requested_commit(
    checkout_dir: Path,
    commit_sha: str,
    git_env: dict[str, str],
) -> None:
    """Checkout a requested commit, fetching it explicitly if shallow history lacks it."""
    base_cmd = ["git", "-C", str(checkout_dir)]

    checkout_cmd = [*base_cmd, "checkout", "--force", commit_sha]

    try:
        subprocess.run(
            checkout_cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            env=git_env,
        )
        return
    except subprocess.CalledProcessError:
        logger.info(
            "Requested commit not present in shallow checkout; fetching it explicitly."
        )

    try:
        subprocess.run(
            [*base_cmd, "fetch", "--depth", "1", "origin", commit_sha],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
            env=git_env,
        )
        subprocess.run(
            checkout_cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            env=git_env,
        )
    except subprocess.CalledProcessError as fetch_error:
        raise RuntimeError(
            "Unable to retrieve the requested repository commit. "
            "Verify that the commit SHA exists and is accessible."
        ) from fetch_error


def _prepare_repo_checkout(
    repo: Repository,
    commit_sha: str | None = None,
) -> tuple[Path, str, str | None]:
    """Prepare a repository workspace and return its path, commit SHA, and message."""
    storage_root = Path(repo.storage_path)
    storage_root.mkdir(parents=True, exist_ok=True)
    checkout_dir = storage_root / "workspace"

    if repo.source_type == "zip_upload":
        if not checkout_dir.exists() or not checkout_dir.is_dir():
            raise RuntimeError("Uploaded archive workspace missing.")

        sha = commit_sha or "upload-head"
        return checkout_dir, sha, "Uploaded repository archive"

    if repo.source_type == "local_path":
        src = Path(repo.source_uri).expanduser().resolve()

        if not src.exists() or not src.is_dir():
            raise FileNotFoundError(
                f"Local repository directory not found: {src}"
            )

        if checkout_dir.exists():
            shutil.rmtree(checkout_dir)

        shutil.copytree(
            src,
            checkout_dir,
            ignore=shutil.ignore_patterns(
                ".venv",
                "venv",
                "__pycache__",
                ".pytest_cache",
                "node_modules",
            ),
        )

    elif repo.source_type == "git_url":
        with _git_auth_environment() as git_env:
            if not (checkout_dir / ".git").is_dir():
                if checkout_dir.exists():
                    shutil.rmtree(checkout_dir)

                clone_cmd = [
                    "git",
                    "clone",
                    "--depth",
                    "1" if not commit_sha else "20",
                ]
                if not commit_sha:
                    clone_cmd.extend(["--single-branch", "--no-tags"])
                clone_cmd.extend([repo.source_uri, str(checkout_dir)])

                subprocess.run(
                    clone_cmd,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    env=git_env,
                )
            else:
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(checkout_dir),
                        "fetch",
                        "--depth",
                        "1" if not commit_sha else "20",
                        "origin",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=git_env,
                )

                if not commit_sha:
                    subprocess.run(
                        [
                            "git",
                            "-C",
                            str(checkout_dir),
                            "remote",
                            "set-head",
                            "origin",
                            "--auto",
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env=git_env,
                    )

            if commit_sha:
                _checkout_requested_commit(checkout_dir, commit_sha, git_env)
            else:
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(checkout_dir),
                        "reset",
                        "--hard",
                        "origin/HEAD",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )

    else:
        raise ValueError(
            f"Unsupported repository source type: {repo.source_type}"
        )

    if (checkout_dir / ".git").is_dir():
        sha_proc = subprocess.run(
            [
                "git",
                "-C",
                str(checkout_dir),
                "rev-parse",
                "HEAD",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

        msg_proc = subprocess.run(
            [
                "git",
                "-C",
                str(checkout_dir),
                "log",
                "-1",
                "--pretty=%s",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

        return (
            checkout_dir,
            sha_proc.stdout.strip(),
            msg_proc.stdout.strip()[:300],
        )

    return (
        checkout_dir,
        commit_sha or "local-head",
        "Local directory snapshot",
    )


def ingest_snapshot_sync(
    db: Session,
    repo: Repository,
    *,
    commit_sha: str | None = None,
    allow_network: bool = True,
    progress_callback: Callable[[str, int], None] | None = None,
) -> Snapshot:
    """Run manifest parsing, resolution, NetworkX graph build, AST scan, and OSV/PyPI enrichment."""
    t_total_start = time.monotonic()
    if progress_callback:
        progress_callback("cloning_repository", 10)

    t0 = time.monotonic()
    workdir, resolved_sha, commit_msg = _prepare_repo_checkout(repo, commit_sha)
    checkout_ms = int((time.monotonic() - t0) * 1000)
    if progress_callback:
        progress_callback("discovering_manifests", 25)

    existing = db.scalar(
        select(Snapshot).where(
            Snapshot.repository_id == repo.id,
            Snapshot.commit_sha == resolved_sha,
            Snapshot.analyzer_version == "dtm-0.1.0",
        )
    )
    if existing is not None:
        return existing

    t0 = time.monotonic()
    parsed = parse_repository_manifests(workdir)
    manifest_parse_ms = int((time.monotonic() - t0) * 1000)
    if progress_callback:
        progress_callback("parsing_dependencies", 45)
        progress_callback("resolving_dependencies", 60)

    settings = get_settings()
    t0 = time.monotonic()
    resolution = resolve_requirements(
        parsed.requirements,
        allow_network=allow_network,
        python_version=repo.python_version,
        target_platform=settings.resolution_target_platform,
        locked_packages=parsed.locked_packages,
        project_requires_python=parsed.requires_python,
    )
    resolution_ms = int((time.monotonic() - t0) * 1000)
    if parsed.unsupported_manifests:
        resolution.success = False
    if parsed.warnings:
        resolution.success = False
    if progress_callback:
        progress_callback(
            "building_dependency_graph" if resolution.success else "resolution_incomplete",
            75,
        )

    t0 = time.monotonic()
    graph_data = build_dependency_graph(resolution)
    group_graph = resolve_dependency_groups(
        parsed.requirements,
        runtime_packages=set(resolution.packages.keys()),
        project_name=parsed.project_name,
        allow_network=allow_network,
        python_version=repo.python_version,
        target_platform=settings.resolution_target_platform,
        locked_packages=parsed.locked_packages,
    )
    graph_build_ms = int((time.monotonic() - t0) * 1000)

    # Fetch direct dependency PyPI summary metadata concurrently (or sequentially if monkeypatched)
    t0 = time.monotonic()
    direct_names = [
        pkg_name
        for pkg_name, pkg in resolution.packages.items()
        if allow_network and pkg.is_direct
    ]
    pypi_meta_map: dict[str, dict] = {}
    if direct_names:
        if fetch_pypi_package_info is _ORIGINAL_FETCH_PYPI_INFO and len(direct_names) > 1:
            workers = min(8, len(direct_names))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(fetch_pypi_package_info, pkg_name): pkg_name
                    for pkg_name in direct_names
                }
                for fut in as_completed(futures):
                    pkg_name = futures[fut]
                    try:
                        pypi_meta_map[pkg_name] = fut.result()
                    except Exception:
                        pypi_meta_map[pkg_name] = {}
        else:
            for pkg_name in direct_names:
                pypi_meta_map[pkg_name] = fetch_pypi_package_info(pkg_name)
    pypi_enrich_ms = int((time.monotonic() - t0) * 1000)

    if progress_callback:
        progress_callback("scanning_code_and_pypi", 82)

    t_persist_start = time.monotonic()
    snapshot = Snapshot(
        repository_id=repo.id,
        commit_sha=resolved_sha,
        commit_message=commit_msg,
        committed_at=datetime.now(UTC),
        manifest_hashes=parsed.manifest_hashes,
        lockfile_data={
            "warnings": parsed.warnings,
            "unsupported_manifests": parsed.unsupported_manifests,
            "resolution_success": resolution.success,
            "conflicts": resolution.conflicts,
            "failure_reasons": resolution.failure_reasons,
            "unresolved_packages": resolution.unresolved_packages,
            "environment": resolution.environment,
            "requires_python": parsed.requires_python,
            "dependency_groups": resolution.dependency_groups,
            "default_dependency_groups": parsed.default_dependency_groups,
            "optional_dependency_count": len(resolution.optional_requirements),
            "optional_requirements": resolution.optional_requirements,
            "group_graph": group_graph,
            "packages": {
                k: {
                    "version": v.version,
                    "is_direct": v.is_direct,
                    "specifier": v.specifier,
                    "source": v.source,
                    "requires_python": v.requires_python,
                    "extras": list(v.extras),
                }
                for k, v in resolution.packages.items()
            },
        },
        analyzer_version="dtm-0.1.0",
        status="ready",
    )
    db.add(snapshot)
    db.flush()

    node_map: dict[str, PackageNode] = {}
    nodes_to_add: list[PackageNode] = []
    for pkg_name, pkg in resolution.packages.items():
        node = PackageNode(
            snapshot_id=snapshot.id,
            name=pkg_name,
            ecosystem="pypi",
            specifier=pkg.specifier,
            resolved_version=pkg.version,
            is_direct=pkg.is_direct,
            depth=graph_data.depths.get(pkg_name, 1 if pkg.is_direct else 2),
            pypi_metadata=pypi_meta_map.get(pkg_name, {}),
            source=pkg.source,
        )
        nodes_to_add.append(node)
        node_map[pkg_name] = node
    db.add_all(nodes_to_add)
    db.flush()

    edges_to_add: list[DependencyEdge] = []
    for parent_name, child_name, expr in resolution.edges:
        child_node = node_map.get(child_name)
        if child_node is None:
            continue
        parent_node = node_map.get(parent_name) if parent_name else None
        edge = (parent_name, child_name, expr)
        metadata = resolution.edge_metadata.get(edge, {})
        edges_to_add.append(
            DependencyEdge(
                snapshot_id=snapshot.id,
                parent_node_id=parent_node.id if parent_node else None,
                child_node_id=child_node.id,
                constraint_expr=expr[:255],
                edge_type="direct" if parent_node is None else "transitive",
                extras=metadata.get("extras", []),
                environment_marker=metadata.get("environment_marker"),
            )
        )
    if edges_to_add:
        db.add_all(edges_to_add)

    # AST usage scan
    t0 = time.monotonic()
    known_pkgs = set(node_map.keys()) | {canonicalize_name(r.name) for r in parsed.requirements}
    usages = scan_repository_usages(workdir, known_packages=known_pkgs or None)
    ast_scan_ms = int((time.monotonic() - t0) * 1000)
    if usages:
        db.add_all(
            [
                ApiUsage(
                    snapshot_id=snapshot.id,
                    package_name=u.package_name,
                    file_path=u.file_path,
                    line_number=u.line_number,
                    col_offset=u.col_offset,
                    symbol_path=u.symbol_path,
                    usage_kind=u.usage_kind,
                    snippet=u.snippet,
                )
                for u in usages
            ]
        )

    if progress_callback:
        progress_callback("checking_vulnerabilities", 90)

    # OSV batch query for resolved packages
    vuln_count = 0
    osv_status = "not_requested"
    t0 = time.monotonic()
    if allow_network:
        osv_status = "checking"
        versioned = [
            (name, node.resolved_version)
            for name, node in node_map.items()
            if node.resolved_version
        ]
        osv_hits = query_osv_batch(versioned)
        vulns_to_add: list[VulnerabilityRecord] = []
        for pkg_name, vulns in osv_hits.items():
            node = node_map.get(pkg_name)
            for v in vulns:
                vuln_count += 1
                vulns_to_add.append(
                    VulnerabilityRecord(
                        package_node_id=node.id if node else None,
                        package_name=pkg_name,
                        advisory_id=v["advisory_id"],
                        aliases=v["aliases"],
                        severity=v["severity"],
                        cvss_score=v["cvss_score"],
                        affected_ranges=v["affected_ranges"],
                        fixed_versions=v["fixed_versions"],
                        summary=v["summary"],
                    )
                )
        if vulns_to_add:
            db.add_all(vulns_to_add)
        osv_status = osv_client_module.last_query_status
    osv_scan_ms = int((time.monotonic() - t0) * 1000)

    if progress_callback:
        progress_callback("saving_analysis_results", 96)

    db_persist_ms = int((time.monotonic() - t_persist_start) * 1000) - ast_scan_ms - osv_scan_ms
    total_ms = int((time.monotonic() - t_total_start) * 1000)
    timing_ms = {
        "checkout_ms": checkout_ms,
        "manifest_parse_ms": manifest_parse_ms,
        "resolution_ms": resolution_ms,
        "graph_build_ms": graph_build_ms,
        "pypi_enrich_ms": pypi_enrich_ms,
        "ast_scan_ms": ast_scan_ms,
        "osv_scan_ms": osv_scan_ms,
        "db_persist_ms": max(0, db_persist_ms),
        "total_ms": total_ms,
    }
    logger.info(
        "Ingest timings repo=%s sha=%s total_ms=%s checkout_ms=%s parse_ms=%s resolve_ms=%s "
        "pypi_ms=%s ast_ms=%s osv_ms=%s persist_ms=%s nodes=%s vulns=%s",
        repo.id,
        resolved_sha[:10],
        total_ms,
        checkout_ms,
        manifest_parse_ms,
        resolution_ms,
        pypi_enrich_ms,
        ast_scan_ms,
        osv_scan_ms,
        max(0, db_persist_ms),
        len(node_map),
        vuln_count,
    )

    snapshot.stats = {
        "node_count": len(node_map),
        "edge_count": len(resolution.edges),
        "direct_count": sum(1 for n in node_map.values() if n.is_direct),
        "api_usage_count": len(usages),
        "vulnerability_count": vuln_count,
        "resolution_success": resolution.success,
        "conflict_count": len(resolution.conflicts),
        "unresolved_count": len(resolution.unresolved_packages),
        "resolution_conflicts": resolution.conflicts,
        "resolution_failures": resolution.failure_reasons,
        "manifest_warnings": parsed.warnings,
        "unresolved_packages": resolution.unresolved_packages,
        "unsupported_manifests": parsed.unsupported_manifests,
        "resolution_environment": resolution.environment,
        "requires_python": parsed.requires_python,
        "dependency_groups": resolution.dependency_groups,
        "optional_dependency_count": len(resolution.optional_requirements),
        "group_node_count": len(group_graph.get("nodes", [])),
        "vulnerability_data_status": osv_status,
        "timing_ms": timing_ms,
    }
    db.commit()
    db.refresh(snapshot)
    return snapshot