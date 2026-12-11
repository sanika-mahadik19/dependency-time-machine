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
  const [diffMap, setDiffMap] = useState<
    Record<string, "added" | "upgraded" | "downgraded" | "removed">
  >({});
  const [selectedNode, setSelectedNode] = useState<PackageNodeDTO | null>(null);

  useEffect(() => {
    void (async () => {
      const repo = await dtmApi.getRepository(repoId);
      setSnapshots(repo.snapshots);
      if (!activeSnapId && repo.snapshots[0]) {
        setActiveSnapId(repo.snapshots[0].id);
      }
    })();
  }, [repoId, activeSnapId]);

  useEffect(() => {
    if (!activeSnapId) return;
    void (async () => {
      const g = await dtmApi.getSnapshotGraph(activeSnapId, depth);
      setGraph(g);
    })();
  }, [activeSnapId, depth]);

  useEffect(() => {
    if (!activeSnapId || !compareSnapId || activeSnapId === compareSnapId) {
      setDiffMap({});
      return;
    }
    void (async () => {
      const d = await dtmApi.diffSnapshots(compareSnapId, activeSnapId);
      const next: Record<string, "added" | "upgraded" | "downgraded" | "removed"> = {};
      for (const a of d.added) next[a.name] = "added";
      for (const u of d.upgraded) next[u.name] = "upgraded";
      for (const dg of d.downgraded) next[dg.name] = "downgraded";
      setDiffMap(next);
    })();
  }, [activeSnapId, compareSnapId]);

  return (
    <div className="space-y-4">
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
          {graph ? (
            <DependencyCanvas
              nodes={graph.nodes}
              edges={graph.edges}
              diffHighlight={diffMap}
              onSelectPackage={setSelectedNode}
            />
          ) : (
            <div className="flex h-[560px] items-center justify-center rounded-xl border border-slate-800 text-sm text-slate-400">
              Loading dependency graph...
            </div>
          )}
        </div>
        <aside className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <h2 className="text-sm font-semibold text-white">Package Inspector</h2>
          {selectedNode ? (
            <div className="mt-3 space-y-2 text-xs text-slate-300">
              <div className="text-base font-bold text-sky-300">{selectedNode.name}</div>
              <div>Version: {selectedNode.resolved_version || "unresolved"}</div>
              <div>Constraint: {selectedNode.specifier || "transitive"}</div>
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
