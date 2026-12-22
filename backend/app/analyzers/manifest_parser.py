from __future__ import annotations

import ast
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
    dependency_group: str | None = None


@dataclass(frozen=True)
class LockedDependency:
    name: str
    specifier: str = ""
    marker: str | None = None
    extras: tuple[str, ...] = ()
    optional: bool = False
    url: str | None = None
    optional_extras: tuple[str, ...] = ()
    dependency_group: str | None = None


@dataclass(frozen=True)
class LockedPackage:
    name: str
    version: str
    dependencies: tuple[LockedDependency, ...] = ()
    requires_python: str = ""
    source: str = "lockfile"
    resolution_markers: tuple[str, ...] = ()
    dev_dependencies: tuple[LockedDependency, ...] = ()
    is_virtual: bool = False


@dataclass
class ManifestParseResult:
    """All parsed requirements and manifest SHA256 hashes for a snapshot."""

    requirements: list[ParsedRequirement] = field(default_factory=list)
    manifest_hashes: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    locked_packages: list[LockedPackage] = field(default_factory=list)
    unsupported_manifests: list[str] = field(default_factory=list)
    requires_python: str = ""
    default_dependency_groups: list[str] = field(default_factory=list)
    project_name: str = ""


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


_HASH_OPT_RE = re.compile(r"\s+--hash=[^\s]+")
_DEV_REQ_GROUP_TOKENS = {
    "dev",
    "test",
    "tests",
    "testing",
    "lint",
    "docs",
    "doc",
    "typing",
    "ci",
    "optional",
    "quality",
}


def _infer_requirements_group(file_path: Path, repo_root: Path) -> str | None:
    """Classify dev/test/docs requirements files separately from runtime requirements."""
    try:
        rel = file_path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        return None
    parts = [p.lower() for p in rel.parts]
    stem = file_path.stem.lower()
    if len(parts) >= 2 and parts[-2] == "requirements":
        if stem in _DEV_REQ_GROUP_TOKENS:
            return stem
    for sep in ("-", "_", "."):
        if stem.startswith(f"requirements{sep}"):
            suffix = stem[len(f"requirements{sep}") :]
            if suffix in _DEV_REQ_GROUP_TOKENS:
                return suffix
    return None


def parse_requirements_txt(
    file_path: Path,
    repo_root: Path,
    visited: set[tuple[Path, bool]] | None = None,
    *,
    is_constraint: bool = False,
    is_optional: bool = False,
    dependency_group: str | None = None,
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
            raw_target = include_match.group(1).strip().strip("'\"")
            target = (resolved.parent / raw_target).resolve()
            sub_group = _infer_requirements_group(target, root_resolved)
            sub_is_optional = (sub_group is not None) if (sub_group is not None) else is_optional
            sub_reqs, sub_hashes, sub_warn = parse_requirements_txt(
                target,
                root_resolved,
                visited,
                is_constraint=is_constraint or constraint_match is not None,
                is_optional=sub_is_optional,
                dependency_group=sub_group or dependency_group,
            )
            reqs.extend(sub_reqs)
            hashes.update(sub_hashes)
            warnings.extend(sub_warn)
            continue
        editable_self_match = re.match(
            r"^(?:-e|--editable)\s+\.(?:\[(?P<extras>[^\]]+)\])?$",
            clean,
        )
        if editable_self_match:
            # Editable local project install (e.g. `-e .[socks]` in requirements-dev.txt)
            continue
        if clean.startswith(("-", "--")):
            warnings.append(f"{rel_path}: skipped pip option '{clean}'")
            continue
        if clean in {"."} or re.match(r"^\.\[(?P<extras>[^\]]+)\]$", clean):
            continue
        req_text = _HASH_OPT_RE.sub("", clean).strip()
        try:
            parsed = Requirement(req_text)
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
                is_optional=is_optional,
                is_constraint=is_constraint,
                url=parsed.url,
                dependency_group=dependency_group,
            )
        )

    return reqs, hashes, warnings


