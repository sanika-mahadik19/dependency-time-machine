from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from packaging.markers import Marker, default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from app.analyzers.manifest_parser import (
    LockedPackage,
    ParsedRequirement,
)
from app.analyzers.pypi_client import (
    PyPIClientError,
    fetch_pypi_project_metadata,
    fetch_pypi_release_metadata,
    warm_pypi_project_metadata,
)

logger = logging.getLogger(__name__)
MAX_RESOLVED_PACKAGES = 300
MAX_BACKTRACKS = 2_000
MAX_CANDIDATES_PER_PACKAGE = 20
_UNAVAILABLE_TARGET_MARKER_VARIABLES = {
    "platform_machine",
    "platform_release",
    "platform_version",
}
_MARKER_STRING_RE = re.compile(r"""(['"]).*?\1""")
_MARKER_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


@dataclass
class ResolvedPackage:
    """A selected package release and the origin of its version information."""

    name: str
    version: str | None
    requires_dist: list[str] = field(default_factory=list)
    is_direct: bool = False
    specifier: str = ""
    source: str = "pypi"
    extras: tuple[str, ...] = ()
    requires_python: str = ""


DependencyEdge = tuple[str | None, str, str]


@dataclass
class ResolutionResult:
    """Resolved package set plus explicit completeness and environment details."""

    success: bool
    packages: dict[str, ResolvedPackage] = field(default_factory=dict)
    edges: list[DependencyEdge] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    raw_stderr: str = ""
    unresolved_packages: list[str] = field(default_factory=list)
    failure_reasons: list[str] = field(default_factory=list)
    environment: dict[str, str] = field(default_factory=dict)
    edge_metadata: dict[DependencyEdge, dict[str, Any]] = field(default_factory=dict)
    optional_requirements: list[dict[str, Any]] = field(default_factory=list)
    dependency_groups: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class _Constraint:
    requirement: Requirement
    parent: str | None
    raw: str
    source_file: str = ""


def _environment(
    python_version: str,
    target_platform: str,
) -> dict[str, str]:
    try:
        version = Version(python_version)
    except InvalidVersion as exc:
        raise ValueError(f"Invalid target Python version: {python_version}") from exc

    release = list(version.release)
    while len(release) < 3:
        release.append(0)
    full_version = ".".join(str(part) for part in release[:3])
    environment = default_environment()
    environment.update(
        python_version=f"{release[0]}.{release[1]}",
        python_full_version=full_version,
        implementation_name="cpython",
        implementation_version=full_version,
        platform_python_implementation="CPython",
        extra="",
    )
    platform_values = {
        "linux": ("linux", "Linux", "posix"),
        "windows": ("win32", "Windows", "nt"),
        "macos": ("darwin", "Darwin", "posix"),
    }
    if target_platform not in platform_values:
        raise ValueError(f"Unsupported resolution platform: {target_platform}")
    environment["sys_platform"], environment["platform_system"], environment["os_name"] = (
        platform_values[target_platform]
    )
    return environment


def _marker_applies(marker: str | None, environment: dict[str, str], extra: str = "") -> bool:
    if not marker:
        return True
    parsed_marker = Marker(marker)
    expression = _MARKER_STRING_RE.sub("", marker)
    identifiers = set(_MARKER_IDENTIFIER_RE.findall(expression))
    unavailable = sorted(identifiers & _UNAVAILABLE_TARGET_MARKER_VARIABLES)
    if unavailable:
        joined = ", ".join(unavailable)
        raise ValueError(
            f"Marker uses target environment value(s) that are not configured: {joined}."
        )
    marker_environment = dict(environment)
    marker_environment["extra"] = extra
    return parsed_marker.evaluate(marker_environment)


def _record_edge_metadata(
    metadata: dict[DependencyEdge, dict[str, Any]],
    edge: DependencyEdge,
    extras: tuple[str, ...] | set[str],
    marker: str | None,
) -> None:
    current = metadata.get(edge)
    current_extras = set(current.get("extras", [])) if current else set()
    current_extras.update(extras)
    conditions = set(current.get("_marker_conditions", [])) if current else set()
    unconditional = bool(current and current.get("_unconditional"))
    if marker is None:
        unconditional = True
    else:
        conditions.add(marker)
    metadata[edge] = {
        "extras": sorted(current_extras),
        "environment_marker": (
            None
            if unconditional
            else " or ".join(f"({condition})" for condition in sorted(conditions))
        ),
        "_marker_conditions": sorted(conditions),
        "_unconditional": unconditional,
    }


