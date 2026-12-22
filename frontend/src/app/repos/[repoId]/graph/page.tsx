"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { DependencyCanvas } from "@/components/graph/dependency-canvas";
import { dtmApi } from "@/lib/api-client";
import type { GraphResponse, PackageNodeDTO, SnapshotSummary } from "@/lib/types";

function diagnosticStrings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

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
  const [showDevGroups, setShowDevGroups] = useState(false);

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
    setSelectedNode(null);
    void dtmApi
      .getSnapshotGraph(activeSnapId, depth)
      .then((response) => {
        if (!active) return;
        setGraph(response);
        setShowDevGroups(
          response.nodes.length === 0 && (response.group_nodes?.length ?? 0) > 0
        );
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

  const resolutionFailures = diagnosticStrings(graph?.stats.resolution_failures);
  const manifestWarnings = diagnosticStrings(graph?.stats.manifest_warnings);
  const unsupportedManifests = diagnosticStrings(graph?.stats.unsupported_manifests);
  const unresolvedPackages = diagnosticStrings(graph?.stats.unresolved_packages);
  const diagnosticCount =
    resolutionFailures.length +
    manifestWarnings.length +
    unsupportedManifests.length +
    unresolvedPackages.length;

  return (
    <div className="min-w-0 space-y-4">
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
        <h1 className="text-xl font-bold text-slate-900 dark:text-white">Temporal Dependency Graph</h1>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <select
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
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
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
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
          <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300">
            Depth {depth}
            <input
              type="range"
              min={1}
              max={6}
              value={depth}
              onChange={(e) => setDepth(Number(e.target.value))}
            />
          </label>
          {(graph?.group_nodes?.length ?? 0) > 0 && (
            <label className="flex items-center gap-1.5 text-xs text-slate-700 dark:text-slate-300">
              <input
                type="checkbox"
                checked={showDevGroups}
                onChange={(e) => setShowDevGroups(e.target.checked)}
              />
              Dev/Optional ({graph?.group_nodes?.length ?? 0})
            </label>
          )}
        </div>
      </div>

      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(16rem,1fr)]">
        <div className="min-w-0">
          {!loadingSnapshots && snapshots.length === 0 && !snapshotError && (
            <div className="mb-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-400">
              No snapshots are available for this repository yet. If ingestion was just started, wait for the worker job to finish.
            </div>
          )}
          {graph && (
            <section aria-live="polite" className="mb-3 space-y-2">
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Total Nodes</div>
                  <div className="text-base font-bold text-slate-900 dark:text-white">
                    {graph.nodes.length + (showDevGroups ? (graph.group_nodes?.length ?? 0) : 0)}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Relationships</div>
                  <div className="text-base font-bold text-slate-900 dark:text-white">
                    {graph.edges.length + (showDevGroups ? (graph.group_edges?.length ?? 0) : 0)}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Direct</div>
                  <div className="text-base font-bold text-sky-600 dark:text-sky-400">
                    {typeof graph.stats.direct_count === "number" ? graph.stats.direct_count : 0}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Transitive</div>
                  <div className="text-base font-bold text-slate-700 dark:text-slate-200">
                    {graph.nodes.filter((node) => !node.is_direct).length}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Unresolved</div>
                  <div className="text-base font-bold text-amber-600 dark:text-amber-400">
                    {typeof graph.stats.unresolved_count === "number" ? graph.stats.unresolved_count : 0}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900/70">
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">Graph Status</div>
                  <div
                    className={`text-sm font-semibold ${
                      graph.stats.resolution_success === true
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-amber-600 dark:text-amber-400"
                    }`}
                  >
                    {graph.stats.resolution_success === true ? "Complete" : "Incomplete"}
                  </div>
                </div>
              </div>

              {(graph.status_message || manifestWarnings.length > 0 || diagnosticCount > 0) && (
                <div
                  className={`rounded-xl border px-4 py-2.5 text-xs ${
                    graph.stats.resolution_success === true
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-900 dark:text-emerald-100"
                      : "border-amber-500/30 bg-amber-500/10 text-amber-900 dark:text-amber-100"
                  }`}
                >
                  <div className="font-medium">
                    {graph.status_message ||
                      `Dependency resolution ${graph.stats.resolution_success === true ? "complete" : "incomplete"}`}
                  </div>
                  {diagnosticCount > 0 && (
                    <details className="mt-1.5">
                      <summary className="cursor-pointer font-medium underline decoration-dotted underline-offset-2">
                        View {diagnosticCount} resolution warning{diagnosticCount === 1 ? "" : "s"} &amp; unresolved details
                      </summary>
                      <div className="mt-2 max-h-56 space-y-3 overflow-y-auto rounded-lg bg-slate-950/80 p-3 text-slate-200">
                        {unresolvedPackages.length > 0 && (
                          <div>
                            <h2 className="font-semibold">Unresolved packages ({unresolvedPackages.length})</h2>
                            <p className="mt-1 break-words">{unresolvedPackages.join(", ")}</p>
                          </div>
                        )}
                        {resolutionFailures.length > 0 && (
                          <div>
                            <h2 className="font-semibold">Resolution failures ({resolutionFailures.length})</h2>
                            <ul className="mt-1 list-inside list-disc space-y-1">
                              {resolutionFailures.map((reason, index) => (
                                <li key={`${index}-${reason}`} className="break-words">{reason}</li>
                              ))}
                            </ul>
                          </div>
                    )}
                    {manifestWarnings.length > 0 && (
                      <div>
                        <h2 className="font-semibold">Manifest warnings ({manifestWarnings.length})</h2>
                        <ul className="mt-1 list-inside list-disc space-y-1">
                          {manifestWarnings.map((warning, index) => (
                            <li key={`${index}-${warning}`} className="break-words">{warning}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {unsupportedManifests.length > 0 && (
                      <div>
                        <h2 className="font-semibold">Unsupported manifests ({unsupportedManifests.length})</h2>
                        <ul className="mt-1 list-inside list-disc space-y-1">
                          {unsupportedManifests.map((manifest, index) => (
                            <li key={`${index}-${manifest}`} className="break-words">{manifest}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                </details>
                  )}
                </div>
              )}
            </section>
          )}
          {(() => {
            const visibleNodes = [
              ...(graph?.nodes ?? []),
              ...(showDevGroups ? (graph?.group_nodes ?? []) : []),
            ];
            const visibleEdges = [
              ...(graph?.edges ?? []),
              ...(showDevGroups ? (graph?.group_edges ?? []) : []),
            ];
            if (loadingGraph) {
              return (
                <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
                  Loading dependency graph...
                </div>
              );
            }
            if (graph && visibleNodes.length === 0) {
              return (
                <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">
                  {graph.status_message || "No packages were resolved for this snapshot."}
                </div>
              );
            }
            if (graph) {
              return (
                <DependencyCanvas
                  nodes={visibleNodes}
                  edges={visibleEdges}
                  diffHighlight={diffMap}
                  onSelectPackage={setSelectedNode}
                />
              );
            }
            if (!snapshotError && !graphError && snapshots.length > 0) {
              return (
                <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
                  Loading dependency graph...
                </div>
              );
            }
            return null;
          })()}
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
