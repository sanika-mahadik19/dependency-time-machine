from __future__ import annotations

import configparser
import hashlib
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

_REQ_INCLUDE_RE = re.compile(r"^(?:-r|--requirement)\s+(.+)$")
_CONSTRAINTS_RE = re.compile(r"^(?:-c|--constraint)\s+(.+)$")
MAX_MANIFEST_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class ParsedRequirement:
    """Normalized Python dependency requirement extracted from a manifest."""

    name: str
    specifier: str
    extras: tuple[str, ...] = ()
    marker: str | None = None
    source_file: str = ""
    raw_line: str = ""
    is_optional: bool = False
    is_constraint: bool = False
    url: str | None = None


@dataclass(frozen=True)
class LockedDependency:
    name: str
    specifier: str = ""
    marker: str | None = None
    extras: tuple[str, ...] = ()
    optional: bool = False
    url: str | None = None
    optional_extras: tuple[str, ...] = ()


@dataclass(frozen=True)
class LockedPackage:
    name: str
    version: str
    dependencies: tuple[LockedDependency, ...] = ()
    requires_python: str = ""
    source: str = "lockfile"
    resolution_markers: tuple[str, ...] = ()


@dataclass
class ManifestParseResult:
    """All parsed requirements and manifest SHA256 hashes for a snapshot."""

    requirements: list[ParsedRequirement] = field(default_factory=list)
    manifest_hashes: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    locked_packages: list[LockedPackage] = field(default_factory=list)
    unsupported_manifests: list[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as manifest:
        for chunk in iter(lambda: manifest.read(64 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _oversized_manifest_warning(rel_path: str) -> str:
    limit_mib = MAX_MANIFEST_BYTES // (1024 * 1024)
    return f"{rel_path}: manifest exceeds the {limit_mib} MiB parser limit"


def _strip_inline_comment(line: str) -> str:
    # Preserve `#egg=` fragments inside VCS URLs, strip standard comments
    if " #" in line:
        line = line.split(" #", 1)[0]
    return line.strip()


def _parse_poetry_spec(name: str, spec: object, source_file: str, *, is_optional: bool = False) -> ParsedRequirement | None:
    norm = canonicalize_name(name)
    if norm == "python":
        return None
    if isinstance(spec, str):
        expr = _poetry_caret_to_pep440(spec)
        return ParsedRequirement(
            name=norm,
            specifier=expr,
            source_file=source_file,
            raw_line=f"{name} = {spec!r}",
            is_optional=is_optional,
        )
    if isinstance(spec, dict):
        ver = str(spec.get("version", ""))
        expr = _poetry_caret_to_pep440(ver) if ver else ""
        extras = tuple(sorted(str(e) for e in spec.get("extras", [])))
        opt = bool(spec.get("optional", False)) or is_optional
        markers = spec.get("markers")
        return ParsedRequirement(
            name=norm,
            specifier=expr,
            extras=extras,
            marker=str(markers) if markers else None,
            source_file=source_file,
            raw_line=f"{name} = {spec!r}",
            is_optional=opt,
            url=next(
                (
                    str(spec[key])
                    for key in ("url", "git", "path", "file")
                    if spec.get(key)
                ),
                None,
            ),
        )
    return None


def _poetry_caret_to_pep440(spec: str) -> str:
    """Convert simple Poetry ^ / ~ constraints to PEP 440 specifiers when possible."""
    s = spec.strip()
    if not s or s == "*":
        return ""
    if s.startswith("^"):
        raw = s[1:].strip()
        try:
            version = Version(raw)
        except InvalidVersion:
            return s
        release = list(version.release)
        if release[0] != 0 or len(release) == 1:
            release = [release[0] + 1, 0, 0]
        elif release[1] != 0 or len(release) == 2:
            release = [0, release[1] + 1, 0]
        else:
            release = [0, 0, release[2] + 1]
        return f">={raw},<{'.'.join(str(part) for part in release)}"
    if s.startswith("~"):
        raw = s[1:].strip()
        try:
            version = Version(raw)
        except InvalidVersion:
            return s
        release = list(version.release)
        if len(release) >= 2:
            upper = f"{release[0]}.{release[1] + 1}.0"
        else:
            upper = f"{release[0] + 1}.0.0"
        return f">={raw},<{upper}"
    if re.match(r"^\d", s):
        return f"=={s}"
    return s


def parse_requirements_txt(
    file_path: Path,
    repo_root: Path,
    visited: set[tuple[Path, bool]] | None = None,
    *,
    is_constraint: bool = False,
) -> tuple[list[ParsedRequirement], dict[str, str], list[str]]:
    """Parse a requirements.txt file recursively while guarding against path traversal."""
    visited = visited if visited is not None else set()
    resolved = file_path.resolve()
    root_resolved = repo_root.resolve()
    try:
        rel_path = resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        return [], {}, [f"Blocked requirements include outside repo root: {file_path}"]

    visit_key = (resolved, is_constraint)
    if visit_key in visited:
        return [], {}, []
    if not resolved.is_file():
        return [], {}, [f"{rel_path}: included requirements file not found"]
    visited.add(visit_key)
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)]

    hashes: dict[str, str] = {rel_path: _sha256_file(resolved)}
    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []

    raw_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    # Join backslash line continuations
    joined_lines: list[str] = []
    buf = ""
    for line in raw_lines:
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            joined_lines.append((buf + stripped).strip())
            buf = ""
    if buf:
        joined_lines.append(buf.strip())

    for line in joined_lines:
        clean = _strip_inline_comment(line)
        if not clean or clean.startswith("#"):
            continue
        inc_match = _REQ_INCLUDE_RE.match(clean)
        constraint_match = _CONSTRAINTS_RE.match(clean)
        if inc_match or constraint_match:
            include_match = inc_match or constraint_match
            assert include_match is not None
            target = (resolved.parent / include_match.group(1).strip()).resolve()
            sub_reqs, sub_hashes, sub_warn = parse_requirements_txt(
                target,
                root_resolved,
                visited,
                is_constraint=is_constraint or constraint_match is not None,
            )
            reqs.extend(sub_reqs)
            hashes.update(sub_hashes)
            warnings.extend(sub_warn)
            continue
        if clean.startswith(("-", "--")):
            warnings.append(f"{rel_path}: skipped pip option '{clean}'")
            continue
        try:
            parsed = Requirement(clean)
        except InvalidRequirement as exc:
            warnings.append(f"{rel_path}: invalid requirement '{clean}' ({exc})")
            continue
        reqs.append(
            ParsedRequirement(
                name=canonicalize_name(parsed.name),
                specifier=str(parsed.specifier),
                extras=tuple(sorted(parsed.extras)),
                marker=str(parsed.marker) if parsed.marker else None,
                source_file=rel_path,
                raw_line=clean,
                is_constraint=is_constraint,
                url=parsed.url,
            )
        )

    return reqs, hashes, warnings


def parse_pyproject_toml(file_path: Path, repo_root: Path) -> tuple[list[ParsedRequirement], dict[str, str], list[str]]:
    """Parse PEP 621 and Poetry dependencies from pyproject.toml."""
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)]
    hashes = {rel_path: _sha256_file(resolved)}
    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []

    data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))

    project = data.get("project", {})
    if "dependencies" in project.get("dynamic", []):
        warnings.append(f"{rel_path}: dynamic PEP 621 dependencies are unsupported")
    if data.get("dependency-groups") or project.get("dependency-groups"):
        warnings.append(f"{rel_path}: PEP 735 dependency groups are not resolved")
    for raw_dep in project.get("dependencies", []):
        try:
            parsed = Requirement(str(raw_dep))
            reqs.append(
                ParsedRequirement(
                    name=canonicalize_name(parsed.name),
                    specifier=str(parsed.specifier),
                    extras=tuple(sorted(parsed.extras)),
                    marker=str(parsed.marker) if parsed.marker else None,
                    source_file=rel_path,
                    raw_line=str(raw_dep),
                    url=parsed.url,
                )
            )
        except InvalidRequirement as exc:
            warnings.append(f"{rel_path}: invalid PEP 621 dep '{raw_dep}' ({exc})")

    for group_name, group_deps in project.get("optional-dependencies", {}).items():
        for raw_dep in group_deps:
            try:
                parsed = Requirement(str(raw_dep))
                reqs.append(
                    ParsedRequirement(
                        name=canonicalize_name(parsed.name),
                        specifier=str(parsed.specifier),
                        extras=tuple(sorted(parsed.extras)),
                        marker=str(parsed.marker) if parsed.marker else None,
                        source_file=rel_path,
                        raw_line=f"[{group_name}] {raw_dep}",
                        is_optional=True,
                        url=parsed.url,
                    )
                )
            except InvalidRequirement as exc:
                warnings.append(f"{rel_path}: invalid optional dep '{raw_dep}' ({exc})")

    poetry = data.get("tool", {}).get("poetry", {})
    for name, spec in poetry.get("dependencies", {}).items():
        item = _parse_poetry_spec(name, spec, rel_path)
        if item is not None:
            reqs.append(item)
        elif canonicalize_name(name) != "python":
            warnings.append(f"{rel_path}: unsupported Poetry dependency declaration for {name!r}")

    for group_data in poetry.get("group", {}).values():
        for name, spec in group_data.get("dependencies", {}).items():
            item = _parse_poetry_spec(name, spec, rel_path, is_optional=True)
            if item is not None:
                reqs.append(item)
            elif canonicalize_name(name) != "python":
                warnings.append(
                    f"{rel_path}: unsupported Poetry dependency declaration for {name!r}"
                )

    return reqs, hashes, warnings


