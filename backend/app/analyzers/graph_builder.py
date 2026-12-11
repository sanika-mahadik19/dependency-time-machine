from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
from packaging.version import InvalidVersion, Version

from app.analyzers.resolver import ResolutionResult

ROOT_NODE = "__ROOT__"


@dataclass
class GraphSnapshotData:
    """In-memory NetworkX graph plus computed shortest depths."""

    graph: nx.DiGraph
    depths: dict[str, int]


@dataclass
class SnapshotDiff:
    """Structural and version comparison between two dependency graph snapshots."""

    added: list[dict] = field(default_factory=list)
    removed: list[dict] = field(default_factory=list)
    upgraded: list[dict] = field(default_factory=list)
    downgraded: list[dict] = field(default_factory=list)
    unchanged_count: int = 0
    edge_changes: dict[str, list[dict]] = field(
        default_factory=lambda: {"added": [], "removed": []}
    )


def build_dependency_graph(resolution: ResolutionResult) -> GraphSnapshotData:
    """Construct a NetworkX DiGraph from resolved packages and edges."""
    graph = nx.DiGraph()
    graph.add_node(ROOT_NODE, is_root=True, depth=0)

    for name, pkg in resolution.packages.items():
        graph.add_node(
            name,
            version=pkg.version,
            specifier=pkg.specifier,
            is_direct=pkg.is_direct,
            source=pkg.source,
        )

    for parent, child, expr in resolution.edges:
        src = ROOT_NODE if parent is None else parent
        if src not in graph:
            graph.add_node(src)
        if child not in graph:
            graph.add_node(child)
        graph.add_edge(
            src,
            child,
            constraint_expr=expr,
            edge_type="direct" if parent is None else "transitive",
        )

    shortest = nx.single_source_shortest_path_length(graph, ROOT_NODE)
    depths: dict[str, int] = {}
    for node in graph.nodes:
        if node == ROOT_NODE:
            continue
        depth = shortest.get(node, 1 if graph.nodes[node].get("is_direct") else 2)
        depths[node] = depth
        graph.nodes[node]["depth"] = depth

    return GraphSnapshotData(graph=graph, depths=depths)


def compute_blast_radius(graph: nx.DiGraph, target_packages: list[str]) -> dict:
    """Compute reverse-BFS upstream reachability from target package(s) up to ROOT."""
    upstream_packages: set[str] = set()
    direct_dependents: set[str] = set()
    paths: list[list[str]] = []

    rev = graph.reverse(copy=False)
    for target in target_packages:
        if target not in graph:
            continue
        reachable = nx.single_source_shortest_path(rev, target)
        for node, rev_path in reachable.items():
            if node in (target, ROOT_NODE):
                continue
            upstream_packages.add(node)
            if graph.nodes[node].get("is_direct"):
                direct_dependents.add(node)
            paths.append(list(reversed(rev_path)))

        if graph.nodes[target].get("is_direct"):
            direct_dependents.add(target)

    return {
        "target_packages": target_packages,
        "upstream_packages": sorted(upstream_packages),
        "direct_dependents": sorted(direct_dependents),
        "sample_paths": [" -> ".join(p) for p in paths[:20]],
    }


def _compare_versions(v1: str | None, v2: str | None) -> int:
    """Return 1 if v2 > v1, -1 if v2 < v1, 0 if equal/uncomparable."""
    if not v1 or not v2 or v1 == v2:
        return 0
    try:
        p1, p2 = Version(v1), Version(v2)
        return 1 if p2 > p1 else (-1 if p2 < p1 else 0)
    except InvalidVersion:
        return 1 if v2 != v1 else 0


def diff_snapshot_graphs(
    base_nodes: dict[str, dict],
    target_nodes: dict[str, dict],
    base_edges: set[tuple[str | None, str, str]],
    target_edges: set[tuple[str | None, str, str]],
) -> SnapshotDiff:
    """Compare two persisted snapshot node/edge maps."""
    diff = SnapshotDiff()
    all_names = sorted(set(base_nodes) | set(target_nodes))

    for name in all_names:
        b = base_nodes.get(name)
        t = target_nodes.get(name)
        if b is None and t is not None:
            diff.added.append({"name": name, "version": t.get("resolved_version")})
        elif b is not None and t is None:
            diff.removed.append({"name": name, "version": b.get("resolved_version")})
        elif b is not None and t is not None:
            bv, tv = b.get("resolved_version"), t.get("resolved_version")
            cmp = _compare_versions(bv, tv)
            if cmp > 0:
                diff.upgraded.append({"name": name, "from_version": bv, "to_version": tv})
            elif cmp < 0:
                diff.downgraded.append({"name": name, "from_version": bv, "to_version": tv})
            else:
                diff.unchanged_count += 1

    for parent, child, expr in sorted(target_edges - base_edges, key=lambda x: (x[0] or "", x[1])):
        diff.edge_changes["added"].append(
            {"parent": parent, "child": child, "constraint_expr": expr}
        )
    for parent, child, expr in sorted(base_edges - target_edges, key=lambda x: (x[0] or "", x[1])):
        diff.edge_changes["removed"].append(
            {"parent": parent, "child": child, "constraint_expr": expr}
        )

    return diff
