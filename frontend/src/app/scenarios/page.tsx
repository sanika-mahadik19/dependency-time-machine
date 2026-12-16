"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";
import { useToast } from "@/components/providers";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { PortfolioScenario, RepositoryDetail, RepositorySummary } from "@/lib/types";

export default function PortfolioScenariosPage() {
  const router = useRouter();
  const { showToast } = useToast();
  const [scenarios, setScenarios] = useState<PortfolioScenario[]>([]);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepo, setSelectedRepo] = useState<string>("");
  const [repoDetail, setRepoDetail] = useState<RepositoryDetail | null>(null);
  const [snapshotId, setSnapshotId] = useState<string>("");
  const [name, setName] = useState("");
  const [pkgName, setPkgName] = useState("");
  const [specifier, setSpecifier] = useState("");
  const [creating, setCreating] = useState(false);
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [scList, repoList] = await Promise.all([
        dtmApi.listPortfolioScenarios({ status: statusFilter || undefined }),
        dtmApi.listRepositories(),
      ]);
      setScenarios(scList);
      setRepos(repoList.items);
      setSelectedRepo((prev) => prev || repoList.items[0]?.id || "");
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load upgrade scenarios");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!selectedRepo) return;
    dtmApi
      .getRepository(selectedRepo)
      .then((detail) => {
        setRepoDetail(detail);
        setSnapshotId(detail.snapshots[0]?.id || "");
      })
      .catch(() => setRepoDetail(null));
  }, [selectedRepo]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRepo || !snapshotId || !pkgName.trim() || !specifier.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const created = await dtmApi.createScenario(selectedRepo, {
        base_snapshot_id: snapshotId,
        name: name.trim() || `Upgrade ${pkgName.trim()} ${specifier.trim()}`,
        target_packages: { [pkgName.trim().toLowerCase()]: specifier.trim() },
      });
      showToast("Scenario created", "success", "Static risk score computed. Ready to run sandbox.");
      router.push(`/repos/${selectedRepo}/scenarios/${created.id}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to create scenario";
      setError(msg);
      showToast("Scenario error", "error", msg);
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Upgrade Scenarios</h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Create package upgrade targets, calculate static compatibility risk, and run isolated
            Docker sandbox tests.
          </p>
        </div>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
        >
          <option value="">All statuses</option>
          <option value="pending">Pending</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
        </select>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      {repos.length > 0 && (
        <form
          onSubmit={handleCreate}
          className="grid gap-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-6"
        >
          <select
            value={selectedRepo}
            onChange={(e) => setSelectedRepo(e.target.value)}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>

          <select
            value={snapshotId}
            onChange={(e) => setSnapshotId(e.target.value)}
            disabled={!repoDetail?.snapshots.length}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {(repoDetail?.snapshots ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.commit_sha.slice(0, 8)}
              </option>
            ))}
          </select>

          <input
            placeholder="Scenario name (optional)"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          />

          <input
            required
            placeholder="Package (e.g. urllib3)"
            value={pkgName}
            onChange={(e) => setPkgName(e.target.value)}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          />

          <input
            required
            placeholder="Version (e.g. ==2.2.3)"
            value={specifier}
            onChange={(e) => setSpecifier(e.target.value)}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          />

          <button
            type="submit"
            disabled={creating || !snapshotId}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            <Plus className="h-4 w-4" />
            {creating ? "Creating..." : "Create"}
          </button>
        </form>
      )}

      {loading ? (
        <PanelSkeleton height="h-64" />
      ) : scenarios.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
          No upgrade scenarios found. Create one above from an ingested repository snapshot.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800 dark:text-slate-400">
              <tr>
                <th className="px-4 py-3">Scenario</th>
                <th className="px-4 py-3">Repository</th>
                <th className="px-4 py-3">Targets</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Static / Observed Risk</th>
                <th className="px-4 py-3">Approval</th>
                <th className="px-4 py-3 text-right">Workbench</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {scenarios.map((sc) => (
                <tr key={sc.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                  <td className="px-4 py-3 font-medium text-slate-900 dark:text-white">
                    {sc.name}
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      {sc.findings_count} findings
                    </div>
                  </td>
                  <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                    {sc.repository_name}
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-sky-600 dark:text-sky-300">
                    {Object.entries(sc.target_packages)
                      .map(([k, v]) => `${k}${v}`)
                      .join(", ")}
                  </td>
                  <td className="px-4 py-3 uppercase text-xs font-semibold">{sc.status}</td>
                  <td className="px-4 py-3 text-xs">
                    <span className="rounded bg-slate-100 px-2 py-0.5 uppercase dark:bg-slate-800">
                      {sc.static_risk_level ?? "—"} ({sc.static_risk_score ?? 0})
                    </span>{" "}
                    {sc.observed_risk_level && (
                      <span className="rounded bg-emerald-500/15 px-2 py-0.5 uppercase text-emerald-500">
                        Obs: {sc.observed_risk_level}
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-xs uppercase">{sc.approval_status}</td>
                  <td className="px-4 py-3 text-right">
                    <Link
                      href={`/repos/${sc.repository_id}/scenarios/${sc.id}`}
                      className="rounded-lg bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-600 hover:bg-sky-500/25 dark:text-sky-300"
                    >
                      Open →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