def _to_requirement(parsed: ParsedRequirement) -> Requirement:
    extras = f"[{','.join(parsed.extras)}]" if parsed.extras else ""
    raw = (
        f"{parsed.name}{extras} @ {parsed.url}"
        if parsed.url
        else f"{parsed.name}{extras}{parsed.specifier}"
    )
    if parsed.marker:
        raw += f"; {parsed.marker}"
    return Requirement(raw)


def _pinned_version(requirement: Requirement) -> str | None:
    pins = [
        specifier.version
        for specifier in requirement.specifier
        if specifier.operator in {"==", "==="} and "*" not in specifier.version
    ]
    return pins[0] if pins and all(pin == pins[0] for pin in pins) else None


def _fallback_result(
    requirements: list[ParsedRequirement],
    *,
    environment: dict[str, str],
    conflicts: list[str],
    failures: list[str],
    unresolved: set[str],
) -> ResolutionResult:
    packages: dict[str, ResolvedPackage] = {}
    edges: list[DependencyEdge] = []
    for parsed in requirements:
        if parsed.is_optional or parsed.is_constraint:
            continue
        name = canonicalize_name(parsed.name)
        unresolved.add(name)
        try:
            requirement = _to_requirement(parsed)
            if not _marker_applies(parsed.marker, environment):
                unresolved.discard(name)
                continue
        except (InvalidRequirement, ValueError) as exc:
            failures.append(f"{parsed.source_file}: invalid requirement {parsed.raw_line!r}: {exc}")
            continue
        name = canonicalize_name(requirement.name)
        unresolved.add(name)
        if name not in packages:
            packages[name] = ResolvedPackage(
                name=name,
                version=_pinned_version(requirement),
                is_direct=True,
                specifier=str(requirement.specifier),
                source="manifest_only",
                extras=tuple(sorted(requirement.extras)),
            )
            edges.append((None, name, str(requirement.specifier)))
    return ResolutionResult(
        success=False,
        packages=packages,
        edges=edges,
        conflicts=list(dict.fromkeys(conflicts))[:20],
        raw_stderr="; ".join(failures[:20]),
        unresolved_packages=sorted(unresolved),
        failure_reasons=list(dict.fromkeys(failures))[:20],
        environment=environment,
    )


def _locked_metadata(package: LockedPackage) -> dict[str, Any]:
    requires_dist = []
    for dependency in package.dependencies:
        if dependency.optional and not dependency.optional_extras:
            continue
        extras = f"[{','.join(dependency.extras)}]" if dependency.extras else ""
        requirement = f"{dependency.name}{extras}{dependency.specifier}"
        if dependency.url:
            requirement = f"{dependency.name}{extras} @ {dependency.url}"
        markers = [dependency.marker] if dependency.marker else []
        if dependency.optional_extras:
            optional_markers = " or ".join(
                f'extra == "{extra}"' for extra in dependency.optional_extras
            )
            markers.append(f"({optional_markers})")
        if markers:
            requirement += f"; {' and '.join(f'({marker})' for marker in markers)}"
        requires_dist.append(requirement)
    return {
        "info": {
            "name": package.name,
            "version": package.version,
            "requires_dist": requires_dist,
            "requires_python": package.requires_python,
        }
    }


def _release_supports_python(requires_python: str, environment: dict[str, str]) -> bool:
    if not requires_python:
        return True
    try:
        return SpecifierSet(requires_python).contains(
            Version(environment["python_full_version"]),
            prereleases=True,
        )
    except (InvalidSpecifier, InvalidVersion):
        return False


def _resolution_markers_apply(
    package: LockedPackage,
    environment: dict[str, str],
) -> bool:
    if not package.resolution_markers:
        return True
    return any(
        _marker_applies(marker, environment)
        for marker in package.resolution_markers
    )


def _requires_dist(info: dict[str, Any]) -> list[str]:
    raw_dependencies = info.get("requires_dist")
    if raw_dependencies is None:
        return []
    if not isinstance(raw_dependencies, list) or any(
        not isinstance(requirement, str) for requirement in raw_dependencies
    ):
        raise ValueError("Package metadata has an invalid requires_dist list.")
    return raw_dependencies