def _expand_pep735_group(
    group_name: str,
    groups_by_norm: dict[str, list[object]],
    rel_path: str,
    stack: list[str],
    warnings: list[str],
) -> list[str]:
    if group_name in stack:
        cycle = " -> ".join([*stack, group_name])
        msg = f"{rel_path}: cyclic PEP 735 dependency group include ({cycle})"
        if msg not in warnings:
            warnings.append(msg)
        return []
    entries = groups_by_norm.get(group_name)
    if entries is None:
        msg = f"{rel_path}: PEP 735 dependency group references unknown include-group {group_name!r}"
        if msg not in warnings:
            warnings.append(msg)
        return []

    resolved_items: list[str] = []
    for item in entries:
        if isinstance(item, str):
            resolved_items.append(item)
        elif isinstance(item, dict) and isinstance(item.get("include-group"), str):
            target = canonicalize_name(item["include-group"])
            resolved_items.extend(
                _expand_pep735_group(target, groups_by_norm, rel_path, [*stack, group_name], warnings)
            )
        else:
            warnings.append(
                f"{rel_path}: unsupported entry {item!r} in PEP 735 dependency group {group_name!r}"
            )
    return resolved_items


def parse_pyproject_toml(
    file_path: Path, repo_root: Path
) -> tuple[list[ParsedRequirement], dict[str, str], list[str], str, list[str]]:
    """Parse PEP 621, PEP 735, and Poetry dependencies from pyproject.toml."""
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)], "", []
    hashes = {rel_path: _sha256_file(resolved)}
    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []

    try:
        data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    except tomllib.TOMLDecodeError as exc:
        return [], hashes, [f"{rel_path}: invalid TOML syntax ({exc})"], "", []
    if not isinstance(data, dict):
        return [], hashes, [f"{rel_path}: invalid pyproject.toml root structure"], "", []

    project = data.get("project", {})
    if not isinstance(project, dict):
        warnings.append(f"{rel_path}: [project] must be a table")
        project = {}

    requires_python = str(project.get("requires-python") or "").strip()
    if "dependencies" in project.get("dynamic", []):
        warnings.append(f"{rel_path}: dynamic PEP 621 dependencies are unsupported")
    if project.get("dependency-groups"):
        warnings.append(
            f"{rel_path}: [project.dependency-groups] is invalid; PEP 735 requires top-level [dependency-groups]"
        )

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

    opt_deps = project.get("optional-dependencies", {})
    if isinstance(opt_deps, dict):
        for group_name, group_deps in opt_deps.items():
            if not isinstance(group_deps, list):
                warnings.append(f"{rel_path}: optional-dependencies.{group_name} must be a list")
                continue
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
                            dependency_group=canonicalize_name(str(group_name)),
                        )
                    )
                except InvalidRequirement as exc:
                    warnings.append(f"{rel_path}: invalid optional dep '{raw_dep}' ({exc})")

    # PEP 735 [dependency-groups]
    raw_dep_groups = data.get("dependency-groups")
    groups_by_norm: dict[str, list[object]] = {}
    if raw_dep_groups is not None:
        if not isinstance(raw_dep_groups, dict):
            warnings.append(f"{rel_path}: [dependency-groups] must be a table")
        else:
            for gname, gentries in raw_dep_groups.items():
                norm_group = canonicalize_name(str(gname))
                if not isinstance(gentries, list):
                    warnings.append(f"{rel_path}: dependency group {gname!r} must be a list")
                    continue
                if norm_group in groups_by_norm:
                    warnings.append(f"{rel_path}: duplicate normalized dependency group {norm_group!r}")
                    continue
                groups_by_norm[norm_group] = gentries

            for norm_group in groups_by_norm:
                expanded = _expand_pep735_group(norm_group, groups_by_norm, rel_path, [], warnings)
                for raw_dep in expanded:
                    try:
                        parsed = Requirement(str(raw_dep))
                        reqs.append(
                            ParsedRequirement(
                                name=canonicalize_name(parsed.name),
                                specifier=str(parsed.specifier),
                                extras=tuple(sorted(parsed.extras)),
                                marker=str(parsed.marker) if parsed.marker else None,
                                source_file=rel_path,
                                raw_line=f"[group:{norm_group}] {raw_dep}",
                                is_optional=True,
                                url=parsed.url,
                                dependency_group=norm_group,
                            )
                        )
                    except InvalidRequirement as exc:
                        warnings.append(
                            f"{rel_path}: invalid PEP 735 dep '{raw_dep}' in group '{norm_group}' ({exc})"
                        )

    tool = data.get("tool", {})
    pdm_cfg = tool.get("pdm", {}) if isinstance(tool, dict) else {}
    pdm_dev = pdm_cfg.get("dev-dependencies", {}) if isinstance(pdm_cfg, dict) else {}
    if isinstance(pdm_dev, dict):
        for group_name, group_deps in pdm_dev.items():
            if not isinstance(group_deps, list):
                continue
            norm_group = canonicalize_name(str(group_name))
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
                            raw_line=f"[pdm:{group_name}] {raw_dep}",
                            is_optional=True,
                            url=parsed.url,
                            dependency_group=norm_group,
                        )
                    )
                except InvalidRequirement as exc:
                    warnings.append(f"{rel_path}: invalid PDM dev dep '{raw_dep}' ({exc})")

    uv_cfg = tool.get("uv", {}) if isinstance(tool, dict) else {}
    default_groups: list[str] = []
    raw_default_groups = uv_cfg.get("default-groups") if isinstance(uv_cfg, dict) else None
    if raw_default_groups == "all":
        default_groups = sorted(groups_by_norm.keys())
    elif isinstance(raw_default_groups, list):
        for gname in raw_default_groups:
            if not isinstance(gname, str):
                warnings.append(f"{rel_path}: invalid entry {gname!r} in tool.uv.default-groups")
                continue
            norm_group = canonicalize_name(gname)
            if groups_by_norm and norm_group not in groups_by_norm:
                warnings.append(
                    f"{rel_path}: tool.uv.default-groups references unknown group {gname!r}"
                )
            else:
                default_groups.append(norm_group)
    elif raw_default_groups is not None:
        warnings.append(f"{rel_path}: tool.uv.default-groups must be 'all' or a list")

    poetry = tool.get("poetry", {}) if isinstance(tool, dict) else {}
    if isinstance(poetry, dict):
        poetry_deps = poetry.get("dependencies", {})
        if isinstance(poetry_deps, dict):
            for name, spec in poetry_deps.items():
                if canonicalize_name(name) == "python":
                    if isinstance(spec, str) and not requires_python:
                        requires_python = _poetry_caret_to_pep440(spec)
                    continue
                item = _parse_poetry_spec(name, spec, rel_path)
                if item is not None:
                    reqs.append(item)
                else:
                    warnings.append(
                        f"{rel_path}: unsupported Poetry dependency declaration for {name!r}"
                    )

        poetry_groups = poetry.get("group", {})
        if isinstance(poetry_groups, dict):
            for group_name, group_data in poetry_groups.items():
                if not isinstance(group_data, dict):
                    continue
                for name, spec in group_data.get("dependencies", {}).items():
                    if canonicalize_name(name) == "python":
                        continue
                    item = _parse_poetry_spec(name, spec, rel_path, is_optional=True)
                    if item is not None:
                        reqs.append(replace(item, dependency_group=canonicalize_name(str(group_name))))
                    else:
                        warnings.append(
                            f"{rel_path}: unsupported Poetry dependency declaration for {name!r}"
                        )

    return reqs, hashes, warnings, requires_python, default_groups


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
    hashes = {rel_path: _sha256_file(resolved)}
    try:
        data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    except tomllib.TOMLDecodeError as exc:
        return [], hashes, [f"{rel_path}: invalid TOML syntax ({exc})"]
    if not isinstance(data, dict) or not isinstance(data.get("package", []), list):
        return [], hashes, [f"{rel_path}: malformed poetry.lock structure"]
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