def _locked_dependency(
    name: str,
    raw: object,
    source_file: str,
) -> tuple[LockedDependency | None, str | None]:
    if name.lower() == "python":
        return None, None

    marker: str | None = None
    extras: tuple[str, ...] = ()
    optional = False
    url: str | None = None
    if isinstance(raw, dict):
        version = str(raw.get("version", "")).strip()
        marker_value = raw.get("markers") or raw.get("marker")
        marker = str(marker_value) if marker_value else None
        extras = tuple(sorted(str(extra) for extra in raw.get("extras", [])))
        optional = bool(raw.get("optional", False))
        url_value = next(
            (raw[key] for key in ("url", "git", "path", "file") if raw.get(key)),
            None,
        )
        url = str(url_value) if url_value else None
        if not version and not url:
            return None, f"{source_file}: lock constraint for {name!r} has no version"
    else:
        version = str(raw).strip()

    specifier = _poetry_caret_to_pep440(version)
    try:
        Requirement(f"{canonicalize_name(name)}{specifier}")
    except InvalidRequirement as exc:
        return None, f"{source_file}: unsupported lock constraint for {name!r}: {exc}"
    return (
        LockedDependency(
            name=canonicalize_name(name),
            specifier=specifier,
            marker=marker,
            extras=extras,
            optional=optional,
            url=url,
        ),
        None,
    )


