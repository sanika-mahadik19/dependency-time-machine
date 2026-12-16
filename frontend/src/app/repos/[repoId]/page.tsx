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
  const [commitShaInput, setCommitShaInput] = useState("");
  const [creatingSnap, setCreatingSnap] = useState(false);
  const [snapMsg, setSnapMsg] = useState<string | null>(null);
  const [vulns, setVulns] = useState<
    Array<{
      id: string;
      package_name: string;
      advisory_id: string;
      severity: string;
      fixed_versions: string[];
      summary: string;
    }>
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadRepoData = async () => {
    const [repository, repositoryScenarios] = await Promise.all([
      dtmApi.getRepository(repoId),
      dtmApi.listScenarios(repoId),
    ]);
    setRepo(repository);
    setScenarios(repositoryScenarios);
    if (repository.snapshots[0]) {
      const v = await dtmApi.listSnapshotVulnerabilities(repository.snapshots[0].id);
      setVulns(v);
    }
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void Promise.all([
      dtmApi.getRepository(repoId),
      dtmApi.listScenarios(repoId),
    ])
      .then(async ([repository, repositoryScenarios]) => {
        if (!active) return;
        setRepo(repository);
        setScenarios(repositoryScenarios);
        if (repository.snapshots[0]) {
          const v = await dtmApi.listSnapshotVulnerabilities(repository.snapshots[0].id);
          if (active) setVulns(v);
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

  const handleCreateSnapshot = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!commitShaInput.trim()) return;
    setScenarioError(null);
    setSnapMsg(null);
    setCreatingSnap(true);
    try {
      const res = await dtmApi.createSnapshots(repoId, [commitShaInput.trim()]);
      setSnapMsg(`Snapshot job ${res.job_id} (${res.status}). Polling...`);
      const poll = setInterval(async () => {
        const job = await dtmApi.getJob(res.job_id);
        setSnapMsg(`Snapshot job (${job.status}) — ${job.current_step || "queued"}`);
        if (job.status === "completed" || job.status === "failed") {
          clearInterval(poll);
          setCreatingSnap(false);
          if (job.status === "failed" && job.error_message) {
            setScenarioError(job.error_message);
          } else {
            setCommitShaInput("");
            await loadRepoData();
          }
        }
      }, 2000);
    } catch (cause) {
      setCreatingSnap(false);
      setScenarioError(cause instanceof Error ? cause.message : "Failed to create snapshot.");
    }
  };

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

      {latestSnap && Object.keys(latestSnap.manifest_hashes || {}).length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-3 text-xs">
          <span className="font-semibold text-slate-300">Detected Manifests:</span>
          {Object.keys(latestSnap.manifest_hashes).map((manifest) => (
            <span
              key={manifest}
              className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 font-mono text-sky-300"
            >
              {manifest}
            </span>
          ))}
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
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold text-white">Snapshots</h2>
          {repo.source_type !== "zip_upload" && (
            <form onSubmit={handleCreateSnapshot} className="flex items-center gap-2">
              <input
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                placeholder="Commit SHA or branch (e.g. main)"
                value={commitShaInput}
                onChange={(e) => setCommitShaInput(e.target.value)}
                required
              />
              <button
                type="submit"
                disabled={creatingSnap}
                className="rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs text-sky-300 hover:bg-sky-500/25 disabled:opacity-50"
              >
                {creatingSnap ? "Snapshotting..." : "Create Snapshot"}
              </button>
            </form>
          )}
        </div>
        {snapMsg && <p className="text-xs text-sky-300">{snapMsg}</p>}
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
        <h2 className="text-lg font-semibold text-white">
          Latest Snapshot OSV Vulnerabilities ({vulns.length})
        </h2>
        {latestSnap?.stats.vulnerability_data_status === "unavailable" && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
            OSV vulnerability lookup was unavailable during ingestion; do not assume packages are vulnerability-free.
          </div>
        )}
        {vulns.length === 0 ? (
          <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">
            No OSV advisories matched resolved packages in the latest snapshot.
          </p>
        ) : (
          <div className="grid gap-2">
            {vulns.map((v) => (
              <div key={v.id} className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-mono font-semibold text-rose-300">
                    {v.package_name} — {v.advisory_id}
                  </span>
                  <span className="rounded bg-rose-500/20 px-2 py-0.5 uppercase text-rose-200">
                    {v.severity}
                  </span>
                </div>
                <p className="mt-1 text-slate-300">{v.summary}</p>
                {v.fixed_versions.length > 0 && (
                  <p className="mt-1 text-emerald-300">Fixed in: {v.fixed_versions.join(", ")}</p>
                )}
              </div>
            ))}
          </div>
        )}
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
