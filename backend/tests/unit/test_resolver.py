from __future__ import annotations

from typing import Any

import app.analyzers.resolver as resolver_module
from app.analyzers.manifest_parser import LockedDependency, LockedPackage, ParsedRequirement
from app.analyzers.resolver import parse_pip_report_json, resolve_requirements


def test_parse_pip_report_json() -> None:
    direct = [
        ParsedRequirement(name="requests", specifier="==2.31.0"),
    ]
    report = {
        "install": [
            {
                "metadata": {
                    "name": "requests",
                    "version": "2.31.0",
                    "requires_dist": ["urllib3 (<3,>=1.21.1)", "certifi (>=2017.4.17)"],
                }
            },
            {
                "metadata": {
                    "name": "urllib3",
                    "version": "2.2.1",
                    "requires_dist": [],
                }
            },
            {
                "metadata": {
                    "name": "certifi",
                    "version": "2024.7.4",
                    "requires_dist": [],
                }
            },
        ]
    }
    res = parse_pip_report_json(report, direct)
    assert res.success is True
    assert res.packages["requests"].is_direct is True
    assert res.packages["urllib3"].is_direct is False
    assert ("requests", "urllib3", "<3,>=1.21.1") in res.edges
    assert (None, "requests", "==2.31.0") in res.edges


def test_pip_report_cannot_claim_success_with_missing_transitive_package() -> None:
    result = parse_pip_report_json(
        {
            "install": [
                {
                    "metadata": {
                        "name": "root",
                        "version": "1.0",
                        "requires_dist": ["missing-child>=2"],
                    }
                }
            ]
        },
        [ParsedRequirement(name="root", specifier="==1.0")],
    )

    assert result.success is False
    assert result.unresolved_packages == ["missing-child"]
    assert result.failure_reasons


def test_offline_direct_fallback() -> None:
    reqs = [ParsedRequirement(name="pydantic", specifier="==1.10.15")]
    res = resolve_requirements(reqs, allow_network=False)
    assert res.success is False
    assert res.packages["pydantic"].version == "1.10.15"
    assert res.packages["pydantic"].source == "manifest_only"
    assert res.unresolved_packages == ["pydantic"]
    assert res.failure_reasons


def test_offline_resolver_reports_conflicting_exact_pins() -> None:
    result = resolve_requirements(
        [
            ParsedRequirement(name="shared", specifier="==1.0"),
            ParsedRequirement(name="shared", specifier="==2.0"),
        ],
        allow_network=False,
    )

    assert result.success is False
    assert any("Conflicting exact version pins" in conflict for conflict in result.conflicts)


def _mock_pypi(
    monkeypatch,
    releases: dict[str, dict[str, Any]],
) -> None:
    project_data = {
        name: {
            "releases": {
                version: [{"yanked": False, "requires_python": ""}]
                for version in metadata
            }
        }
        for name, metadata in releases.items()
    }

    def fetch_project(name: str, **kwargs):
        return project_data[name]

    def fetch_release(name: str, version: str, **kwargs):
        return releases[name][version]

    monkeypatch.setattr(resolver_module, "fetch_pypi_project_metadata", fetch_project)
    monkeypatch.setattr(resolver_module, "fetch_pypi_release_metadata", fetch_release)


def test_online_resolver_builds_transitive_graph_and_applies_markers(
    monkeypatch,
) -> None:
    releases = {
        "root": {
            "1.0": {
                "info": {
                    "name": "root",
                    "version": "1.0",
                    "requires_python": ">=3.10",
                    "requires_dist": [
                        "child>=1,<3; python_version < '3.13'",
                        "linux-only==1.0; sys_platform == 'linux'",
                        "old-python==1.0; python_version < '3.12'",
                        "windows-only==1.0; sys_platform == 'win32'",
                    ],
                }
            }
        },
        "child": {
            "2.0": {
                "info": {
                    "name": "child",
                    "version": "2.0",
                    "requires_python": "",
                    "requires_dist": [],
                }
            },
            "1.0": {
                "info": {
                    "name": "child",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": [],
                }
            },
        },
        "linux-only": {
            "1.0": {
                "info": {
                    "name": "linux-only",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": [],
                }
            }
        },
    }
    _mock_pypi(monkeypatch, releases)

    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="==1.0")],
        python_version="3.12",
        target_platform="linux",
    )

    assert result.success is True, result.failure_reasons
    assert result.packages["root"].is_direct is True
    assert result.packages["child"].is_direct is False
    assert result.packages["child"].version == "2.0"
    assert set(result.packages) == {"root", "child", "linux-only"}
    assert ("root", "child", "<3,>=1") in result.edges
    assert result.environment["python_version"] == "3.12"
    assert result.environment["sys_platform"] == "linux"