def parse_poetry_lock(
    file_path: Path,
    repo_root: Path,
) -> tuple[list[LockedPackage], dict[str, str], list[str]]:
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)]
    data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    hashes = {rel_path: _sha256_file(resolved)}
    packages: list[LockedPackage] = []
    warnings: list[str] = []

    for package in data.get("package", []):
        name = canonicalize_name(str(package.get("name", "")))
        version = str(package.get("version", ""))
        if not name or not version:
            warnings.append(f"{rel_path}: skipped lock entry with missing name or version")
            continue
        try:
            Version(version)
        except InvalidVersion:
            warnings.append(f"{rel_path}: skipped lock entry with invalid version for {name}")
            continue

        dependencies: list[LockedDependency] = []
        for dep_name, raw_dep in package.get("dependencies", {}).items():
            dependency, warning = _locked_dependency(dep_name, raw_dep, rel_path)
            if dependency is not None:
                dependencies.append(dependency)
            if warning:
                warnings.append(warning)

        extras_by_dependency: dict[str, set[str]] = {}
        raw_extras = package.get("extras", {})
        if not isinstance(raw_extras, dict):
            warnings.append(f"{rel_path}: skipped unsupported Poetry extras for {name}")
        else:
            for extra_name, raw_extra_dependencies in raw_extras.items():
                if not isinstance(raw_extra_dependencies, list):
                    warnings.append(
                        f"{rel_path}: invalid Poetry extra {extra_name!r} for {name}"
                    )
                    continue
                for raw_extra_dependency in raw_extra_dependencies:
                    if not isinstance(raw_extra_dependency, str):
                        warnings.append(
                            f"{rel_path}: invalid dependency in Poetry extra {extra_name!r}"
                        )
                        continue
                    requirement_text = re.sub(
                        r"\s+\(([^()]*)\)\s*$",
                        r"\1",
                        raw_extra_dependency,
                    )
                    try:
                        extra_requirement = Requirement(requirement_text)
                    except InvalidRequirement as exc:
                        warnings.append(
                            f"{rel_path}: invalid dependency {raw_extra_dependency!r} "
                            f"in Poetry extra {extra_name!r} ({exc})"
                        )
                        continue
                    extras_by_dependency.setdefault(
                        canonicalize_name(extra_requirement.name),
                        set(),
                    ).add(str(extra_name))

        locked_dependency_names = {dependency.name for dependency in dependencies}
        for extra_dependency_name in sorted(extras_by_dependency.keys() - locked_dependency_names):
            warnings.append(
                f"{rel_path}: Poetry extra dependency {extra_dependency_name!r} "
                f"for {name} is missing from the lock dependency table"
            )
        dependencies = [
            replace(
                dependency,
                optional_extras=tuple(
                    sorted(extras_by_dependency.get(dependency.name, set()))
                ),
            )
            if dependency.optional
            else dependency
            for dependency in dependencies
        ]
        packages.append(
            LockedPackage(
                name=name,
                version=version,
                dependencies=tuple(dependencies),
                requires_python=str(package.get("python-versions", "")),
                source="poetry.lock",
            )
        )
    return packages, hashes, warnings


