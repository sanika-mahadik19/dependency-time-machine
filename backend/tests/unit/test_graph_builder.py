from __future__ import annotations

from app.analyzers.graph_builder import (
    build_dependency_graph,
    compute_blast_radius,
    diff_snapshot_graphs,
)
from app.analyzers.resolver import ResolutionResult, ResolvedPackage


def test_build_graph_and_blast_radius() -> None:
    res = ResolutionResult(
        success=True,
        packages={
            "fastapi": ResolvedPackage(name="fastapi", version="0.110.0", is_direct=True),
            "pydantic": ResolvedPackage(name="pydantic", version="1.10.15", is_direct=True),
            "typing-extensions": ResolvedPackage(
                name="typing-extensions", version="4.12.0", is_direct=False
            ),
        },
        edges=[
            (None, "fastapi", "==0.110.0"),
            (None, "pydantic", "==1.10.15"),
            ("fastapi", "pydantic", ">=1.7.4"),
            ("pydantic", "typing-extensions", ">=4.2.0"),
        ],
    )
    gs = build_dependency_graph(res)
    assert gs.depths["fastapi"] == 1
    assert gs.depths["pydantic"] == 1
    assert gs.depths["typing-extensions"] == 2

    blast = compute_blast_radius(gs.graph, ["typing-extensions"])
    assert set(blast["upstream_packages"]) == {"fastapi", "pydantic"}
    assert set(blast["direct_dependents"]) == {"fastapi", "pydantic"}


def test_diff_snapshot_graphs() -> None:
    base_nodes = {
        "pydantic": {"resolved_version": "1.10.15"},
        "requests": {"resolved_version": "2.31.0"},
        "oldpkg": {"resolved_version": "0.1.0"},
    }
    target_nodes = {
        "pydantic": {"resolved_version": "2.8.2"},
        "requests": {"resolved_version": "2.31.0"},
        "pydantic-core": {"resolved_version": "2.20.1"},
    }
    diff = diff_snapshot_graphs(
        base_nodes,
        target_nodes,
        {(None, "pydantic", "==1.10.15"), (None, "oldpkg", "")},
        {(None, "pydantic", "==2.8.2"), ("pydantic", "pydantic-core", "==2.20.1")},
    )
    assert diff.added == [{"name": "pydantic-core", "version": "2.20.1"}]
    assert diff.removed == [{"name": "oldpkg", "version": "0.1.0"}]
    assert diff.upgraded == [{"name": "pydantic", "from_version": "1.10.15", "to_version": "2.8.2"}]
    assert diff.unchanged_count == 1
    assert len(diff.edge_changes["added"]) == 2
    assert len(diff.edge_changes["removed"]) == 2
