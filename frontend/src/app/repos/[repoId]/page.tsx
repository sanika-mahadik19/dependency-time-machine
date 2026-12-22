"use client";

import { useCallback, useEffect, useRef, useState } from "react";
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
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const loadRepoData = useCallback(async () => {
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
  }, [repoId]);

  useEffect(() => {
    return () => {
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
        pollIntervalRef.current = null;
      }
    };
  }, []);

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
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
      }
      pollIntervalRef.current = setInterval(async () => {
        try {
          const job = await dtmApi.getJob(res.job_id);
          setSnapMsg(`Snapshot job (${job.status}) — ${job.current_step || "queued"}`);
          if (job.status === "completed" || job.status === "failed") {
            if (pollIntervalRef.current) {
              clearInterval(pollIntervalRef.current);
              pollIntervalRef.current = null;
            }
            setCreatingSnap(false);
            if (job.status === "failed" && job.error_message) {
              setScenarioError(job.error_message);
            } else {
              setCommitShaInput("");
              await loadRepoData();
            }
          }
        } catch (cause) {
          if (pollIntervalRef.current) {
            clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
          }
          setCreatingSnap(false);
          setScenarioError(cause instanceof Error ? cause.message : "Failed polling snapshot job.");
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
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">{repo.name}</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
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

      {/* Compact Repository Summary */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
            <div className="text-[11px] text-slate-400">Ingestion Status</div>
            <div
              className={`mt-0.5 text-sm font-semibold ${
                !latestSnap
                  ? "text-amber-300"
                  : latestSnap.stats.resolution_success === true
                    ? "text-emerald-400"
                    : "text-amber-300"
              }`}
            >
              {!latestSnap
                ? "Pending"
                : latestSnap.stats.resolution_success === true
                  ? "Complete"
                  : "Partial"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
            <div className="text-[11px] text-slate-400">Total Dependencies</div>
            <div className="mt-0.5 text-lg font-bold text-white">
              {typeof latestSnap?.stats.node_count === "number" ? latestSnap.stats.node_count : 0}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
            <div className="text-[11px] text-slate-400">Vulnerable Packages</div>
            <div className="mt-0.5 text-lg font-bold text-rose-400">
              {new Set(vulns.map((v) => v.package_name)).size}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
            <div className="text-[11px] text-slate-400">Outdated Packages</div>
            <div className="mt-0.5 text-lg font-bold text-amber-400">
              {typeof latestSnap?.stats.outdated_count === "number"
                ? latestSnap.stats.outdated_count
                : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
            <div className="text-[11px] text-slate-400">Unresolved</div>
            <div className="mt-0.5 text-lg font-bold text-slate-200">
              {typeof latestSnap?.stats.unresolved_count === "number"
                ? latestSnap.stats.unresolved_count
                : 0}
            </div>
          </div>
        </div>

        <p className="text-xs text-slate-300">
          {!latestSnap
            ? "No snapshots analyzed yet. Check ingestion job status or create a snapshot below."
            : latestSnap.stats.resolution_success === true
              ? `Latest snapshot (${latestSnap.commit_sha.slice(0, 8)}) resolved ${
                  typeof latestSnap.stats.node_count === "number" ? latestSnap.stats.node_count : 0
                } dependencies with ${vulns.length} OSV advisory match${vulns.length === 1 ? "" : "es"}.`
              : `Latest snapshot (${latestSnap.commit_sha.slice(0, 8)}) completed with ${
                  typeof latestSnap.stats.unresolved_count === "number"
                    ? latestSnap.stats.unresolved_count
                    : 0
                } unresolved dependencies; review manifests or graph warnings if needed.`}
        </p>

        {latestSnap && Object.keys(latestSnap.manifest_hashes || {}).length > 0 && (
          <details className="text-xs text-slate-300">
            <summary className="cursor-pointer font-medium text-sky-300 hover:underline">
              Detected Manifests ({Object.keys(latestSnap.manifest_hashes).length})
            </summary>
            <div className="mt-2 flex flex-wrap gap-2">
              {Object.keys(latestSnap.manifest_hashes).map((manifest) => (
                <span
                  key={manifest}
                  className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 font-mono text-sky-300"
                >
                  {manifest}
                </span>
              ))}
            </div>
          </details>
        )}
      </section>

      {latestSnap && (
        <form
          onSubmit={handleCreateScenario}
          className="grid gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-5 md:grid-cols-4"
        >
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500"
            placeholder="Scenario name (optional)"
            value={scenarioName}
            onChange={(e) => setScenarioName(e.target.value)}
          />
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500"
            placeholder="Package (e.g. pydantic)"
            value={pkgName}
            onChange={(e) => setPkgName(e.target.value)}
            required
          />
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500"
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
        <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Upgrade Scenarios</h2>
        <div className="grid gap-3">
          {scenarios.map((sc) => {
            const targetSummary = Object.entries(sc.target_packages)
              .map(([pkg, spec]) => `${pkg}${spec}`)
              .join(", ");
            return (
              <Link
                key={sc.id}
                href={`/repos/${repoId}/scenarios/${sc.id}`}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-slate-200 hover:border-sky-500/50"
              >
                <div>
                  <div className="font-medium text-white">{sc.name}</div>
                  <div className="text-xs text-slate-400">
                    Target: <span className="font-mono text-sky-300">{targetSummary || "—"}</span> •{" "}
                    <span className="uppercase">{sc.status}</span>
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
            );
          })}
          {scenarios.length === 0 && (
            <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">
              No upgrade scenarios have been created for this repository.
            </p>
          )}
        </div>
      </section>

      <details className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
        <summary className="cursor-pointer text-sm font-semibold text-white">
          Vulnerability Details ({vulns.length} OSV advisor{vulns.length === 1 ? "y" : "ies"})
        </summary>
        <div className="mt-3 space-y-3">
          {latestSnap?.stats.resolution_success === false && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
              <strong>Incomplete dependency resolution:</strong>{" "}
              {Array.isArray(latestSnap.stats.resolution_failures) && latestSnap.stats.resolution_failures.length > 0
                ? String(latestSnap.stats.resolution_failures[0])
                : "One or more dependencies or manifests could not be fully resolved."}
            </div>
          )}
          {(latestSnap?.stats.vulnerability_data_status === "unavailable" ||
            latestSnap?.stats.vulnerability_data_status === "partial") && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
              OSV vulnerability lookup was incomplete or unavailable during ingestion; do not assume packages are vulnerability-free.
            </div>
          )}
          {vulns.length === 0 ? (
            <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">
              {latestSnap?.stats.vulnerability_data_status !== "available" ||
              latestSnap?.stats.resolution_success === false
                ? "Vulnerability scan was incomplete or resolution did not finish cleanly; zero advisories is not a verified clean result."
                : "No OSV advisories matched resolved packages in the latest snapshot."}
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
        </div>
      </details>

      <details className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
        <summary className="cursor-pointer text-sm font-semibold text-white">
          Snapshot History &amp; Manual Snapshot ({repo.snapshots.length})
        </summary>
        <div className="mt-3 space-y-3">
          {repo.source_type !== "zip_upload" && (
            <form onSubmit={handleCreateSnapshot} className="flex flex-wrap items-center gap-2">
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
              <tbody className="divide-y divide-slate-800 bg-slate-950/60 text-slate-200">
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
        </div>
      </details>
    </div>
  );
}