def parse_uv_lock(
    file_path: Path,
    repo_root: Path,
) -> tuple[list[LockedPackage], dict[str, str], list[str]]:
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)]
    data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    hashes = {rel_path: _sha256_file(resolved)}
    packages: list[LockedPackage] = []
    warnings: list[str] = []

    for package in data.get("package", []):
        name = canonicalize_name(str(package.get("name", "")))
        version = str(package.get("version", ""))
        if not name or not version:
            warnings.append(f"{rel_path}: skipped lock entry with missing name or version")
            continue
        try:
            Version(version)
        except InvalidVersion:
            warnings.append(f"{rel_path}: skipped lock entry with invalid version for {name}")
            continue

        dependencies: list[LockedDependency] = []
        metadata = package.get("metadata", {})
        raw_requires = metadata.get("requires-dist", [])
        if raw_requires:
            for raw in raw_requires:
                try:
                    requirement = Requirement(str(raw))
                except InvalidRequirement as exc:
                    warnings.append(f"{rel_path}: invalid locked dependency {raw!r} ({exc})")
                    continue
                dependencies.append(
                    LockedDependency(
                        name=canonicalize_name(requirement.name),
                        specifier=str(requirement.specifier),
                        marker=str(requirement.marker) if requirement.marker else None,
                        extras=tuple(sorted(requirement.extras)),
                        url=requirement.url,
                    )
                )
        else:
            for raw in package.get("dependencies", []):
                if not isinstance(raw, dict) or not raw.get("name"):
                    warnings.append(f"{rel_path}: skipped unsupported uv dependency entry")
                    continue
                dependency, warning = _locked_dependency(
                    str(raw["name"]),
                    {
                        "version": str(raw.get("specifier") or raw.get("version") or ""),
                        "marker": raw.get("marker"),
                    },
                    rel_path,
                )
                if dependency is not None:
                    dependencies.append(dependency)
                if warning:
                    warnings.append(warning)

        raw_resolution_markers = package.get("resolution-markers", ())
        if isinstance(raw_resolution_markers, str):
            resolution_markers = (raw_resolution_markers,)
        elif isinstance(raw_resolution_markers, list):
            resolution_markers = tuple(
                str(marker)
                for marker in raw_resolution_markers
                if isinstance(marker, str) and marker.strip()
            )
        else:
            resolution_markers = ()

        packages.append(
            LockedPackage(
                name=name,
                version=version,
                dependencies=tuple(dependencies),
                requires_python=str(metadata.get("requires-python", "")),
                source="uv.lock",
                resolution_markers=resolution_markers,
            )
        )
    return packages, hashes, warnings