def _parse_uv_dependency_entry(
    raw: object,
    rel_path: str,
    *,
    optional: bool = False,
    optional_extras: tuple[str, ...] = (),
    dependency_group: str | None = None,
) -> tuple[LockedDependency | None, str | None]:
    if isinstance(raw, str):
        try:
            requirement = Requirement(raw)
        except InvalidRequirement as exc:
            return None, f"{rel_path}: invalid locked dependency {raw!r} ({exc})"
        return (
            LockedDependency(
                name=canonicalize_name(requirement.name),
                specifier=str(requirement.specifier),
                marker=str(requirement.marker) if requirement.marker else None,
                extras=tuple(sorted(requirement.extras)),
                optional=optional,
                url=requirement.url,
                optional_extras=optional_extras,
                dependency_group=dependency_group,
            ),
            None,
        )

    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
        return None, f"{rel_path}: skipped unsupported uv dependency entry"

    dep_name = canonicalize_name(raw["name"])
    if dep_name == "python":
        return None, None

    raw_version = str(raw.get("version") or "").strip()
    raw_specifier = str(raw.get("specifier") or "").strip()
    if raw_version:
        specifier = _poetry_caret_to_pep440(raw_version)
    elif raw_specifier:
        specifier = _poetry_caret_to_pep440(raw_specifier)
    else:
        specifier = ""

    raw_extras = raw.get("extras")
    if isinstance(raw_extras, str):
        extras = (raw_extras,)
    elif isinstance(raw_extras, list):
        extras = tuple(sorted(str(item) for item in raw_extras))
    else:
        extras = ()

    raw_extra_opt = raw.get("extra")
    dep_opt_extras = optional_extras
    dep_optional = optional
    if isinstance(raw_extra_opt, str) and raw_extra_opt.strip():
        dep_optional = True
        dep_opt_extras = tuple(sorted({*dep_opt_extras, raw_extra_opt.strip()}))
    elif isinstance(raw_extra_opt, list) and raw_extra_opt:
        dep_optional = True
        dep_opt_extras = tuple(sorted({*dep_opt_extras, *(str(e).strip() for e in raw_extra_opt if str(e).strip())}))

    marker_val = raw.get("marker") or raw.get("markers")
    marker = str(marker_val) if marker_val else None

    url_value = next(
        (raw[key] for key in ("url", "git", "path", "file") if raw.get(key)),
        None,
    )
    url = str(url_value) if url_value else None

    try:
        Requirement(f"{dep_name}{specifier}")
    except InvalidRequirement as exc:
        return None, f"{rel_path}: unsupported lock constraint for {dep_name!r}: {exc}"

    return (
        LockedDependency(
            name=dep_name,
            specifier=specifier,
            marker=marker,
            extras=extras,
            optional=dep_optional,
            url=url,
            optional_extras=dep_opt_extras,
            dependency_group=dependency_group,
        ),
        None,
    )


