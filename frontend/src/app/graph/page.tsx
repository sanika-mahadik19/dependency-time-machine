"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { DependencyCanvas } from "@/components/graph/dependency-canvas";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type {
  GraphResponse,
  PackageNodeDTO,
  PackageVersionComparison,
  RepositoryDetail,
  RepositorySummary,
} from "@/lib/types";

export default function PortfolioGraphPage() {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>("");
  const [repoDetail, setRepoDetail] = useState<RepositoryDetail | null>(null);
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<string>("");
  const [graph, setGraph] = useState<GraphResponse | null>(null);
  const [selectedPkg, setSelectedPkg] = useState<PackageNodeDTO | null>(null);
  const [pkgComparison, setPkgComparison] = useState<PackageVersionComparison | null>(null);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    dtmApi
      .listRepositories()
      .then((res) => {
        setRepos(res.items);
        if (res.items[0]) {
          setSelectedRepoId(res.items[0].id);
        } else {
          setLoading(false);
        }
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load repositories");
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!selectedRepoId) return;
    setLoading(true);
    setSelectedPkg(null);
    setPkgComparison(null);
    dtmApi
      .getRepository(selectedRepoId)
      .then((detail) => {
        setRepoDetail(detail);
        if (detail.snapshots[0]) {
          setSelectedSnapshotId(detail.snapshots[0].id);
        } else {
          setSelectedSnapshotId("");
          setGraph(null);
          setLoading(false);
        }
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load repository snapshots");
        setLoading(false);
      });
  }, [selectedRepoId]);

  useEffect(() => {
    if (!selectedSnapshotId) return;
    setLoading(true);
    dtmApi
      .getSnapshotGraph(selectedSnapshotId)
      .then((data) => {
        setGraph(data);
        setError(null);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load graph");
      })
      .finally(() => setLoading(false));
  }, [selectedSnapshotId]);

  const handleInspectPackage = async (pkg: PackageNodeDTO) => {
    setSelectedPkg(pkg);
    setPkgComparison(null);
    if (!selectedSnapshotId) return;
    try {
      const cmp = await dtmApi.comparePackageVersions(selectedSnapshotId, pkg.name);
      setPkgComparison(cmp);
    } catch {
      setPkgComparison(null);
    }
  };

  const filteredNodes = (graph?.nodes ?? []).filter((n) =>
    !search.trim() ? true : n.name.toLowerCase().includes(search.trim().toLowerCase())
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Dependency Graph Explorer</h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Inspect direct vs transitive package hierarchies, outdated pins, and OSV vulnerabilities.
          </p>
        </div>
        {selectedRepoId && selectedSnapshotId && (
          <Link
            href={`/repos/${selectedRepoId}/graph?snapshot=${selectedSnapshotId}`}
            className="rounded-xl border border-slate-300 px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            Open Fullscreen Repository Graph →
          </Link>
        )}
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      <div className="grid gap-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
            Repository
          </label>
          <select
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {repos.length === 0 && <option value="">No repositories available</option>}
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
            Snapshot
          </label>
          <select
            value={selectedSnapshotId}
            onChange={(e) => setSelectedSnapshotId(e.target.value)}
            disabled={!repoDetail?.snapshots.length}
            className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {(repoDetail?.snapshots ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.commit_sha.slice(0, 8)} — {s.commit_message || "Snapshot"}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
            Filter Packages
          </label>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search package name..."
            className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          />
        </div>
      </div>

      {/* Legend */}
      <div className="flex flex-wrap gap-3 text-xs text-slate-600 dark:text-slate-300">
        <span className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1">
          <span className="h-2.5 w-2.5 rounded-full bg-sky-400" /> Direct Dependency
        </span>
        <span className="inline-flex items-center gap-1.5 rounded-lg border border-slate-500/40 bg-slate-500/10 px-2.5 py-1">
          <span className="h-2.5 w-2.5 rounded-full bg-slate-400" /> Transitive Dependency
        </span>
        <span className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1">
          <span className="h-2.5 w-2.5 rounded-full bg-rose-500" /> Vulnerable (OSV)
        </span>
        <span className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1">
          <span className="h-2.5 w-2.5 rounded-full bg-amber-400" /> Outdated vs PyPI
        </span>
      </div>

      {loading ? (
        <PanelSkeleton height="h-[520px]" />
      ) : !graph || graph.nodes.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
          {repos.length === 0 ? (
            <>
              No repositories ingested yet.{" "}
              <Link href="/repositories" className="text-sky-500 underline">
                Connect a repository
              </Link>{" "}
              to visualize its dependency graph.
            </>
          ) : (
            "Selected snapshot does not contain resolved dependency nodes."
          )}
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="lg:col-span-2 space-y-4">
            <DependencyCanvas
              nodes={graph.nodes}
              edges={graph.edges}
              onSelectPackage={(pkg) => void handleInspectPackage(pkg)}
            />
          </div>

          <div className="space-y-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Packages ({filteredNodes.length})
              </h2>
              <div className="mt-3 max-h-64 space-y-1.5 overflow-y-auto pr-1">
                {filteredNodes.map((n) => (
                  <button
                    key={n.id}
                    type="button"
                    onClick={() => void handleInspectPackage(n)}
                    className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition ${
                      selectedPkg?.id === n.id
                        ? "border-sky-500 bg-sky-500/10"
                        : "border-slate-200 hover:border-sky-500/40 dark:border-slate-800"
                    }`}
                  >
                    <div>
                      <div className="font-mono font-semibold text-slate-900 dark:text-white">
                        {n.name}
                      </div>
                      <div className="text-slate-500 dark:text-slate-400">
                        {n.resolved_version || n.specifier || "unpinned"} •{" "}
                        {n.is_direct ? "direct" : `depth ${n.depth}`}
                      </div>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      {n.vulnerability_count > 0 && (
                        <span className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-rose-500">
                          {n.vulnerability_count} CVE
                        </span>
                      )}
                      {n.is_outdated && (
                        <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-500">
                          → {n.latest_version}
                        </span>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            </div>

            {selectedPkg && (
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
                <h3 className="font-mono text-base font-bold text-slate-900 dark:text-white">
                  {selectedPkg.name}
                </h3>
                <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                  Resolved: <code>{selectedPkg.resolved_version || "unresolved"}</code> • Latest:{" "}
                  <code>{pkgComparison?.latest_version || selectedPkg.latest_version || "unknown"}</code>
                </div>
                {pkgComparison?.blast_radius?.direct_dependents && (
                  <div className="mt-3 text-xs text-slate-600 dark:text-slate-300">
                    Direct dependents:{" "}
                    {pkgComparison.blast_radius.direct_dependents.join(", ") || "Application root"}
                  </div>
                )}
                {pkgComparison && (
                  <div className="mt-3 flex flex-wrap gap-2 text-xs">
                    <span className="rounded bg-slate-100 px-2 py-1 dark:bg-slate-800">
                      {pkgComparison.api_usages?.length ?? 0} AST call sites
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-1 dark:bg-slate-800">
                      {pkgComparison.osv_advisories.length} OSV advisories
                    </span>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