def test_online_resolver_reports_incompatible_transitive_constraints(monkeypatch) -> None:
    releases = {
        "first": {
            "1.0": {
                "info": {
                    "name": "first",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": ["shared<2"],
                }
            }
        },
        "second": {
            "1.0": {
                "info": {
                    "name": "second",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": ["shared>=2"],
                }
            }
        },
        "shared": {
            version: {
                "info": {
                    "name": "shared",
                    "version": version,
                    "requires_python": "",
                    "requires_dist": [],
                }
            }
            for version in ("1.0", "2.0")
        },
    }
    _mock_pypi(monkeypatch, releases)

    result = resolve_requirements(
        [
            ParsedRequirement(name="first", specifier="==1.0"),
            ParsedRequirement(name="second", specifier="==1.0"),
        ]
    )

    assert result.success is False
    assert "shared" in result.unresolved_packages
    assert any("No compatible shared release" in conflict for conflict in result.conflicts)
    assert result.packages["first"].source == "manifest_only"


def test_online_resolver_backtracks_to_a_compatible_transitive_solution(
    monkeypatch,
) -> None:
    releases = {
        "alpha": {
            "2.0": {
                "info": {
                    "name": "alpha",
                    "version": "2.0",
                    "requires_python": "",
                    "requires_dist": ["shared<2"],
                }
            },
            "1.0": {
                "info": {
                    "name": "alpha",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": ["shared>=2"],
                }
            },
        },
        "beta": {
            "1.0": {
                "info": {
                    "name": "beta",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": ["shared>=2"],
                }
            }
        },
        "shared": {
            version: {
                "info": {
                    "name": "shared",
                    "version": version,
                    "requires_python": "",
                    "requires_dist": [],
                }
            }
            for version in ("1.0", "2.0")
        },
    }
    _mock_pypi(monkeypatch, releases)

    result = resolve_requirements(
        [
            ParsedRequirement(name="alpha", specifier=""),
            ParsedRequirement(name="beta", specifier=""),
        ]
    )

    assert result.success is True
    assert result.packages["alpha"].version == "1.0"
    assert result.packages["shared"].version == "2.0"
    assert {edge[1] for edge in result.edges} == {"alpha", "beta", "shared"}
    assert result.conflicts == []
    assert result.unresolved_packages == []
    assert result.failure_reasons == []


def test_online_resolver_merges_duplicate_edges_for_requested_extras(
    monkeypatch,
) -> None:
    releases = {
        "root": {
            "1.0": {
                "info": {
                    "name": "root",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": [
                        "child[first]>=1; extra == 'first'",
                        "child[second]>=1; extra == 'second'",
                    ],
                }
            }
        },
        "child": {
            "1.0": {
                "info": {
                    "name": "child",
                    "version": "1.0",
                    "requires_python": "",
                    "requires_dist": [],
                }
            }
        },
    }
    _mock_pypi(monkeypatch, releases)

    result = resolve_requirements(
        [
            ParsedRequirement(
                name="root",
                specifier="==1.0",
                extras=("first", "second"),
            )
        ]
    )

    edge = ("root", "child", ">=1")
    assert result.success is True
    assert result.edges.count(edge) == 1
    assert result.edge_metadata[edge]["extras"] == ["first", "second"]
    assert result.edge_metadata[edge]["environment_marker"] == (
        '(extra == "first") or (extra == "second")'
    )
    assert result.packages["child"].extras == ("first", "second")