def _candidate_versions(
    project_data: dict[str, Any],
    constraints: list[_Constraint],
    environment: dict[str, str],
) -> list[str]:
    releases = project_data.get("releases")
    if not isinstance(releases, dict):
        return []
    specifiers = [constraint.requirement.specifier for constraint in constraints]
    candidates: list[tuple[Version, str]] = []
    for raw_version, files in releases.items():
        try:
            version = Version(raw_version)
        except InvalidVersion:
            continue
        if not all(spec.contains(version, prereleases=None) for spec in specifiers):
            continue
        if not isinstance(files, list) or not files:
            continue
        eligible_files = [
            item
            for item in files
            if isinstance(item, dict)
            and not item.get("yanked", False)
            and _release_supports_python(str(item.get("requires_python") or ""), environment)
        ]
        if eligible_files:
            candidates.append((version, raw_version))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [raw for _, raw in candidates[:MAX_CANDIDATES_PER_PACKAGE]]


def resolve_requirements(
    requirements: list[ParsedRequirement],
    *,
    allow_network: bool = True,
    timeout_seconds: int = 90,
    python_version: str = "3.12",
    target_platform: str = "linux",
    locked_packages: list[LockedPackage] | None = None,
    project_requires_python: str = "",
) -> ResolutionResult:
    """Resolve Python requirements from lock metadata or PyPI JSON without running pip."""
    environment = _environment(python_version, target_platform)
    active_requirements: list[tuple[ParsedRequirement, Requirement]] = []
    optional_summary: list[dict[str, Any]] = []
    dependency_groups: dict[str, int] = {}
    conflicts: list[str] = []
    failures: list[str] = []
    unresolved: set[str] = set()
    constraints_by_name: dict[str, list[_Constraint]] = {}
    constraint_requirements: dict[str, list[_Constraint]] = {}
    direct_names: set[str] = set()
    edges: set[DependencyEdge] = set()
    edge_metadata: dict[DependencyEdge, dict[str, Any]] = {}
    request_timeout = max(0.1, min(float(timeout_seconds), 10.0))

    if project_requires_python and not _release_supports_python(project_requires_python, environment):
        failures.append(
            f"Target Python {environment['python_version']} is incompatible with "
            f"project requires-python {project_requires_python!r}."
        )

    for parsed in requirements:
        if parsed.is_optional:
            group = parsed.dependency_group or "optional"
            dependency_groups[group] = dependency_groups.get(group, 0) + 1
            optional_summary.append(
                {
                    "name": canonicalize_name(parsed.name),
                    "specifier": parsed.specifier,
                    "group": group,
                    "source_file": parsed.source_file,
                }
            )
            continue
        name = canonicalize_name(parsed.name)
        try:
            requirement = _to_requirement(parsed)
            if not _marker_applies(parsed.marker, environment):
                continue
        except (InvalidRequirement, ValueError) as exc:
            if not parsed.is_constraint:
                unresolved.add(name)
            failures.append(f"{parsed.source_file}: invalid requirement {parsed.raw_line!r}: {exc}")
            continue

        name = canonicalize_name(requirement.name)
        if requirement.url:
            unresolved.add(name)
            failures.append(
                f"{parsed.source_file}: direct URL dependency {requirement.name!r} "
                "cannot be resolved safely from package-index metadata."
            )
            continue
        constraint = _Constraint(
            requirement=requirement,
            parent=None if not parsed.is_constraint else "__constraint__",
            raw=parsed.raw_line or str(requirement),
            source_file=parsed.source_file,
        )
        if parsed.is_constraint:
            constraint_requirements.setdefault(name, []).append(constraint)
            continue
        active_requirements.append((parsed, requirement))
        direct_names.add(name)
        edge = (None, name, str(requirement.specifier))
        edges.add(edge)
        _record_edge_metadata(
            edge_metadata,
            edge,
            requirement.extras,
            parsed.marker,
        )

    if failures:
        fallback = _fallback_result(
            requirements,
            environment=environment,
            conflicts=conflicts,
            failures=failures,
            unresolved=unresolved,
        )
        fallback.optional_requirements = optional_summary
        fallback.dependency_groups = dependency_groups
        return fallback
    if not active_requirements and locked_packages and not optional_summary:
        return ResolutionResult(
            success=False,
            unresolved_packages=sorted(
                {canonicalize_name(package.name) for package in locked_packages}
            ),
            failure_reasons=[
                "A lockfile was found, but no supported direct requirements were parsed; "
                "dependency roots cannot be identified."
            ],
            environment=environment,
            optional_requirements=optional_summary,
            dependency_groups=dependency_groups,
        )
    if not active_requirements:
        return ResolutionResult(
            success=True,
            environment=environment,
            optional_requirements=optional_summary,
            dependency_groups=dependency_groups,
        )

    locked_by_name: dict[str, list[LockedPackage]] = {}
    for package in locked_packages or []:
        locked_by_name.setdefault(canonicalize_name(package.name), []).append(package)
    use_lockfile = bool(locked_packages)
    if not allow_network and not use_lockfile:
        offline_constraints: dict[str, list[Requirement]] = {}
        for _parsed, requirement in active_requirements:
            offline_constraints.setdefault(canonicalize_name(requirement.name), []).append(requirement)
        for name, items in constraint_requirements.items():
            offline_constraints.setdefault(name, []).extend(
                item.requirement for item in items
            )
        for name, items in offline_constraints.items():
            pins = {pin for item in items if (pin := _pinned_version(item)) is not None}
            if len(pins) > 1:
                conflicts.append(f"Conflicting exact version pins for {name}: {', '.join(sorted(pins))}.")
            for pin in pins:
                if not all(item.specifier.contains(pin, prereleases=True) for item in items):
                    conflicts.append(f"Pinned version {pin} for {name} violates another constraint.")
        fallback = _fallback_result(
            requirements,
            environment=environment,
            conflicts=conflicts,
            failures=["Offline resolution has no supported lockfile; transitive dependencies remain unresolved."],
            unresolved=set(direct_names),
        )
        fallback.optional_requirements = optional_summary
        fallback.dependency_groups = dependency_groups
        return fallback

    def add_constraint(
        constraint_map: dict[str, list[_Constraint]],
        constraint: _Constraint,
    ) -> bool:
        name = canonicalize_name(constraint.requirement.name)
        signature = (
            str(constraint.requirement),
            constraint.parent,
            constraint.source_file,
            constraint.raw,
        )
        existing = constraint_map.get(name, [])
        if any(
            (
                str(item.requirement),
                item.parent,
                item.source_file,
                item.raw,
            )
            == signature
            for item in existing
        ):
            return False
        constraint_map.setdefault(name, []).append(constraint)
        for global_constraint in constraint_requirements.get(name, []):
            global_signature = (
                str(global_constraint.requirement),
                global_constraint.parent,
                global_constraint.source_file,
                global_constraint.raw,
            )
            if not any(
                (
                    str(item.requirement),
                    item.parent,
                    item.source_file,
                    item.raw,
                )
                == global_signature
                for item in constraint_map[name]
            ):
                constraint_map[name].append(global_constraint)
        return True

    for parsed, requirement in active_requirements:
        add_constraint(
            constraints_by_name,
            _Constraint(
                requirement=requirement,
                parent=None,
                raw=parsed.raw_line or str(requirement),
                source_file=parsed.source_file,
            ),
        )

    def requested_extras(name: str, constraints: list[_Constraint]) -> set[str]:
        return {
            extra
            for constraint in constraints
            for extra in constraint.requirement.extras
        }

    def package_metadata(name: str, version: str) -> dict[str, Any]:
        if use_lockfile:
            locked = next(
                (
                    package
                    for package in locked_by_name.get(name, [])
                    if package.version == version
                    and _resolution_markers_apply(package, environment)
                ),
                None,
            )
            if locked is None:
                raise PyPIClientError(f"{name}=={version} is missing from the lockfile.")
            return _locked_metadata(locked)
        return fetch_pypi_release_metadata(name, version, timeout=request_timeout)

    def candidate_list(name: str, constraints: list[_Constraint]) -> list[str]:
        if use_lockfile:
            locked_versions = {
                package.version
                for package in locked_by_name.get(name, [])
                if all(
                    constraint.requirement.specifier.contains(
                        package.version,
                        prereleases=True,
                    )
                    for constraint in constraints
                )
                and _release_supports_python(package.requires_python, environment)
                and _resolution_markers_apply(package, environment)
            }
            if not locked_versions:
                conflicts.append(
                    f"No locked {name} version satisfies "
                    + ", ".join(
                        str(item.requirement.specifier) or "any version"
                        for item in constraints
                    )
                    + f" for Python {environment['python_version']}."
                )
            return sorted(
                locked_versions,
                key=lambda value: Version(value),
                reverse=True,
            )[:MAX_CANDIDATES_PER_PACKAGE]
        try:
            project = fetch_pypi_project_metadata(name, timeout=request_timeout)
        except PyPIClientError as exc:
            failures.append(f"Could not retrieve PyPI metadata for {name}: {exc}")
            return []
        if not isinstance(project, dict) or not isinstance(project.get("releases"), dict):
            failures.append(f"PyPI returned invalid release data for {name}.")
            return []
        candidates = _candidate_versions(project, constraints, environment)
        if not candidates:
            conflicts.append(
                f"No compatible {name} release satisfies "
                + ", ".join(str(item.requirement.specifier) or "any version" for item in constraints)
                + f" for Python {environment['python_version']} on {environment['sys_platform']}."
            )
        return candidates

    selected_sources: dict[str, str] = {}
    release_cache: dict[tuple[str, str], dict[str, Any]] = {}
    resolved_metadata: dict[str, dict[str, Any]] = {}
    backtracks = 0

    def search(
        constraints: dict[str, list[_Constraint]],
        selected: dict[str, str],
        expanded: dict[str, set[str]],
        current_edges: set[DependencyEdge],
        current_edge_metadata: dict[DependencyEdge, dict[str, Any]],
        sources: dict[str, str],
    ) -> tuple[
        dict[str, str],
        dict[str, set[str]],
        dict[str, list[_Constraint]],
        set[DependencyEdge],
        dict[DependencyEdge, dict[str, Any]],
        dict[str, str],
    ] | None:
        nonlocal backtracks
        if len(constraints) > MAX_RESOLVED_PACKAGES or backtracks > MAX_BACKTRACKS:
            failures.append("Resolution exceeded the configured package or backtracking limit.")
            return None

        for name, version in selected.items():
            if not all(
                item.requirement.specifier.contains(version, prereleases=True)
                for item in constraints.get(name, [])
            ):
                conflict = f"Selected {name}=={version} violates a dependency constraint."
                if conflict not in conflicts:
                    conflicts.append(conflict)
                return None

        for name, version in list(selected.items()):
            extras = requested_extras(name, constraints.get(name, []))
            if use_lockfile and extras:
                locked = next(
                    (
                        package
                        for package in locked_by_name.get(name, [])
                        if package.version == version
                        and _resolution_markers_apply(package, environment)
                    ),
                    None,
                )
                if locked and any(
                    dependency.optional and not dependency.optional_extras
                    for dependency in locked.dependencies
                ):
                    unresolved.add(name)
                    failures.append(
                        f"Optional dependencies for {name}=={version} cannot be mapped "
                        "to the requested extras from this lockfile."
                    )
                    return None
            contexts = {""} | extras
            processed = expanded.get(name, set())
            pending_contexts = contexts - processed
            if not pending_contexts:
                continue
            metadata = resolved_metadata.get(name)
            if metadata is None:
                try:
                    metadata = package_metadata(name, version)
                except PyPIClientError as exc:
                    failures.append(f"Could not read metadata for {name}=={version}: {exc}")
                    return None
                resolved_metadata[name] = metadata
            info = metadata.get("info")
            if not isinstance(info, dict) or "requires_dist" not in info:
                failures.append(f"Metadata for {name}=={version} has no dependency list.")
                return None

            next_constraints = {key: list(value) for key, value in constraints.items()}
            next_expanded = {key: set(value) for key, value in expanded.items()}
            next_expanded.setdefault(name, set()).update(pending_contexts)
            next_edges = set(current_edges)
            next_edge_metadata = dict(current_edge_metadata)
            try:
                raw_dependencies = _requires_dist(info)
                for raw_dependency in raw_dependencies:
                    dependency = Requirement(str(raw_dependency))
                    child = canonicalize_name(dependency.name)
                    for extra in pending_contexts:
                        try:
                            if dependency.marker and not _marker_applies(
                                str(dependency.marker),
                                environment,
                                extra,
                            ):
                                continue
                        except ValueError:
                            unresolved.add(child)
                            raise
                        if dependency.url:
                            unresolved.add(child)
                            failures.append(
                                f"{name}=={version} declares an unsupported direct URL "
                                f"dependency for {child}."
                            )
                            return None
                        child_constraint = _Constraint(
                            requirement=dependency,
                            parent=name,
                            raw=str(raw_dependency),
                        )
                        if add_constraint(next_constraints, child_constraint):
                            unresolved.add(child)
                        edge = (name, child, str(dependency.specifier))
                        next_edges.add(edge)
                        _record_edge_metadata(
                            next_edge_metadata,
                            edge,
                            dependency.extras,
                            str(dependency.marker) if dependency.marker else None,
                        )
            except (InvalidRequirement, ValueError) as exc:
                failures.append(f"Invalid dependency metadata for {name}=={version}: {exc}")
                return None
            if not use_lockfile and allow_network:
                newly_added_children = [
                    cname for cname in next_constraints if cname not in constraints
                ]
                if len(newly_added_children) > 1:
                    warm_pypi_project_metadata(
                        newly_added_children,
                        timeout=request_timeout,
                    )
            return search(
                next_constraints,
                dict(selected),
                next_expanded,
                next_edges,
                next_edge_metadata,
                dict(sources),
            )

        unresolved_names = sorted(set(constraints) - set(selected))
        if not unresolved_names:
            return selected, expanded, constraints, current_edges, current_edge_metadata, sources

        name = unresolved_names[0]
        unresolved.add(name)
        options = candidate_list(name, constraints[name])
        if not options:
            if use_lockfile and not locked_by_name.get(name):
                failures.append(f"{name} is required but missing from the lockfile.")
            return None

        for version in options:
            backtracks += 1
            try:
                metadata = package_metadata(name, version)
            except PyPIClientError as exc:
                failures.append(f"Could not read metadata for {name}=={version}: {exc}")
                continue
            info = metadata.get("info")
            if not isinstance(info, dict):
                failures.append(f"Invalid release metadata for {name}=={version}.")
                continue
            actual_version = str(info.get("version") or "")
            actual_name = canonicalize_name(str(info.get("name") or ""))
            if actual_version != version or actual_name != name:
                failures.append(f"PyPI release metadata did not match {name}=={version}.")
                continue
            requires_python = str(info.get("requires_python") or "")
            if not _release_supports_python(requires_python, environment):
                continue
            if "requires_dist" not in info:
                failures.append(f"Metadata for {name}=={version} has no dependency list.")
                continue
            try:
                _requires_dist(info)
            except ValueError as exc:
                failures.append(f"Invalid release metadata for {name}=={version}: {exc}")
                continue

            release_cache[(name, version)] = metadata
            resolved_metadata[name] = metadata
            next_selected = dict(selected)
            next_selected[name] = version
            next_sources = dict(sources)
            next_sources[name] = (
                next(
                    (
                        package.source
                        for package in locked_by_name.get(name, [])
                        if package.version == version
                        and _resolution_markers_apply(package, environment)
                    ),
                    "lockfile",
                )
                if use_lockfile
                else "pypi"
            )
            result = search(
                {key: list(value) for key, value in constraints.items()},
                next_selected,
                {key: set(value) for key, value in expanded.items()},
                set(current_edges),
                dict(current_edge_metadata),
                next_sources,
            )
            if result is not None:
                return result
            resolved_metadata.pop(name, None)

        backtracks += 1
        return None

    if not use_lockfile and allow_network and len(constraints_by_name) > 1:
        warm_pypi_project_metadata(constraints_by_name.keys(), timeout=request_timeout)

    solved = search(
        {key: list(value) for key, value in constraints_by_name.items()},
        {},
        {},
        set(edges),
        dict(edge_metadata),
        selected_sources,
    )
    if solved is None:
        fallback = _fallback_result(
            requirements,
            environment=environment,
            conflicts=conflicts,
            failures=failures or ["No complete compatible dependency solution was found."],
            unresolved=unresolved | set(constraints_by_name),
        )
        fallback.optional_requirements = optional_summary
        fallback.dependency_groups = dependency_groups
        return fallback

    selected, _, resolved_constraints, resolved_edges, resolved_edge_metadata, sources = solved
    packages: dict[str, ResolvedPackage] = {}
    for name, version in selected.items():
        metadata = resolved_metadata.get(name) or release_cache.get((name, version), {})
        info = metadata.get("info", {})
        requirements_for_name = resolved_constraints.get(name, [])
        specifiers = sorted(
            {
                str(item.requirement.specifier)
                for item in requirements_for_name
                if item.parent is None or item.parent != "__constraint__"
            }
        )
        packages[name] = ResolvedPackage(
            name=name,
            version=version,
            requires_dist=_requires_dist(info),
            is_direct=name in direct_names,
            specifier=", ".join(item for item in specifiers if item),
            source=sources.get(name, "pypi"),
            extras=tuple(sorted(requested_extras(name, requirements_for_name))),
            requires_python=str(info.get("requires_python") or ""),
        )

    edge_metadata = {
        edge: {
            "extras": value["extras"],
            "environment_marker": value["environment_marker"],
        }
        for edge, value in resolved_edge_metadata.items()
    }
    return ResolutionResult(
        success=True,
        packages=packages,
        edges=sorted(resolved_edges, key=lambda edge: (edge[0] or "", edge[1], edge[2])),
        conflicts=[],
        unresolved_packages=[],
        failure_reasons=[],
        environment=environment,
        edge_metadata=edge_metadata,
        optional_requirements=optional_summary,
        dependency_groups=dependency_groups,
    )


