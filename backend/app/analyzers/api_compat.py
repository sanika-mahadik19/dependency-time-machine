from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

CURATED_PATH = Path(__file__).parent / "data" / "curated_api_changes.json"


@dataclass(frozen=True)
class CuratedApiChange:
    package_name: str
    symbol_path: str
    change_type: str
    introduced_in_version: str
    removed_in_version: str | None
    replacement_symbol: str | None
    details: str
    source_url: str | None = None


def load_curated_api_changes(path: Path = CURATED_PATH) -> list[CuratedApiChange]:
    """Load the versioned curated breaking API change catalog."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        CuratedApiChange(
            package_name=canonicalize_name(item["package_name"]),
            symbol_path=item["symbol_path"],
            change_type=item["change_type"],
            introduced_in_version=item["introduced_in_version"],
            removed_in_version=item.get("removed_in_version"),
            replacement_symbol=item.get("replacement_symbol"),
            details=item.get("details", ""),
            source_url=item.get("source_url"),
        )
        for item in raw
    ]


def _version_in_upgrade_window(
    change_version: str,
    from_version: str | None,
    to_version: str | None,
) -> bool:
    if not to_version:
        return False
    try:
        cv = Version(change_version)
        tv = Version(to_version)
        if cv > tv:
            return False
        if from_version:
            fv = Version(from_version)
            return fv < cv <= tv
        return cv <= tv
    except InvalidVersion:
        return False


def match_api_changes(
    usages: list[dict],
    package_name: str,
    from_version: str | None,
    to_version: str | None,
    catalog: list[CuratedApiChange] | None = None,
) -> list[dict]:
    """Match repository `ApiUsage` records against breaking API changes in `(from, to]`."""
    norm_pkg = canonicalize_name(package_name)
    changes = catalog if catalog is not None else load_curated_api_changes()
    applicable = [
        c
        for c in changes
        if c.package_name == norm_pkg
        and _version_in_upgrade_window(c.introduced_in_version, from_version, to_version)
    ]

    matches: list[dict] = []
    for usage in usages:
        if canonicalize_name(str(usage.get("package_name", ""))) != norm_pkg:
            continue
        sym = str(usage.get("symbol_path", ""))
        for change in applicable:
            if sym == change.symbol_path or sym.startswith(change.symbol_path + "."):
                matches.append(
                    {
                        "usage": usage,
                        "change": change,
                    }
                )
    return matches