def test_marker_using_host_machine_is_not_claimed_as_target_resolution() -> None:
    result = resolve_requirements(
        [
            ParsedRequirement(
                name="root",
                specifier="==1.0",
                marker="platform_machine == 'x86_64'",
            )
        ],
        allow_network=False,
        target_platform="linux",
    )

    assert result.success is False
    assert result.unresolved_packages == ["root"]
    assert any("platform_machine" in reason for reason in result.failure_reasons)


def test_transitive_direct_url_is_reported_as_unresolved(monkeypatch) -> None:
    _mock_pypi(
        monkeypatch,
        {
            "root": {
                "1.0": {
                    "info": {
                        "name": "root",
                        "version": "1.0",
                        "requires_python": "",
                        "requires_dist": [
                            "private-pkg @ https://example.invalid/private.whl"
                        ],
                    }
                }
            }
        },
    )

    result = resolve_requirements([ParsedRequirement(name="root", specifier="==1.0")])

    assert result.success is False
    assert set(result.unresolved_packages) == {"private-pkg", "root"}
    assert any("direct URL" in reason for reason in result.failure_reasons)


def test_inactive_transitive_direct_url_does_not_fail_target_resolution(monkeypatch) -> None:
    _mock_pypi(
        monkeypatch,
        {
            "root": {
                "1.0": {
                    "info": {
                        "name": "root",
                        "version": "1.0",
                        "requires_python": "",
                        "requires_dist": [
                            "private-pkg @ https://example.invalid/private.whl ; "
                            "sys_platform == 'win32'"
                        ],
                    }
                }
            }
        },
    )

    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="==1.0")],
        target_platform="linux",
    )

    assert result.success is True, result.failure_reasons
    assert result.unresolved_packages == []
    assert "private-pkg" not in result.packages


def test_lockfile_without_manifest_roots_is_incomplete() -> None:
    result = resolve_requirements(
        [],
        allow_network=False,
        locked_packages=[LockedPackage(name="root", version="1.0")],
    )

    assert result.success is False
    assert result.unresolved_packages == ["root"]
    assert any("direct requirements" in reason for reason in result.failure_reasons)


def test_yanked_and_python_incompatible_releases_are_not_selected(monkeypatch) -> None:
    releases = {
        "root": {
            "1.0": {
                "info": {
                    "name": "root",
                    "version": "1.0",
                    "requires_python": ">=3.12",
                    "requires_dist": [],
                }
            },
            "2.0": {
                "info": {
                    "name": "root",
                    "version": "2.0",
                    "requires_python": ">=3.13",
                    "requires_dist": [],
                }
            },
        }
    }
    project_data = {
        "root": {
            "releases": {
                "1.0": [{"yanked": False, "requires_python": ">=3.12"}],
                "2.0": [{"yanked": True, "requires_python": ">=3.13"}],
            }
        }
    }
    monkeypatch.setattr(
        resolver_module,
        "fetch_pypi_project_metadata",
        lambda name, **kwargs: project_data[name],
    )
    monkeypatch.setattr(
        resolver_module,
        "fetch_pypi_release_metadata",
        lambda name, version, **kwargs: releases[name][version],
    )

    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="")],
        python_version="3.12",
    )

    assert result.success is True
    assert result.packages["root"].version == "1.0"


def test_missing_requires_dist_metadata_never_reports_success(monkeypatch) -> None:
    _mock_pypi(
        monkeypatch,
        {"root": {"1.0": {"info": {"name": "root", "version": "1.0"}}}},
    )

    result = resolve_requirements([ParsedRequirement(name="root", specifier="")])

    assert result.success is False
    assert result.unresolved_packages == ["root"]
    assert any("no dependency list" in reason for reason in result.failure_reasons)


def test_malformed_requires_dist_metadata_never_reports_success(monkeypatch) -> None:
    _mock_pypi(
        monkeypatch,
        {
            "root": {
                "1.0": {
                    "info": {
                        "name": "root",
                        "version": "1.0",
                        "requires_dist": {"child>=1": {}},
                    }
                }
            }
        },
    )

    result = resolve_requirements([ParsedRequirement(name="root", specifier="")])

    assert result.success is False
    assert result.unresolved_packages == ["root"]
    assert any("invalid requires_dist" in reason for reason in result.failure_reasons)