def resolve_dependency_groups(
    requirements: list[ParsedRequirement],
    *,
    runtime_packages: set[str] | None = None,
    project_name: str = "",
    allow_network: bool = True,
    python_version: str = "3.12",
    target_platform: str = "linux",
    locked_packages: list[LockedPackage] | None = None,
) -> dict[str, Any]:
    """Resolve optional & development dependency groups separately from mandatory runtime dependencies."""
    self_name = canonicalize_name(project_name) if project_name else ""
    optional_reqs = [
        r
        for r in requirements
        if r.is_optional and (not self_name or canonicalize_name(r.name) != self_name)
    ]
    if not optional_reqs:
        return {"nodes": [], "edges": [], "groups": {}, "unresolved": []}

    group_by_pkg: dict[str, str] = {}
    pseudo_runtime: list[ParsedRequirement] = []
    for req in optional_reqs:
        norm = canonicalize_name(req.name)
        if req.dependency_group and norm not in group_by_pkg:
            group_by_pkg[norm] = req.dependency_group
        pseudo_runtime.append(
            ParsedRequirement(
                name=req.name,
                specifier=req.specifier,
                extras=req.extras,
                marker=req.marker,
                source_file=req.source_file,
                raw_line=req.raw_line,
                is_optional=False,
                is_constraint=False,
                url=req.url,
                dependency_group=req.dependency_group,
            )
        )

    res = resolve_requirements(
        pseudo_runtime,
        allow_network=allow_network,
        python_version=python_version,
        target_platform=target_platform,
        locked_packages=locked_packages,
    )
    if not res.packages:
        return {
            "nodes": [],
            "edges": [],
            "groups": res.dependency_groups,
            "unresolved": res.unresolved_packages,
            "failure_reasons": res.failure_reasons,
        }

    from app.analyzers.graph_builder import build_dependency_graph

    gd = build_dependency_graph(res)
    runtime_set = runtime_packages or set()
    nodes = []
    for pkg_name, pkg in sorted(res.packages.items()):
        nodes.append(
            {
                "id": f"grp:{pkg_name}",
                "name": pkg_name,
                "ecosystem": "pypi",
                "specifier": pkg.specifier,
                "resolved_version": pkg.version,
                "is_direct": pkg.is_direct,
                "depth": gd.depths.get(pkg_name, 1 if pkg.is_direct else 2),
                "source": pkg.source,
                "dependency_scope": "development" if pkg_name not in runtime_set else "shared_group",
                "dependency_group": group_by_pkg.get(pkg_name, "optional"),
                "vulnerability_count": 0,
                "latest_version": None,
                "is_outdated": False,
                "pypi_metadata": {},
            }
        )
    edges = []
    for idx, (parent, child, expr) in enumerate(res.edges):
        edges.append(
            {
                "id": f"grpedge:{idx}:{parent or 'root'}->{child}",
                "parent_node_id": f"grp:{parent}" if parent else None,
                "child_node_id": f"grp:{child}",
                "parent_name": parent,
                "child_name": child,
                "constraint_expr": expr,
                "edge_type": "group_direct" if parent is None else "group_transitive",
                "extras": [],
                "environment_marker": None,
            }
        )
    return {
        "nodes": nodes,
        "edges": edges,
        "groups": {r.dependency_group or "optional": 0 for r in optional_reqs},
        "resolution_success": res.success,
        "unresolved": res.unresolved_packages,
        "failure_reasons": res.failure_reasons,
    }


