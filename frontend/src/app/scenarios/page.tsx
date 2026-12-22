"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";
import { useToast } from "@/components/providers";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type {
  PackageNodeDTO,
  PortfolioScenario,
  RepositoryDetail,
  RepositorySummary,
} from "@/lib/types";

function formatScenarioStageBadge(sc: PortfolioScenario): { label: string; cls: string } {
  if (sc.approval_status === "approved") {
    return { label: "Approved", cls: "bg-emerald-500/20 text-emerald-500" };
  }
  if (sc.approval_status === "rejected") {
    return { label: "Rejected", cls: "bg-rose-500/20 text-rose-500" };
  }
  const st = sc.status.toLowerCase();
  if (st === "completed") {
    return { label: "Awaiting Approval", cls: "bg-amber-500/20 text-amber-500" };
  }
  if (st === "simulating" || st === "resolving") {
    return { label: "Running", cls: "bg-sky-500/20 text-sky-500" };
  }
  if (st === "failed") {
    return { label: "Failed", cls: "bg-rose-500/20 text-rose-500" };
  }
  return { label: "Draft / Ready", cls: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300" };
}

export default function PortfolioScenariosPage() {
  const router = useRouter();
  const { showToast } = useToast();
  const [scenarios, setScenarios] = useState<PortfolioScenario[]>([]);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepo, setSelectedRepo] = useState<string>("");
  const [repoDetail, setRepoDetail] = useState<RepositoryDetail | null>(null);
  const [snapshotId, setSnapshotId] = useState<string>("");
  const [snapshotNodes, setSnapshotNodes] = useState<PackageNodeDTO[]>([]);
  const [name, setName] = useState("");
  const [pkgName, setPkgName] = useState("");
  const [specifier, setSpecifier] = useState("");
  const [suggestedVersions, setSuggestedVersions] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    dtmApi
      .listRepositories()
      .then((repoList) => {
        if (!active) return;
        setRepos(repoList.items);
        setSelectedRepo((prev) => prev || repoList.items[0]?.id || "");
      })
      .catch(() => {
        // Scenario list error handler handles auth/network error banner
      });
    return () => {
      active = false;
    };
  }, []);

  const loadAll = useCallback(async () => {
    try {
      const scList = await dtmApi.listPortfolioScenarios({
        status: statusFilter || undefined,
      });
      setScenarios(scList);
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
    let active = true;
    dtmApi
      .getRepository(selectedRepo)
      .then((detail) => {
        if (!active) return;
        setRepoDetail(detail);
        setSnapshotId(detail.snapshots[0]?.id || "");
      })
      .catch((err) => {
        if (!active) return;
        setRepoDetail(null);
        setSnapshotId("");
        setError(err instanceof Error ? err.message : "Failed to load repository snapshots");
      });
    return () => {
      active = false;
    };
  }, [selectedRepo]);

  useEffect(() => {
    if (!snapshotId) {
      setSnapshotNodes([]);
      return;
    }
    let active = true;
    dtmApi
      .getSnapshotGraph(snapshotId)
      .then((g) => {
        if (!active) return;
        setSnapshotNodes(g.nodes);
        const firstDirect = g.nodes.find((n) => n.is_direct) || g.nodes[0];
        if (firstDirect) {
          setPkgName(firstDirect.name);
          setSpecifier(
            firstDirect.latest_version
              ? `==${firstDirect.latest_version}`
              : firstDirect.resolved_version
                ? `>=${firstDirect.resolved_version}`
                : ""
          );
        }
      })
      .catch((err) => {
        if (!active) return;
        setSnapshotNodes([]);
        setError(err instanceof Error ? err.message : "Failed to load snapshot packages");
      });
    return () => {
      active = false;
    };
  }, [snapshotId]);

  useEffect(() => {
    if (!snapshotId || !pkgName) {
      setSuggestedVersions([]);
      return;
    }
    const matchingNode = snapshotNodes.find((n) => n.name === pkgName);
    if (!matchingNode) {
      setSuggestedVersions([]);
      return;
    }
    const cached = matchingNode.pypi_metadata?.available_versions;
    if (Array.isArray(cached) && cached.length > 0) {
      setSuggestedVersions(cached.slice(0, 12).map(String));
    } else {
      let active = true;
      dtmApi
        .comparePackageVersions(snapshotId, pkgName)
        .then((cmp) => {
          if (active) setSuggestedVersions(cmp.available_versions.slice(0, 12));
        })
        .catch(() => {
          if (active) setSuggestedVersions([]);
        });
      return () => {
        active = false;
      };
    }
  }, [snapshotId, pkgName, snapshotNodes]);

  const handleSelectPackage = (nextPkg: string) => {
    setPkgName(nextPkg);
    const node = snapshotNodes.find((n) => n.name === nextPkg);
    if (node?.latest_version) {
      setSpecifier(`==${node.latest_version}`);
    } else if (node?.resolved_version) {
      setSpecifier(`>=${node.resolved_version}`);
    }
  };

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
      showToast("Scenario created", "success", "Static risk & dependency diff computed.");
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
            Select a snapshot package target, inspect pre-upgrade compatibility and OSV impact, and run
            isolated Docker sandbox simulations.
          </p>
        </div>
        <select
          aria-label="Filter scenarios by status"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
        >
          <option value="">All statuses</option>
          <option value="pending">Draft / Pending</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
        </select>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500"
        >
          {error}
        </div>
      )}

      {repos.length > 0 && (
        <form
          onSubmit={handleCreate}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
        >
          <div className="grid gap-3 md:grid-cols-3 lg:grid-cols-6">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">Repository</label>
              <select
                value={selectedRepo}
                onChange={(e) => setSelectedRepo(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              >
                {repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">Snapshot</label>
              <select
                value={snapshotId}
                onChange={(e) => setSnapshotId(e.target.value)}
                disabled={!repoDetail?.snapshots.length}
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              >
                {(repoDetail?.snapshots ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.commit_sha.slice(0, 8)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                Package to Upgrade
              </label>
              {snapshotNodes.length > 0 ? (
                <select
                  value={pkgName}
                  onChange={(e) => handleSelectPackage(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  {snapshotNodes.map((n) => (
                    <option key={n.id} value={n.name}>
                      {n.name} ({n.resolved_version || "?"})
                      {n.vulnerability_count > 0 ? ` [${n.vulnerability_count} CVE]` : ""}
                      {n.is_outdated ? ` → ${n.latest_version}` : ""}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  required
                  placeholder="Package (e.g. urllib3)"
                  value={pkgName}
                  onChange={(e) => setPkgName(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              )}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                Target Specifier
              </label>
              <input
                required
                placeholder="e.g. ==2.2.3"
                value={specifier}
                onChange={(e) => setSpecifier(e.target.value)}
                list="suggested-pkg-versions"
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
              <datalist id="suggested-pkg-versions">
                {suggestedVersions.map((ver) => (
                  <option key={ver} value={`==${ver}`} />
                ))}
              </datalist>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                Scenario Name
              </label>
              <input
                placeholder="Optional title"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="flex items-end">
              <button
                type="submit"
                disabled={creating || !snapshotId || !pkgName.trim() || !specifier.trim()}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
              >
                <Plus className="h-4 w-4" />
                {creating ? "Evaluating..." : "Create Scenario"}
              </button>
            </div>
          </div>
        </form>
      )}

      {loading ? (
        <PanelSkeleton height="h-64" />
      ) : scenarios.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
          No upgrade scenarios found. Select a repository snapshot and package target above to run an
          upgrade compatibility analysis.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800 dark:text-slate-400">
              <tr>
                <th className="px-4 py-3">Scenario</th>
                <th className="px-4 py-3">Repository</th>
                <th className="px-4 py-3">Targets</th>
                <th className="px-4 py-3">Workflow Stage</th>
                <th className="px-4 py-3">Static / Observed Risk</th>
                <th className="px-4 py-3 text-right">Workbench</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {scenarios.map((sc) => {
                const badge = formatScenarioStageBadge(sc);
                return (
                  <tr key={sc.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                    <td className="px-4 py-3 font-medium text-slate-900 dark:text-white">
                      {sc.name}
                      <div className="text-xs text-slate-500 dark:text-slate-400">
                        {sc.findings_count} findings • DB status: {sc.status}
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
                    <td className="px-4 py-3">
                      <span
                        className={`rounded-lg px-2.5 py-1 text-xs font-semibold uppercase ${badge.cls}`}
                      >
                        {badge.label}
                      </span>
                    </td>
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
                    <td className="px-4 py-3 text-right">
                      <Link
                        href={`/repos/${sc.repository_id}/scenarios/${sc.id}`}
                        className="rounded-lg bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-600 hover:bg-sky-500/25 dark:text-sky-300"
                      >
                        Open →
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
