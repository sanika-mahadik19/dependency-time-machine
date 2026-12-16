"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type {
  PortfolioScenario,
  RepositoryDetail,
  RepositorySummary,
  ScenarioDetail,
} from "@/lib/types";

export default function ComparisonsPage() {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [repoDetail, setRepoDetail] = useState<RepositoryDetail | null>(null);
  const [baseSnapId, setBaseSnapId] = useState("");
  const [targetSnapId, setTargetSnapId] = useState("");
  const [snapDiff, setSnapDiff] = useState<{
    added: Array<{ name: string; version: string | null }>;
    removed: Array<{ name: string; version: string | null }>;
    upgraded: Array<{ name: string; from_version: string; to_version: string }>;
    downgraded: Array<{ name: string; from_version: string; to_version: string }>;
    unchanged_count: number;
  } | null>(null);

  const [allScenarios, setAllScenarios] = useState<PortfolioScenario[]>([]);
  const [selectedScenarioIds, setSelectedScenarioIds] = useState<string[]>([]);
  const [comparedScenarios, setComparedScenarios] = useState<
    Array<{
      scenario: ScenarioDetail;
      test_runs: Array<{
        run_role: string;
        exit_code: number;
        passed_count: number;
        failed_count: number;
        unexecuted_count: number;
      }>;
    }>
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([dtmApi.listRepositories(), dtmApi.listPortfolioScenarios()])
      .then(([repoRes, scRes]) => {
        setRepos(repoRes.items);
        if (repoRes.items[0]) setSelectedRepoId(repoRes.items[0].id);
        setAllScenarios(scRes);
        if (scRes.length >= 2) {
          setSelectedScenarioIds([scRes[0].id, scRes[1].id]);
        } else if (scRes.length === 1) {
          setSelectedScenarioIds([scRes[0].id]);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load comparison data"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!selectedRepoId) return;
    dtmApi
      .getRepository(selectedRepoId)
      .then((detail) => {
        setRepoDetail(detail);
        if (detail.snapshots.length >= 2) {
          setBaseSnapId(detail.snapshots[1].id);
          setTargetSnapId(detail.snapshots[0].id);
        } else if (detail.snapshots.length === 1) {
          setBaseSnapId(detail.snapshots[0].id);
          setTargetSnapId(detail.snapshots[0].id);
        } else {
          setBaseSnapId("");
          setTargetSnapId("");
        }
      })
      .catch(() => setRepoDetail(null));
  }, [selectedRepoId]);

  useEffect(() => {
    if (!baseSnapId || !targetSnapId) {
      setSnapDiff(null);
      return;
    }
    dtmApi
      .diffSnapshots(baseSnapId, targetSnapId)
      .then(setSnapDiff)
      .catch(() => setSnapDiff(null));
  }, [baseSnapId, targetSnapId]);

  useEffect(() => {
    if (!selectedScenarioIds.length) {
      setComparedScenarios([]);
      return;
    }
    dtmApi
      .compareScenarios(selectedScenarioIds)
      .then((res) => setComparedScenarios(res.scenarios))
      .catch(() => setComparedScenarios([]));
  }, [selectedScenarioIds]);

  const toggleScenario = (id: string) => {
    setSelectedScenarioIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev.slice(-3), id]
    );
  };

  if (loading) {
    return <PanelSkeleton height="h-80" />;
  }

  return (
    <div className="space-y-8">
      <div className="grid items-center gap-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-3">
        <div className="md:col-span-2 space-y-2">
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            Snapshot &amp; Scenario Comparisons
          </h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Inspect added, removed, upgraded, and downgraded packages across snapshots, and compare
            sandbox pass/fail regressions across upgrade scenarios.
          </p>
        </div>
        <div className="flex justify-end">
          <Image
            src="/images/upgrade-intelligence.svg"
            alt="Baseline vs upgraded test diff and package comparison diagram"
            width={280}
            height={140}
            unoptimized
            className="rounded-xl border border-slate-800/40"
          />
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      {/* Snapshot Diff */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Snapshot Version Diff
          </h2>
          {selectedRepoId && (
            <Link
              href={`/repos/${selectedRepoId}/compare`}
              className="text-xs font-medium text-sky-500 hover:text-sky-400"
            >
              Open repo visual graph diff →
            </Link>
          )}
        </div>

        <div className="grid gap-3 md:grid-cols-3">
          <select
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {repos.length === 0 && <option value="">No repositories</option>}
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>

          <select
            value={baseSnapId}
            onChange={(e) => setBaseSnapId(e.target.value)}
            disabled={!repoDetail?.snapshots.length}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {(repoDetail?.snapshots ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                Base: {s.commit_sha.slice(0, 8)}
              </option>
            ))}
          </select>

          <select
            value={targetSnapId}
            onChange={(e) => setTargetSnapId(e.target.value)}
            disabled={!repoDetail?.snapshots.length}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {(repoDetail?.snapshots ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                Target: {s.commit_sha.slice(0, 8)}
              </option>
            ))}
          </select>
        </div>

        {snapDiff ? (
          <div className="grid gap-4 pt-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4">
              <div className="text-xs font-semibold uppercase text-emerald-500">
                Added ({snapDiff.added.length})
              </div>
              <ul className="mt-2 space-y-1 text-xs font-mono">
                {snapDiff.added.length === 0 ? (
                  <li className="text-slate-500">None</li>
                ) : (
                  snapDiff.added.slice(0, 8).map((a) => (
                    <li key={a.name}>
                      + {a.name} ({a.version || "—"})
                    </li>
                  ))
                )}
              </ul>
            </div>

            <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
              <div className="text-xs font-semibold uppercase text-amber-500">
                Upgraded ({snapDiff.upgraded.length})
              </div>
              <ul className="mt-2 space-y-1 text-xs font-mono">
                {snapDiff.upgraded.length === 0 ? (
                  <li className="text-slate-500">None</li>
                ) : (
                  snapDiff.upgraded.slice(0, 8).map((u) => (
                    <li key={u.name}>
                      {u.name}: {u.from_version} → {u.to_version}
                    </li>
                  ))
                )}
              </ul>
            </div>

            <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4">
              <div className="text-xs font-semibold uppercase text-rose-500">
                Removed / Downgraded ({snapDiff.removed.length + snapDiff.downgraded.length})
              </div>
              <ul className="mt-2 space-y-1 text-xs font-mono">
                {snapDiff.removed.length + snapDiff.downgraded.length === 0 ? (
                  <li className="text-slate-500">None</li>
                ) : (
                  <>
                    {snapDiff.removed.slice(0, 4).map((r) => (
                      <li key={r.name}>
                        - {r.name} ({r.version || "—"})
                      </li>
                    ))}
                    {snapDiff.downgraded.slice(0, 4).map((d) => (
                      <li key={d.name}>
                        {d.name}: {d.from_version} → {d.to_version}
                      </li>
                    ))}
                  </>
                )}
              </ul>
            </div>

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
              <div className="text-xs font-semibold uppercase text-slate-500 dark:text-slate-400">
                Unchanged Packages
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900 dark:text-white">
                {snapDiff.unchanged_count}
              </div>
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Select a repository with snapshots to diff dependency versions.
          </p>
        )}
      </section>

      {/* Scenario Comparison */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
        <div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Side-by-Side Scenario Comparison
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Select up to 4 scenarios to compare risk levels and baseline vs upgraded sandbox test runs.
          </p>
        </div>

        {allScenarios.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">
            No upgrade scenarios created yet.
          </p>
        ) : (
          <>
            <div className="flex flex-wrap gap-2">
              {allScenarios.map((sc) => {
                const selected = selectedScenarioIds.includes(sc.id);
                return (
                  <button
                    key={sc.id}
                    type="button"
                    onClick={() => toggleScenario(sc.id)}
                    className={`rounded-xl border px-3 py-1.5 text-xs font-medium transition ${
                      selected
                        ? "border-sky-500 bg-sky-500/15 text-sky-600 dark:text-sky-300"
                        : "border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                    }`}
                  >
                    {sc.repository_name}: {sc.name}
                  </button>
                );
              })}
            </div>

            {comparedScenarios.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800 dark:text-slate-400">
                    <tr>
                      <th className="px-4 py-2">Scenario</th>
                      <th className="px-4 py-2">Targets</th>
                      <th className="px-4 py-2">Static Risk</th>
                      <th className="px-4 py-2">Observed Risk</th>
                      <th className="px-4 py-2">Sandbox Test Runs</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                    {comparedScenarios.map(({ scenario, test_runs }) => (
                      <tr key={scenario.id}>
                        <td className="px-4 py-3 font-medium">
                          <Link
                            href={`/repos/${scenario.repository_id}/scenarios/${scenario.id}`}
                            className="text-sky-500 hover:underline"
                          >
                            {scenario.name}
                          </Link>
                        </td>
                        <td className="px-4 py-3 font-mono text-xs">
                          {Object.entries(scenario.target_packages)
                            .map(([k, v]) => `${k}${v}`)
                            .join(", ")}
                        </td>
                        <td className="px-4 py-3 uppercase text-xs">
                          {scenario.static_risk_level ?? "—"} ({scenario.static_risk_score ?? 0})
                        </td>
                        <td className="px-4 py-3 uppercase text-xs">
                          {scenario.observed_risk_level ?? "not run"}
                        </td>
                        <td className="px-4 py-3 text-xs">
                          {test_runs.length === 0 ? (
                            <span className="text-slate-500">Not executed</span>
                          ) : (
                            <div className="flex flex-wrap gap-2">
                              {test_runs.map((tr) => (
                                <span
                                  key={tr.run_role}
                                  className={`rounded px-2 py-0.5 ${
                                    tr.exit_code === 0
                                      ? "bg-emerald-500/15 text-emerald-500"
                                      : "bg-rose-500/15 text-rose-500"
                                  }`}
                                >
                                  {tr.run_role}: {tr.passed_count} pass / {tr.failed_count} fail
                                </span>
                              ))}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
