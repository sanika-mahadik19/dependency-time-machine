from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

_REQ_INCLUDE_RE = re.compile(r"^(?:-r|--requirement)\s+(.+)$")
_CONSTRAINTS_RE = re.compile(r"^(?:-c|--constraint)\s+(.+)$")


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


@dataclass
class ManifestParseResult:
    """All parsed requirements and manifest SHA256 hashes for a snapshot."""

    requirements: list[ParsedRequirement] = field(default_factory=list)
    manifest_hashes: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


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
        )
    return None


def _poetry_caret_to_pep440(spec: str) -> str:
    """Convert simple Poetry ^ / ~ constraints to PEP 440 specifiers when possible."""
    s = spec.strip()
    if not s or s == "*":
        return ""
    if s.startswith("^"):
        raw = s[1:].strip()
        parts = [int(p) for p in raw.split(".") if p.isdigit()]
        if not parts:
            return ""
        if parts[0] > 0:
            upper = f"{parts[0] + 1}.0.0"
        elif len(parts) >= 2 and parts[1] > 0:
            upper = f"0.{parts[1] + 1}.0"
        elif len(parts) >= 3:
            upper = f"0.0.{parts[2] + 1}"
        else:
            upper = "1.0.0"
        return f">={raw},<{upper}"
    if s.startswith("~"):
        raw = s[1:].strip()
        parts = [int(p) for p in raw.split(".") if p.isdigit()]
        if len(parts) >= 2:
            upper = f"{parts[0]}.{parts[1] + 1}.0"
            return f">={raw},<{upper}"
        if len(parts) == 1:
            return f">={raw},<{parts[0] + 1}.0.0"
    if re.match(r"^\d", s):
        return f"=={s}"
    return s


def parse_requirements_txt(
    file_path: Path,
    repo_root: Path,
    visited: set[Path] | None = None,
) -> tuple[list[ParsedRequirement], dict[str, str], list[str]]:
    """Parse a requirements.txt file recursively while guarding against path traversal."""
    visited = visited if visited is not None else set()
    resolved = file_path.resolve()
    root_resolved = repo_root.resolve()
    try:
        rel_path = resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        return [], {}, [f"Blocked requirements include outside repo root: {file_path}"]

    if resolved in visited or not resolved.is_file():
        return [], {}, []
    visited.add(resolved)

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
        if inc_match:
            target = (resolved.parent / inc_match.group(1).strip()).resolve()
            sub_reqs, sub_hashes, sub_warn = parse_requirements_txt(target, root_resolved, visited)
            reqs.extend(sub_reqs)
            hashes.update(sub_hashes)
            warnings.extend(sub_warn)
            continue
        if _CONSTRAINTS_RE.match(clean) or clean.startswith(("-", "--")):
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
            )
        )

    return reqs, hashes, warnings


def parse_pyproject_toml(file_path: Path, repo_root: Path) -> tuple[list[ParsedRequirement], dict[str, str], list[str]]:
    """Parse PEP 621 and Poetry dependencies from pyproject.toml."""
    resolved = file_path.resolve()
    rel_path = resolved.relative_to(repo_root.resolve()).as_posix()
    hashes = {rel_path: _sha256_file(resolved)}
    reqs: list[ParsedRequirement] = []
    warnings: list[str] = []

    data = tomllib.loads(resolved.read_text(encoding="utf-8", errors="replace"))

    project = data.get("project", {})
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
                    )
                )
            except InvalidRequirement as exc:
                warnings.append(f"{rel_path}: invalid optional dep '{raw_dep}' ({exc})")

    poetry = data.get("tool", {}).get("poetry", {})
    for name, spec in poetry.get("dependencies", {}).items():
        item = _parse_poetry_spec(name, spec, rel_path)
        if item is not None:
            reqs.append(item)

    for group_data in poetry.get("group", {}).values():
        for name, spec in group_data.get("dependencies", {}).items():
            item = _parse_poetry_spec(name, spec, rel_path, is_optional=True)
            if item is not None:
                reqs.append(item)

    return reqs, hashes, warnings


def parse_repository_manifests(repo_root: Path) -> ManifestParseResult:
    """Discover and parse Python dependency manifests in a repository directory."""
    result = ManifestParseResult()
    seen_req_files: set[Path] = set()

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

    return result