def _find_case_insensitive_files(repo_root: Path, names: set[str]) -> list[tuple[str, Path]]:
    matches: list[tuple[str, Path]] = []
    if not repo_root.is_dir():
        return matches
    canonical_names = {name.lower(): name for name in names}
    for path in repo_root.iterdir():
        if not path.is_file():
            continue
        canonical = canonical_names.get(path.name.lower())
        if canonical:
            matches.append((canonical, path))
    return sorted(matches)


def _setup_cfg_has_dependencies(file_path: Path) -> bool:
    try:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(file_path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return True

    dependency_keys = {"install_requires", "setup_requires", "tests_require", "dependency_links"}
    if parser.has_section("options"):
        if any(
            parser.has_option("options", key) and parser.get("options", key).strip()
            for key in dependency_keys
        ):
            return True
    if parser.has_section("options.extras_require"):
        if any(value.strip() for key, value in parser.items("options.extras_require")):
            return True
    return False


def parse_repository_manifests(repo_root: Path) -> ManifestParseResult:
    """Discover and parse Python dependency manifests in a repository directory."""
    result = ManifestParseResult()
    seen_req_files: set[tuple[Path, bool]] = set()

    candidates = sorted(repo_root.glob("requirements*.txt"))
    req_dir = repo_root / "requirements"
    if req_dir.is_dir():
        candidates.extend(sorted(req_dir.glob("*.txt")))

    for req_file in candidates:
        if req_file.resolve() in seen_req_files:
            continue
        reqs, hashes, warns = parse_requirements_txt(req_file, repo_root, seen_req_files)
        result.requirements.extend(reqs)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        reqs, hashes, warns = parse_pyproject_toml(pyproject, repo_root)
        result.requirements.extend(reqs)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    poetry_lock = repo_root / "poetry.lock"
    if poetry_lock.is_file():
        packages, hashes, warns = parse_poetry_lock(poetry_lock, repo_root)
        result.locked_packages.extend(packages)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    uv_lock = repo_root / "uv.lock"
    if uv_lock.is_file():
        packages, hashes, warns = parse_uv_lock(uv_lock, repo_root)
        result.locked_packages.extend(packages)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)
    if poetry_lock.is_file() and uv_lock.is_file():
        result.unsupported_manifests.append(
            "Both poetry.lock and uv.lock are present; select one authoritative lockfile"
        )

    unsupported_names = {
        "pipfile",
        "pipfile.lock",
        "setup.py",
        "environment.yml",
        "environment.yaml",
    }
    for name, _path in _find_case_insensitive_files(repo_root, unsupported_names):
        result.unsupported_manifests.append(name)

    setup_cfg_matches = _find_case_insensitive_files(repo_root, {"setup.cfg"})
    for _name, setup_cfg in setup_cfg_matches:
        if _setup_cfg_has_dependencies(setup_cfg):
            result.unsupported_manifests.append("setup.cfg")
    if not result.manifest_hashes and not result.unsupported_manifests:
        result.unsupported_manifests.append("No supported Python dependency manifest found")

    return result