def parse_uv_lock(
    file_path: Path,
    repo_root: Path,
) -> tuple[list[LockedPackage], dict[str, str], list[str], str]:
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)], ""
    hashes = {rel_path: _sha256_file(resolved)}
    try:
        data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    except tomllib.TOMLDecodeError as exc:
        return [], hashes, [f"{rel_path}: invalid TOML syntax ({exc})"], ""
    if not isinstance(data, dict) or not isinstance(data.get("package", []), list):
        return [], hashes, [f"{rel_path}: malformed uv.lock structure"], ""

    packages: list[LockedPackage] = []
    warnings: list[str] = []
    top_requires_python = str(data.get("requires-python") or "").strip()

    for package in data.get("package", []):
        if not isinstance(package, dict):
            warnings.append(f"{rel_path}: skipped non-table lock entry")
            continue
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

        source_info = package.get("source")
        is_virtual = isinstance(source_info, dict) and (
            "virtual" in source_info or "editable" in source_info
        )

        metadata = package.get("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}

        dependencies: list[LockedDependency] = []
        raw_deps = package.get("dependencies", [])
        raw_requires = metadata.get("requires-dist", [])

        if isinstance(raw_deps, list) and raw_deps:
            # Prefer explicit locked dependencies table; enrich specifiers from metadata.requires-dist if available
            spec_by_dep: dict[str, str] = {}
            if isinstance(raw_requires, list):
                for raw_req in raw_requires:
                    parsed_meta_dep, _ = _parse_uv_dependency_entry(raw_req, rel_path)
                    if parsed_meta_dep and parsed_meta_dep.specifier and parsed_meta_dep.name not in spec_by_dep:
                        spec_by_dep[parsed_meta_dep.name] = parsed_meta_dep.specifier
            for raw in raw_deps:
                dependency, warning = _parse_uv_dependency_entry(raw, rel_path)
                if dependency is not None:
                    if not dependency.specifier and dependency.name in spec_by_dep:
                        dependency = replace(dependency, specifier=spec_by_dep[dependency.name])
                    dependencies.append(dependency)
                if warning:
                    warnings.append(warning)
        elif isinstance(raw_requires, list) and raw_requires:
            for raw in raw_requires:
                dependency, warning = _parse_uv_dependency_entry(raw, rel_path)
                if dependency is not None:
                    dependencies.append(dependency)
                if warning:
                    warnings.append(warning)

        raw_opt_deps = package.get("optional-dependencies", {})
        if isinstance(raw_opt_deps, dict):
            for extra_name, extra_list in raw_opt_deps.items():
                if not isinstance(extra_list, list):
                    continue
                for raw in extra_list:
                    dependency, warning = _parse_uv_dependency_entry(
                        raw,
                        rel_path,
                        optional=True,
                        optional_extras=(str(extra_name),),
                    )
                    if dependency is not None:
                        dependencies.append(dependency)
                    if warning:
                        warnings.append(warning)

        dev_dependencies: list[LockedDependency] = []
        raw_dev_groups = package.get("dev-dependencies")
        if not isinstance(raw_dev_groups, dict):
            raw_dev_groups = metadata.get("requires-dev", {})
        if isinstance(raw_dev_groups, dict):
            for grp_name, grp_list in raw_dev_groups.items():
                if not isinstance(grp_list, list):
                    continue
                norm_grp = canonicalize_name(str(grp_name))
                for raw in grp_list:
                    dependency, warning = _parse_uv_dependency_entry(
                        raw,
                        rel_path,
                        optional=True,
                        dependency_group=norm_grp,
                    )
                    if dependency is not None:
                        dev_dependencies.append(dependency)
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
                dev_dependencies=tuple(dev_dependencies),
                is_virtual=is_virtual,
            )
        )
    return packages, hashes, warnings, top_requires_python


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