def parse_pip_report_json(
    report_payload: dict[str, Any],
    direct_reqs: list[ParsedRequirement],
) -> ResolutionResult:
    """Parse a saved pip report for compatibility with earlier fixtures and callers."""
    packages: dict[str, ResolvedPackage] = {}
    edges: set[DependencyEdge] = set()
    direct_map: dict[str, Requirement] = {}
    environment = _environment("3.12", "linux")
    unresolved: set[str] = set()
    failures: list[str] = []
    for parsed in direct_reqs:
        if parsed.is_optional or parsed.is_constraint:
            continue
        name = canonicalize_name(parsed.name)
        try:
            requirement = _to_requirement(parsed)
            if not _marker_applies(parsed.marker, environment):
                continue
        except (InvalidRequirement, ValueError) as exc:
            unresolved.add(name)
            failures.append(f"Could not evaluate direct requirement {parsed.raw_line!r}: {exc}")
            continue
        name = canonicalize_name(requirement.name)
        if requirement.url:
            unresolved.add(name)
            failures.append(f"Direct URL dependency {requirement.name!r} is unsupported.")
            continue
        direct_map[name] = requirement
        edges.add((None, name, str(requirement.specifier)))

    install = report_payload.get("install", [])
    if not isinstance(install, list):
        failures.append("pip report has an invalid install list.")
        install = []
    for item in install:
        if not isinstance(item, dict):
            failures.append("pip report contains an invalid install entry.")
            continue
        metadata = item.get("metadata", {})
        if not isinstance(metadata, dict):
            failures.append("pip report contains invalid package metadata.")
            continue
        raw_name = metadata.get("name")
        raw_version = metadata.get("version")
        if not isinstance(raw_name, str) or not raw_name or not isinstance(raw_version, str) or not raw_version:
            failures.append("pip report package metadata is missing a name or version.")
            continue
        name = canonicalize_name(raw_name)
        try:
            Version(raw_version)
        except InvalidVersion:
            unresolved.add(name)
            failures.append(f"pip report contains an invalid version for {name}.")
            continue
        if "requires_dist" not in metadata:
            unresolved.add(name)
            failures.append(f"pip report omitted the dependency list for {name}.")
            requirements_dist = []
        else:
            try:
                requirements_dist = _requires_dist(metadata)
            except ValueError as exc:
                unresolved.add(name)
                failures.append(f"Invalid pip report metadata for {name}: {exc}")
                requirements_dist = []
        packages[name] = ResolvedPackage(
            name=name,
            version=str(raw_version),
            requires_dist=requirements_dist,
            is_direct=name in direct_map,
            specifier=str(direct_map[name].specifier) if name in direct_map else "",
            source="pypi",
        )

    missing_direct = set(direct_map) - set(packages)
    conflicts: list[str] = []
    for name in sorted(missing_direct):
        conflicts.append(f"pip report omitted direct dependency {name}.")
        unresolved.add(name)
    for name, requirement in direct_map.items():
        package = packages.get(name)
        if package is None or package.version is None:
            continue
        if not all(
            specifier.contains(package.version, prereleases=True)
            for specifier in (requirement.specifier,)
        ):
            conflicts.append(
                f"pip report selected {name}=={package.version}, outside direct constraint "
                f"{requirement.specifier}."
            )
            unresolved.add(name)
    for parent, package in packages.items():
        for raw_dependency in package.requires_dist:
            try:
                dependency = Requirement(raw_dependency)
                if dependency.marker and not _marker_applies(str(dependency.marker), environment):
                    continue
            except (InvalidRequirement, ValueError) as exc:
                unresolved.add(parent)
                failures.append(f"Invalid dependency metadata for {parent}: {exc}")
                continue
            child = canonicalize_name(dependency.name)
            if dependency.url:
                unresolved.add(child)
                failures.append(f"{parent} declares an unsupported direct URL dependency for {child}.")
                continue
            child_package = packages.get(child)
            if child_package is None:
                unresolved.add(child)
                failures.append(f"pip report omitted transitive dependency {child} required by {parent}.")
                continue
            if child_package.version is None or not all(
                specifier.contains(child_package.version, prereleases=True)
                for specifier in (dependency.specifier,)
            ):
                unresolved.add(child)
                conflicts.append(
                    f"pip report version for {child} violates the constraint from {parent}."
                )
                continue
            edges.add((parent, child, str(dependency.specifier)))
    return ResolutionResult(
        success=not unresolved and not failures and not conflicts,
        packages=packages,
        edges=sorted(edges, key=lambda edge: (edge[0] or "", edge[1], edge[2])),
        conflicts=conflicts,
        unresolved_packages=sorted(unresolved),
        failure_reasons=list(dict.fromkeys(failures + conflicts)),
        environment=environment,
    )
