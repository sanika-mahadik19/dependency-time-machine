"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { dtmApi } from "@/lib/api-client";
import type { RepositoryDetail, ScenarioDetail } from "@/lib/types";

export default function RepoOverviewPage() {
  const { repoId } = useParams<{ repoId: string }>();
  const router = useRouter();
  const [repo, setRepo] = useState<RepositoryDetail | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioDetail[]>([]);
  const [pkgName, setPkgName] = useState("");
  const [targetSpec, setTargetSpec] = useState("");
  const [scenarioName, setScenarioName] = useState("");
  const [creatingScenario, setCreatingScenario] = useState(false);
  const [scenarioError, setScenarioError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void Promise.all([
      dtmApi.getRepository(repoId),
      dtmApi.listScenarios(repoId),
    ])
      .then(([repository, repositoryScenarios]) => {
        if (active) {
          setRepo(repository);
          setScenarios(repositoryScenarios);
        }
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Failed to load repository.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [repoId]);

  const latestSnap = repo?.snapshots?.[0];

  const handleCreateScenario = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!latestSnap) return;
    setScenarioError(null);
    setCreatingScenario(true);
    try {
      const created = await dtmApi.createScenario(repoId, {
        base_snapshot_id: latestSnap.id,
        name: scenarioName || `Upgrade ${pkgName.trim()} ${targetSpec.trim()}`,
        target_packages: { [pkgName.trim()]: targetSpec.trim() },
      });
      router.push(`/repos/${repoId}/scenarios/${created.id}`);
    } catch (cause) {
      setScenarioError(cause instanceof Error ? cause.message : "Failed to create scenario.");
    } finally {
      setCreatingScenario(false);
    }
  };

  if (loading) {
    return <div className="text-sm text-slate-400">Loading repository...</div>;
  }
  if (error || !repo) {
    return (
      <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
        {error || "Repository was not found."}
      </div>
    );
  }

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">{repo.name}</h1>
          <p className="text-sm text-slate-400">
            {repo.source_uri} • {repo.snapshots.length} snapshot(s)
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          {latestSnap && (
            <>
              <Link
                href={`/repos/${repoId}/graph?snapshot=${latestSnap.id}`}
                className="rounded-lg border border-sky-500/40 bg-sky-500/15 px-4 py-2 text-sm text-sky-300 hover:bg-sky-500/25"
              >
                Open Temporal Graph
              </Link>
              <Link
                href={`/repos/${repoId}/compare?snapshot=${latestSnap.id}`}
                className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm text-slate-200 hover:border-slate-500"
              >
                Compare Package Versions
              </Link>
            </>
          )}
          {scenarios.length >= 2 && (
            <Link
              href={`/repos/${repoId}/scenarios`}
              className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm text-slate-200 hover:border-slate-500"
            >
              Compare Scenarios ({scenarios.length})
            </Link>
          )}
        </div>
      </div>

      {scenarioError && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {scenarioError}
        </div>
      )}

      {latestSnap && (
        <form
          onSubmit={handleCreateScenario}
          className="grid gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-5 md:grid-cols-4"
        >
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            placeholder="Scenario name (optional)"
            value={scenarioName}
            onChange={(e) => setScenarioName(e.target.value)}
          />
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            placeholder="Package (e.g. pydantic)"
            value={pkgName}
            onChange={(e) => setPkgName(e.target.value)}
            required
          />
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            placeholder="Target specifier (e.g. ==2.8.2)"
            value={targetSpec}
            onChange={(e) => setTargetSpec(e.target.value)}
            required
          />
          <button
            type="submit"
            disabled={creatingScenario}
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            {creatingScenario ? "Evaluating..." : "Evaluate Static Risk & Create Scenario"}
          </button>
        </form>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Snapshots</h2>
        <div className="overflow-hidden rounded-xl border border-slate-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900 text-xs uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">Commit</th>
                <th className="px-4 py-3">Packages</th>
                <th className="px-4 py-3">API Usages</th>
                <th className="px-4 py-3">OSV Advisories</th>
                <th className="px-4 py-3">Resolution</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800 bg-slate-950/60">
              {repo.snapshots.map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-3 font-mono text-xs text-sky-300">
                    {s.commit_sha.slice(0, 10)}
                  </td>
                  <td className="px-4 py-3">
                    {typeof s.stats.node_count === "number" ? s.stats.node_count : 0}
                  </td>
                  <td className="px-4 py-3">
                    {typeof s.stats.api_usage_count === "number" ? s.stats.api_usage_count : 0}
                  </td>
                  <td className="px-4 py-3">
                    {typeof s.stats.vulnerability_count === "number"
                      ? s.stats.vulnerability_count
                      : 0}
                  </td>
                  <td className="px-4 py-3">
                    {s.stats.resolution_success === true
                      ? "Complete"
                      : s.stats.resolution_success === false
                        ? `Incomplete (${typeof s.stats.unresolved_count === "number" ? s.stats.unresolved_count : 0} unresolved)`
                        : "Not reported"}
                  </td>
                </tr>
              ))}
              {repo.snapshots.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-slate-400">
                    No snapshots are available yet. Check the ingestion job status on the dashboard.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Upgrade Scenarios</h2>
        <div className="grid gap-3">
          {scenarios.map((sc) => (
            <Link
              key={sc.id}
              href={`/repos/${repoId}/scenarios/${sc.id}`}
              className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900/50 p-4 hover:border-sky-500/50"
            >
              <div>
                <div className="font-medium text-white">{sc.name}</div>
                <div className="text-xs text-slate-400">
                  Targets: {JSON.stringify(sc.target_packages)}
                </div>
              </div>
              <div className="flex gap-3 text-xs">
                <span className="rounded border border-slate-700 px-2 py-1">
                  Static: {sc.static_risk_level ?? "—"} ({sc.static_risk_score ?? 0} pts)
                </span>
                <span className="rounded border border-slate-700 px-2 py-1">
                  Observed: {sc.observed_risk_level ?? "pending"}
                </span>
              </div>
            </Link>
          ))}
          {scenarios.length === 0 && (
            <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">
              No upgrade scenarios have been created for this repository.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