def _parse_setup_cfg_static(
    file_path: Path, repo_root: Path
) -> tuple[list[ParsedRequirement], dict[str, str], list[str], str, bool]:
    """Parse static setup.cfg [options] install_requires and [options.extras_require].

    Returns (reqs, hashes, warnings, requires_python, is_unsupported).
    """
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)], "", True

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(resolved, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError) as exc:
        return [], {}, [f"{rel_path}: failed to parse INI config ({exc})"], "", True

    has_dep_config = False
    unsupported = False
    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []
    requires_python = ""

    if parser.has_section("options"):
        if parser.has_option("options", "python_requires"):
            requires_python = parser.get("options", "python_requires").strip()
        if parser.has_option("options", "dependency_links") and parser.get("options", "dependency_links").strip():
            unsupported = True
            has_dep_config = True
        if parser.has_option("options", "install_requires"):
            raw_block = parser.get("options", "install_requires")
            lines = [ln.strip() for ln in raw_block.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            if lines:
                has_dep_config = True
            for raw_dep in lines:
                try:
                    parsed = Requirement(raw_dep)
                    reqs.append(
                        ParsedRequirement(
                            name=canonicalize_name(parsed.name),
                            specifier=str(parsed.specifier),
                            extras=tuple(sorted(parsed.extras)),
                            marker=str(parsed.marker) if parsed.marker else None,
                            source_file=rel_path,
                            raw_line=raw_dep,
                            url=parsed.url,
                        )
                    )
                except InvalidRequirement as exc:
                    warnings.append(f"{rel_path}: invalid install_requires entry '{raw_dep}' ({exc})")

    if parser.has_section("options.extras_require"):
        for grp_name, raw_block in parser.items("options.extras_require"):
            lines = [ln.strip() for ln in raw_block.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            if not lines:
                continue
            has_dep_config = True
            norm_grp = canonicalize_name(grp_name)
            for raw_dep in lines:
                try:
                    parsed = Requirement(raw_dep)
                    reqs.append(
                        ParsedRequirement(
                            name=canonicalize_name(parsed.name),
                            specifier=str(parsed.specifier),
                            extras=tuple(sorted(parsed.extras)),
                            marker=str(parsed.marker) if parsed.marker else None,
                            source_file=rel_path,
                            raw_line=f"[{grp_name}] {raw_dep}",
                            is_optional=True,
                            url=parsed.url,
                            dependency_group=norm_grp,
                        )
                    )
                except InvalidRequirement as exc:
                    warnings.append(f"{rel_path}: invalid extras_require entry '{raw_dep}' ({exc})")

    hashes = {rel_path: _sha256_file(resolved)} if has_dep_config else {}
    return reqs, hashes, warnings, requires_python, unsupported


def _parse_setup_py_static(
    file_path: Path, repo_root: Path, *, has_declarative_manifest: bool
) -> tuple[list[ParsedRequirement], dict[str, str], list[str], str, bool]:
    """Statically inspect setup.py with ast without executing repository code.

    Returns (reqs, hashes, warnings, requires_python, is_unsupported).
    """
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    if resolved.stat().st_size > MAX_MANIFEST_BYTES:
        return [], {}, [_oversized_manifest_warning(rel_path)], "", True

    try:
        tree = ast.parse(resolved.read_text(encoding="utf-8", errors="replace"), filename=str(resolved))
    except SyntaxError as exc:
        return [], {}, [f"{rel_path}: syntax error in setup.py ({exc})"], "", True

    # Collect top-level literal constants so simple variable references (e.g. REQUIRES = [...]) still resolve safely
    static_consts: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                static_consts[node.targets[0].id] = ast.literal_eval(node.value)
            except Exception:
                pass

    def _eval_static(expr: ast.AST) -> object:
        if isinstance(expr, ast.Name) and expr.id in static_consts:
            return static_consts[expr.id]
        return ast.literal_eval(expr)

    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []
    requires_python = ""
    found_setup_call = False
    has_dynamic_deps = False
    declared_any_dep_kw = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name != "setup":
                continue
            found_setup_call = True
            for kw in node.keywords:
                if kw.arg == "python_requires":
                    try:
                        val = _eval_static(kw.value)
                        if isinstance(val, str):
                            requires_python = val.strip()
                    except Exception:
                        pass
                elif kw.arg == "install_requires":
                    declared_any_dep_kw = True
                    try:
                        val = _eval_static(kw.value)
                        if not isinstance(val, (list, tuple)):
                            has_dynamic_deps = True
                            continue
                        for item in val:
                            if not isinstance(item, str):
                                has_dynamic_deps = True
                                continue
                            parsed = Requirement(item)
                            reqs.append(
                                ParsedRequirement(
                                    name=canonicalize_name(parsed.name),
                                    specifier=str(parsed.specifier),
                                    extras=tuple(sorted(parsed.extras)),
                                    marker=str(parsed.marker) if parsed.marker else None,
                                    source_file=rel_path,
                                    raw_line=item,
                                    url=parsed.url,
                                )
                            )
                    except Exception:
                        has_dynamic_deps = True
                elif kw.arg == "extras_require":
                    declared_any_dep_kw = True
                    try:
                        val = _eval_static(kw.value)
                        if not isinstance(val, dict):
                            has_dynamic_deps = True
                            continue
                        for grp_name, grp_items in val.items():
                            if not isinstance(grp_items, (list, tuple)):
                                has_dynamic_deps = True
                                continue
                            norm_grp = canonicalize_name(str(grp_name))
                            for item in grp_items:
                                if not isinstance(item, str):
                                    has_dynamic_deps = True
                                    continue
                                parsed = Requirement(item)
                                reqs.append(
                                    ParsedRequirement(
                                        name=canonicalize_name(parsed.name),
                                        specifier=str(parsed.specifier),
                                        extras=tuple(sorted(parsed.extras)),
                                        marker=str(parsed.marker) if parsed.marker else None,
                                        source_file=rel_path,
                                        raw_line=f"[{grp_name}] {item}",
                                        is_optional=True,
                                        url=parsed.url,
                                        dependency_group=norm_grp,
                                    )
                                )
                    except Exception:
                        has_dynamic_deps = True

    if has_dynamic_deps:
        return reqs, {rel_path: _sha256_file(resolved)}, warnings, requires_python, True
    if not declared_any_dep_kw and has_declarative_manifest:
        # Thin setuptools shim (e.g. `setup()` while dependencies live in pyproject.toml / setup.cfg)
        return [], {}, [], requires_python, False
    if found_setup_call and reqs:
        return reqs, {rel_path: _sha256_file(resolved)}, warnings, requires_python, False
    if found_setup_call and not declared_any_dep_kw and not has_declarative_manifest:
        # `setup(name=...)` with zero dependency keywords declared anywhere
        return [], {}, [], requires_python, False
    return [], {}, warnings, requires_python, True


def parse_repository_manifests(repo_root: Path) -> ManifestParseResult:
    """Discover and parse Python dependency manifests in a repository directory."""
    result = ManifestParseResult()
    seen_req_files: set[tuple[Path, bool]] = set()

    candidates = sorted(repo_root.glob("requirements*.txt"))
    req_dir = repo_root / "requirements"
    if req_dir.is_dir():
        candidates.extend(sorted(req_dir.glob("*.txt")))

    runtime_candidates: list[Path] = []
    dev_candidates: list[tuple[Path, str]] = []
    for req_file in candidates:
        grp = _infer_requirements_group(req_file, repo_root)
        if grp is None:
            runtime_candidates.append(req_file)
        else:
            dev_candidates.append((req_file, grp))

    for req_file in runtime_candidates:
        if (req_file.resolve(), False) in seen_req_files:
            continue
        reqs, hashes, warns = parse_requirements_txt(req_file, repo_root, seen_req_files)
        result.requirements.extend(reqs)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    for req_file, grp in dev_candidates:
        if (req_file.resolve(), False) in seen_req_files:
            continue
        reqs, hashes, warns = parse_requirements_txt(
            req_file,
            repo_root,
            seen_req_files,
            is_optional=True,
            dependency_group=grp,
        )
        result.requirements.extend(reqs)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        reqs, hashes, warns, req_py, def_groups = parse_pyproject_toml(pyproject, repo_root)
        result.requirements.extend(reqs)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)
        if req_py:
            result.requires_python = req_py
        result.default_dependency_groups.extend(def_groups)
        try:
            pdata = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
            pname = (pdata.get("project") or {}).get("name") or ((pdata.get("tool") or {}).get("poetry") or {}).get("name")
            if isinstance(pname, str) and pname.strip():
                result.project_name = canonicalize_name(pname)
        except Exception:
            pass

    setup_cfg_matches = _find_case_insensitive_files(repo_root, {"setup.cfg"})
    for _name, setup_cfg in setup_cfg_matches:
        cfg_reqs, cfg_hashes, cfg_warns, cfg_py, cfg_unsup = _parse_setup_cfg_static(setup_cfg, repo_root)
        result.requirements.extend(cfg_reqs)
        result.manifest_hashes.update(cfg_hashes)
        result.warnings.extend(cfg_warns)
        if cfg_py and not result.requires_python:
            result.requires_python = cfg_py
        if cfg_unsup:
            result.unsupported_manifests.append("setup.cfg")

    has_declarative = bool(pyproject.is_file() or any(h == "setup.cfg" for h in result.manifest_hashes))
    setup_py_matches = _find_case_insensitive_files(repo_root, {"setup.py"})
    for _name, setup_py in setup_py_matches:
        sp_reqs, sp_hashes, sp_warns, sp_py, sp_unsup = _parse_setup_py_static(
            setup_py, repo_root, has_declarative_manifest=has_declarative
        )
        result.requirements.extend(sp_reqs)
        result.manifest_hashes.update(sp_hashes)
        result.warnings.extend(sp_warns)
        if sp_py and not result.requires_python:
            result.requires_python = sp_py
        if sp_unsup:
            result.unsupported_manifests.append("setup.py")

    poetry_lock = repo_root / "poetry.lock"
    if poetry_lock.is_file():
        packages, hashes, warns = parse_poetry_lock(poetry_lock, repo_root)
        result.locked_packages.extend(packages)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)

    uv_lock = repo_root / "uv.lock"
    if uv_lock.is_file():
        packages, hashes, warns, uv_req_py = parse_uv_lock(uv_lock, repo_root)
        result.locked_packages.extend(packages)
        result.manifest_hashes.update(hashes)
        result.warnings.extend(warns)
        if uv_req_py and not result.requires_python:
            result.requires_python = uv_req_py
    if poetry_lock.is_file() and uv_lock.is_file():
        result.unsupported_manifests.append(
            "Both poetry.lock and uv.lock are present; select one authoritative lockfile"
        )

    unsupported_names = {
        "pipfile",
        "pipfile.lock",
        "environment.yml",
        "environment.yaml",
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
    }
    for name, _path in _find_case_insensitive_files(repo_root, unsupported_names):
        result.unsupported_manifests.append(name)

    if not result.manifest_hashes and not result.unsupported_manifests:
        result.unsupported_manifests.append("No supported Python dependency manifest found")

    return result
