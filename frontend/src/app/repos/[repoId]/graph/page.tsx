"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { DependencyCanvas } from "@/components/graph/dependency-canvas";
import { dtmApi } from "@/lib/api-client";
import type { GraphResponse, PackageNodeDTO, SnapshotSummary } from "@/lib/types";

export default function TemporalGraphPage() {
  const { repoId } = useParams<{ repoId: string }>();
  const search = useSearchParams();
  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [activeSnapId, setActiveSnapId] = useState<string>(search.get("snapshot") || "");
  const [compareSnapId, setCompareSnapId] = useState<string>("");
  const [depth, setDepth] = useState<number>(3);
  const [graph, setGraph] = useState<GraphResponse | null>(null);
  const [loadingSnapshots, setLoadingSnapshots] = useState(true);
  const [loadingGraph, setLoadingGraph] = useState(false);
  const [snapshotError, setSnapshotError] = useState<string | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [diffMap, setDiffMap] = useState<
    Record<string, "added" | "upgraded" | "downgraded" | "removed">
  >({});
  const [selectedNode, setSelectedNode] = useState<PackageNodeDTO | null>(null);

  useEffect(() => {
    let active = true;
    setLoadingSnapshots(true);
    setSnapshotError(null);
    void dtmApi
      .getRepository(repoId)
      .then((repo) => {
        if (!active) return;
        setSnapshots(repo.snapshots);
        setActiveSnapId((current) =>
          repo.snapshots.some((snapshot) => snapshot.id === current)
            ? current
            : repo.snapshots[0]?.id || ""
        );
      })
      .catch((cause: unknown) => {
        if (active) {
          setSnapshotError(
            cause instanceof Error ? cause.message : "Failed to load repository snapshots."
          );
        }
      })
      .finally(() => {
        if (active) setLoadingSnapshots(false);
      });
    return () => {
      active = false;
    };
  }, [repoId]);

  useEffect(() => {
    if (!activeSnapId) {
      setGraph(null);
      setLoadingGraph(false);
      return;
    }
    let active = true;
    setLoadingGraph(true);
    setGraphError(null);
    setGraph(null);
    void dtmApi
      .getSnapshotGraph(activeSnapId, depth)
      .then((response) => {
        if (active) setGraph(response);
      })
      .catch((cause: unknown) => {
        if (active) {
          setGraphError(cause instanceof Error ? cause.message : "Failed to load dependency graph.");
        }
      })
      .finally(() => {
        if (active) setLoadingGraph(false);
      });
    return () => {
      active = false;
    };
  }, [activeSnapId, depth]);

  useEffect(() => {
    if (!activeSnapId || !compareSnapId || activeSnapId === compareSnapId) {
      setDiffMap({});
      setDiffError(null);
      return;
    }
    let active = true;
    setDiffError(null);
    void dtmApi
      .diffSnapshots(compareSnapId, activeSnapId)
      .then((d) => {
        if (!active) return;
      const next: Record<string, "added" | "upgraded" | "downgraded" | "removed"> = {};
      for (const a of d.added) next[a.name] = "added";
      for (const u of d.upgraded) next[u.name] = "upgraded";
      for (const dg of d.downgraded) next[dg.name] = "downgraded";
      setDiffMap(next);
      })
      .catch((cause: unknown) => {
        if (active) {
          setDiffError(cause instanceof Error ? cause.message : "Failed to load snapshot comparison.");
        }
      });
    return () => {
      active = false;
    };
  }, [activeSnapId, compareSnapId]);

  return (
    <div className="space-y-4">
      {(snapshotError || graphError) && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {snapshotError || graphError}
        </div>
      )}
      {loadingSnapshots && (
        <p role="status" className="text-sm text-slate-400">
          Loading repository snapshots...
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-xl font-bold text-white">Temporal Dependency Graph</h1>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <select
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5"
            value={activeSnapId}
            onChange={(e) => setActiveSnapId(e.target.value)}
          >
            {snapshots.map((s) => (
              <option key={s.id} value={s.id}>
                Active: {s.commit_sha.slice(0, 8)}
              </option>
            ))}
          </select>
          <select
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5"
            value={compareSnapId}
            onChange={(e) => setCompareSnapId(e.target.value)}
          >
            <option value="">No diff overlay</option>
            {snapshots.map((s) => (
              <option key={s.id} value={s.id}>
                Base: {s.commit_sha.slice(0, 8)}
              </option>
            ))}
          </select>
          <label className="flex items-center gap-2 text-xs text-slate-300">
            Depth {depth}
            <input
              type="range"
              min={1}
              max={6}
              value={depth}
              onChange={(e) => setDepth(Number(e.target.value))}
            />
          </label>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-4">
        <div className="lg:col-span-3">
          {!loadingSnapshots && snapshots.length === 0 && !snapshotError && (
            <div className="mb-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-400">
              No snapshots are available for this repository yet.
            </div>
          )}
          {graph && (
            <section
              aria-live="polite"
              className={`mb-3 rounded-xl border p-4 text-sm ${
                graph.stats.resolution_success === true
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-100"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-100"
              }`}
            >
              <div className="font-semibold">
                Dependency resolution:{" "}
                {graph.stats.resolution_success === true ? "complete" : "incomplete"}
              </div>
              <div className="mt-1 text-xs">
                {typeof graph.stats.direct_count === "number" ? graph.stats.direct_count : 0} direct ·{" "}
                {graph.nodes.filter((node) => !node.is_direct).length} transitive ·{" "}
                {typeof graph.stats.unresolved_count === "number"
                  ? graph.stats.unresolved_count
                  : 0}{" "}
                unresolved ·{" "}
                {typeof graph.stats.conflict_count === "number"
                  ? graph.stats.conflict_count
                  : 0}{" "}
                conflicts
              </div>
              {Array.isArray(graph.stats.unresolved_packages) &&
                graph.stats.unresolved_packages.length > 0 && (
                  <p className="mt-2 text-xs">
                    Unresolved:{" "}
                    {graph.stats.unresolved_packages
                      .filter((name): name is string => typeof name === "string")
                      .join(", ")}
                  </p>
                )}
              {Array.isArray(graph.stats.resolution_failures) &&
                graph.stats.resolution_failures.length > 0 && (
                  <ul className="mt-2 list-inside list-disc space-y-1 text-xs">
                    {graph.stats.resolution_failures.map((reason, index) =>
                      typeof reason === "string" ? (
                        <li key={`${index}-${reason}`}>{reason}</li>
                      ) : null
                    )}
                  </ul>
                )}
              {Array.isArray(graph.stats.unsupported_manifests) &&
                graph.stats.unsupported_manifests.length > 0 && (
                  <p className="mt-2 text-xs">
                    Unsupported manifests:{" "}
                    {graph.stats.unsupported_manifests
                      .filter((name): name is string => typeof name === "string")
                      .join(", ")}
                  </p>
                )}
            </section>
          )}
          {loadingGraph ? (
            <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
              Loading dependency graph...
            </div>
          ) : graph && graph.nodes.length === 0 ? (
            <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
              No packages were resolved for this snapshot.
            </div>
          ) : graph ? (
            <DependencyCanvas
              nodes={graph.nodes}
              edges={graph.edges}
              diffHighlight={diffMap}
              onSelectPackage={setSelectedNode}
            />
          ) : !snapshotError && !graphError && snapshots.length > 0 ? (
            <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
              Loading dependency graph...
            </div>
          ) : null}
          {diffError && (
            <p role="status" className="mt-2 text-xs text-amber-300">
              Comparison overlay unavailable: {diffError}
            </p>
          )}
        </div>
        <aside className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <h2 className="text-sm font-semibold text-white">Package Inspector</h2>
          {selectedNode ? (
            <div className="mt-3 space-y-2 text-xs text-slate-300">
              <div className="text-base font-bold text-sky-300">{selectedNode.name}</div>
              <div>Version: {selectedNode.resolved_version || "unresolved"}</div>
              <div>
                Latest on PyPI: {selectedNode.latest_version || "—"}
                {selectedNode.is_outdated && (
                  <span className="ml-2 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                    OUTDATED
                  </span>
                )}
              </div>
              <div>Constraint: {selectedNode.specifier || "transitive"}</div>
              <div>Dependency: {selectedNode.is_direct ? "direct" : "transitive"}</div>
              <div>
                Resolution source:{" "}
                {selectedNode.source === "manifest_only"
                  ? "manifest only (not resolved)"
                  : selectedNode.source}
              </div>
              <div>Depth: {selectedNode.depth}</div>
              <div>Vulnerabilities: {selectedNode.vulnerability_count}</div>
              <Link
                href={`/repos/${repoId}/compare?snapshot=${activeSnapId}&package=${encodeURIComponent(
                  selectedNode.name
                )}`}
                className="mt-3 inline-block rounded-lg bg-sky-500 px-3 py-1.5 font-medium text-slate-950"
              >
                Compare Versions
              </Link>
            </div>
          ) : (
            <p className="mt-2 text-xs text-slate-400">
              Click any package node to inspect version metadata, advisories, and jump to version comparison.
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}