def test_offline_uv_resolution_selects_marker_appropriate_package_version() -> None:
    packages = [
        LockedPackage(
            name="shared",
            version="1.0",
            resolution_markers=("python_full_version < '3.13'",),
        ),
        LockedPackage(
            name="shared",
            version="2.0",
            resolution_markers=("python_full_version >= '3.13'",),
        ),
    ]

    py312 = resolve_requirements(
        [ParsedRequirement(name="shared", specifier="")],
        allow_network=False,
        python_version="3.12",
        locked_packages=packages,
    )
    py313 = resolve_requirements(
        [ParsedRequirement(name="shared", specifier="")],
        allow_network=False,
        python_version="3.13",
        locked_packages=packages,
    )

    assert py312.success is True
    assert py312.packages["shared"].version == "1.0"
    assert py313.success is True
    assert py313.packages["shared"].version == "2.0"


def test_offline_lockfile_resolution_uses_locked_parent_child_edges(monkeypatch) -> None:
    monkeypatch.setattr(
        resolver_module,
        "fetch_pypi_project_metadata",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network used")),
    )
    packages = [
        LockedPackage(
            name="root",
            version="1.0",
            dependencies=(LockedDependency(name="child", specifier=">=1,<2"),),
        ),
        LockedPackage(name="child", version="1.5"),
    ]

    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="==1.0")],
        allow_network=False,
        locked_packages=packages,
    )

    assert result.success is True
    assert result.packages["root"].source == "lockfile"
    assert result.packages["child"].version == "1.5"
    assert ("root", "child", "<2,>=1") in result.edges


def test_offline_lockfile_resolution_terminates_dependency_cycles() -> None:
    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="==1.0")],
        allow_network=False,
        locked_packages=[
            LockedPackage(
                name="root",
                version="1.0",
                dependencies=(LockedDependency(name="child", specifier=">=1"),),
            ),
            LockedPackage(
                name="child",
                version="1.5",
                dependencies=(LockedDependency(name="root", specifier=">=1"),),
            ),
        ],
    )

    assert result.success is True
    assert set(result.packages) == {"root", "child"}
    assert ("root", "child", ">=1") in result.edges
    assert ("child", "root", ">=1") in result.edges


def test_lockfile_constraint_conflict_is_explained() -> None:
    result = resolve_requirements(
        [ParsedRequirement(name="root", specifier="==2.0")],
        allow_network=False,
        locked_packages=[LockedPackage(name="root", version="1.0")],
    )

    assert result.success is False
    assert any("No locked root version satisfies" in conflict for conflict in result.conflicts)


def test_offline_poetry_lock_resolves_requested_extra_dependencies() -> None:
    packages = [
        LockedPackage(
            name="root",
            version="1.0",
            dependencies=(
                LockedDependency(
                    name="child",
                    specifier=">=1",
                    optional=True,
                    optional_extras=("docs",),
                ),
            ),
        ),
        LockedPackage(name="child", version="1.5"),
    ]

    result = resolve_requirements(
        [
            ParsedRequirement(
                name="root",
                specifier="==1.0",
                extras=("docs",),
            )
        ],
        allow_network=False,
        locked_packages=packages,
    )

    assert result.success is True
    assert result.packages["child"].version == "1.5"
    assert ("root", "child", ">=1") in result.edges


def test_offline_lock_does_not_claim_unmapped_requested_extras_are_complete() -> None:
    result = resolve_requirements(
        [
            ParsedRequirement(
                name="root",
                specifier="==1.0",
                extras=("docs",),
            )
        ],
        allow_network=False,
        locked_packages=[
            LockedPackage(
                name="root",
                version="1.0",
                dependencies=(
                    LockedDependency(
                        name="child",
                        specifier=">=1",
                        optional=True,
                    ),
                ),
            ),
            LockedPackage(name="child", version="1.5"),
        ],
    )

    assert result.success is False
    assert any("cannot be mapped" in reason for reason in result.failure_reasons)
