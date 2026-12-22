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
  ScenarioDependencyDiffResponse,
  ScenarioDetail,
} from "@/lib/types";

type DiffChangeFilter = "all" | "added" | "removed" | "upgraded" | "downgraded" | "unchanged";

interface UnifiedDiffRow {
  name: string;
  old_version: string | null;
  new_version: string | null;
  change_type: "added" | "removed" | "upgraded" | "downgraded" | "unchanged";
  is_direct: boolean;
  advisories: string[];
}

export default function ComparisonsPage() {
  const [mode, setMode] = useState<"snapshot_vs_snapshot" | "snapshot_vs_scenario">(
    "snapshot_vs_snapshot"
  );
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [repoDetail, setRepoDetail] = useState<RepositoryDetail | null>(null);
  const [baseSnapId, setBaseSnapId] = useState("");
  const [targetSnapId, setTargetSnapId] = useState("");
  const [snapDiff, setSnapDiff] = useState<{
    added: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
    removed: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
    upgraded: Array<{ name: string; from_version: string; to_version: string; is_direct?: boolean; advisories?: string[] }>;
    downgraded: Array<{ name: string; from_version: string; to_version: string; is_direct?: boolean; advisories?: string[] }>;
    unchanged: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
    unchanged_count: number;
    identical: boolean;
  } | null>(null);

  const [allScenarios, setAllScenarios] = useState<PortfolioScenario[]>([]);
  const [selectedScenarioIdForDiff, setSelectedScenarioIdForDiff] = useState("");
  const [scenarioDiff, setScenarioDiff] = useState<ScenarioDependencyDiffResponse | null>(null);
  const [search, setSearch] = useState("");
  const [changeFilter, setChangeFilter] = useState<DiffChangeFilter>("all");
  const [includeUnchanged, setIncludeUnchanged] = useState(false);

  const [selectedScenarioIds, setSelectedScenarioIds] = useState<string[]>([]);
  const [comparedScenarios, setComparedScenarios] = useState<
    Array<{
      scenario: ScenarioDetail;
      test_runs: Array<{
        id?: string;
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
    let active = true;
    Promise.all([dtmApi.listRepositories(), dtmApi.listPortfolioScenarios()])
      .then(([repoRes, scRes]) => {
        if (!active) return;
        setRepos(repoRes.items);
        if (repoRes.items[0]) setSelectedRepoId(repoRes.items[0].id);
        setAllScenarios(scRes);
        if (scRes[0]) setSelectedScenarioIdForDiff(scRes[0].id);
        if (scRes.length >= 2) {
          setSelectedScenarioIds([scRes[0].id, scRes[1].id]);
        } else if (scRes.length === 1) {
          setSelectedScenarioIds([scRes[0].id]);
        }
        setError(null);
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load comparison data");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!selectedRepoId) return;
    let active = true;
    dtmApi
      .getRepository(selectedRepoId)
      .then((detail) => {
        if (!active) return;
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
      .catch((err) => {
        if (!active) return;
        setRepoDetail(null);
        setBaseSnapId("");
        setTargetSnapId("");
        setError(err instanceof Error ? err.message : "Failed to load repository snapshots");
      });
    return () => {
      active = false;
    };
  }, [selectedRepoId]);

  useEffect(() => {
    if (mode !== "snapshot_vs_snapshot" || !baseSnapId || !targetSnapId) {
      setSnapDiff(null);
      return;
    }
    let active = true;
    dtmApi
      .diffSnapshots(baseSnapId, targetSnapId)
      .then((data) => {
        if (!active) return;
        setSnapDiff(data);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setSnapDiff(null);
        setError(err instanceof Error ? err.message : "Failed to diff snapshots");
      });
    return () => {
      active = false;
    };
  }, [mode, baseSnapId, targetSnapId]);

  useEffect(() => {
    if (mode !== "snapshot_vs_scenario" || !selectedScenarioIdForDiff) {
      setScenarioDiff(null);
      return;
    }
    let active = true;
    dtmApi
      .getScenarioDiff(selectedScenarioIdForDiff)
      .then((data) => {
        if (!active) return;
        setScenarioDiff(data);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setScenarioDiff(null);
        setError(err instanceof Error ? err.message : "Failed to load scenario diff");
      });
    return () => {
      active = false;
    };
  }, [mode, selectedScenarioIdForDiff]);

  useEffect(() => {
    if (!selectedScenarioIds.length) {
      setComparedScenarios([]);
      return;
    }
    let active = true;
    dtmApi
      .compareScenarios(selectedScenarioIds)
      .then((res) => {
        if (!active) return;
        setComparedScenarios(res.scenarios);
      })
      .catch((err) => {
        if (!active) return;
        setComparedScenarios([]);
        setError(err instanceof Error ? err.message : "Failed to compare selected scenarios");
      });
    return () => {
      active = false;
    };
  }, [selectedScenarioIds]);

  const toggleScenario = (id: string) => {
    setSelectedScenarioIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev.slice(-3), id]
    );
  };

  if (loading) return <PanelSkeleton height="h-80" />;

  const unifiedRows: UnifiedDiffRow[] = [];
  if (mode === "snapshot_vs_snapshot" && snapDiff) {
    for (const a of snapDiff.added) {
      unifiedRows.push({
        name: a.name,
        old_version: null,
        new_version: a.version,
        change_type: "added",
        is_direct: Boolean(a.is_direct),
        advisories: a.advisories || [],
      });
    }
    for (const u of snapDiff.upgraded) {
      unifiedRows.push({
        name: u.name,
        old_version: u.from_version,
        new_version: u.to_version,
        change_type: "upgraded",
        is_direct: Boolean(u.is_direct),
        advisories: u.advisories || [],
      });
    }
    for (const d of snapDiff.downgraded) {
      unifiedRows.push({
        name: d.name,
        old_version: d.from_version,
        new_version: d.to_version,
        change_type: "downgraded",
        is_direct: Boolean(d.is_direct),
        advisories: d.advisories || [],
      });
    }
    for (const r of snapDiff.removed) {
      unifiedRows.push({
        name: r.name,
        old_version: r.version,
        new_version: null,
        change_type: "removed",
        is_direct: Boolean(r.is_direct),
        advisories: r.advisories || [],
      });
    }
    for (const un of snapDiff.unchanged) {
      unifiedRows.push({
        name: un.name,
        old_version: un.version,
        new_version: un.version,
        change_type: "unchanged",
        is_direct: Boolean(un.is_direct),
        advisories: un.advisories || [],
      });
    }
  } else if (mode === "snapshot_vs_scenario" && scenarioDiff) {
    const pushRows = (
      items: ScenarioDependencyDiffResponse["added"],
      changeType: UnifiedDiffRow["change_type"]
    ) => {
      for (const item of items) {
        unifiedRows.push({
          name: item.name,
          old_version: item.old_version,
          new_version: item.new_version,
          change_type: changeType,
          is_direct: item.is_direct,
          advisories: item.baseline_advisories || [],
        });
      }
    };
    pushRows(scenarioDiff.added, "added");
    pushRows(scenarioDiff.upgraded, "upgraded");
    pushRows(scenarioDiff.downgraded, "downgraded");
    pushRows(scenarioDiff.removed, "removed");
    pushRows(scenarioDiff.unchanged, "unchanged");
  }

  const filteredRows = unifiedRows.filter((row) => {
    if (!includeUnchanged && changeFilter === "all" && row.change_type === "unchanged") {
      return false;
    }
    if (changeFilter !== "all" && row.change_type !== changeFilter) return false;
    if (search.trim() && !row.name.toLowerCase().includes(search.trim().toLowerCase())) return false;
    return true;
  });

  const vulnSummary = (() => {
    if (mode === "snapshot_vs_scenario" && scenarioDiff) {
      const baselineAdvisories = new Set<string>();
      for (const group of [
        scenarioDiff.added,
        scenarioDiff.removed,
        scenarioDiff.upgraded,
        scenarioDiff.downgraded,
        scenarioDiff.unchanged,
      ]) {
        for (const item of group) {
          for (const adv of item.baseline_advisories || []) baselineAdvisories.add(adv);
        }
      }
      const proposedIds = new Set(scenarioDiff.proposed_vulnerabilities.map((v) => v.advisory_id));
      const newlyIntroduced = scenarioDiff.proposed_vulnerabilities.filter(
        (v) => !baselineAdvisories.has(v.advisory_id)
      ).length;
      const existing = scenarioDiff.proposed_vulnerabilities.filter((v) =>
        baselineAdvisories.has(v.advisory_id)
      ).length;
      const fixed = [...baselineAdvisories].filter((id) => !proposedIds.has(id)).length;
      return { newlyIntroduced, existing, fixed };
    }
    if (mode === "snapshot_vs_snapshot" && snapDiff) {
      const baselineIds = new Set<string>();
      for (const item of [...snapDiff.removed, ...snapDiff.unchanged]) {
        for (const adv of item.advisories || []) baselineIds.add(adv);
      }
      const targetIds = new Set<string>();
      for (const item of [
        ...snapDiff.added,
        ...snapDiff.upgraded,
        ...snapDiff.downgraded,
        ...snapDiff.unchanged,
      ]) {
        for (const adv of item.advisories || []) targetIds.add(adv);
      }
      const newlyIntroduced = [...targetIds].filter((id) => !baselineIds.has(id)).length;
      const existing = [...targetIds].filter((id) => baselineIds.has(id)).length;
      const fixed = [...baselineIds].filter((id) => !targetIds.has(id)).length;
      return { newlyIntroduced, existing, fixed };
    }
    return null;
  })();

  const countByType = {
    added: unifiedRows.filter((r) => r.change_type === "added").length,
    upgraded: unifiedRows.filter((r) => r.change_type === "upgraded").length,
    downgraded: unifiedRows.filter((r) => r.change_type === "downgraded").length,
    removed: unifiedRows.filter((r) => r.change_type === "removed").length,
    unchanged: unifiedRows.filter((r) => r.change_type === "unchanged").length,
  };

  return (
    <div className="space-y-8">
      <div className="grid items-center gap-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-3">
        <div className="space-y-2 md:col-span-2">
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            Snapshot &amp; Scenario Comparisons
          </h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Compare two repository snapshots OR compare a baseline snapshot against an Upgrade
            Scenario&apos;s resolved packages with risk and direct/transitive metadata.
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
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500"
        >
          {error}
        </div>
      )}

      {/* Main Comparison Workbench */}
      <section className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setMode("snapshot_vs_snapshot")}
              className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
                mode === "snapshot_vs_snapshot"
                  ? "bg-sky-500 text-slate-950"
                  : "border border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300"
              }`}
            >
              Snapshot vs Snapshot
            </button>
            <button
              type="button"
              onClick={() => setMode("snapshot_vs_scenario")}
              className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
                mode === "snapshot_vs_scenario"
                  ? "bg-sky-500 text-slate-950"
                  : "border border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300"
              }`}
            >
              Baseline vs Upgrade Scenario
            </button>
          </div>
          {selectedRepoId && (
            <Link
              href={`/repos/${selectedRepoId}/compare`}
              className="text-xs font-medium text-sky-500 hover:text-sky-400"
            >
              Open repo package comparison →
            </Link>
          )}
        </div>

        {mode === "snapshot_vs_snapshot" ? (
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
        ) : (
          <select
            value={selectedScenarioIdForDiff}
            onChange={(e) => setSelectedScenarioIdForDiff(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {allScenarios.length === 0 && <option value="">No upgrade scenarios yet</option>}
            {allScenarios.map((sc) => (
              <option key={sc.id} value={sc.id}>
                {sc.repository_name}: {sc.name} (
                {Object.entries(sc.target_packages)
                  .map(([k, v]) => `${k}${v}`)
                  .join(", ")}
                )
              </option>
            ))}
          </select>
        )}

        {mode === "snapshot_vs_snapshot" && snapDiff?.identical && (
          <div className="rounded-xl border border-sky-500/30 bg-sky-500/10 px-4 py-2.5 text-xs text-sky-600 dark:text-sky-300">
            Selected snapshots have identical dependency versions ({snapDiff.unchanged_count}{" "}
            unchanged packages).
          </div>
        )}

        {/* Summary Counters & Filters */}
        {unifiedRows.length > 0 && (
          <>
            {vulnSummary && (
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-rose-400">
                  Newly introduced vulns: <strong>{vulnSummary.newlyIntroduced}</strong>
                </span>
                <span className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-amber-400">
                  Existing vulns: <strong>{vulnSummary.existing}</strong>
                </span>
                <span className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-400">
                  Fixed / removed vulns: <strong>{vulnSummary.fixed}</strong>
                </span>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2">
              {(
                [
                  ["all", `Changed (${countByType.added + countByType.upgraded + countByType.downgraded + countByType.removed})`],
                  ["added", `Added (${countByType.added})`],
                  ["upgraded", `Upgraded (${countByType.upgraded})`],
                  ["downgraded", `Downgraded (${countByType.downgraded})`],
                  ["removed", `Removed (${countByType.removed})`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setChangeFilter(key)}
                  className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${
                    changeFilter === key
                      ? "bg-sky-500 text-slate-950"
                      : "border border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300"
                  }`}
                >
                  {label}
                </button>
              ))}
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-600 dark:border-slate-700 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={includeUnchanged || changeFilter === "unchanged"}
                  onChange={(e) => {
                    setIncludeUnchanged(e.target.checked);
                    if (!e.target.checked && changeFilter === "unchanged") {
                      setChangeFilter("all");
                    }
                  }}
                />
                Show unchanged ({countByType.unchanged})
              </label>
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search package name..."
                className="ml-auto min-w-[200px] rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500 dark:border-slate-800 dark:bg-slate-950/80 dark:text-slate-400">
                  <tr>
                    <th className="px-4 py-2.5">Package</th>
                    <th className="px-4 py-2.5">Scope</th>
                    <th className="px-4 py-2.5">Old Version</th>
                    <th className="px-4 py-2.5">New Version</th>
                    <th className="px-4 py-2.5">Change</th>
                    <th className="px-4 py-2.5">Advisories / Risk</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {filteredRows.map((row) => (
                    <tr key={`${row.change_type}-${row.name}`}>
                      <td className="px-4 py-2.5 font-mono font-semibold text-slate-900 dark:text-white">
                        {row.name}
                      </td>
                      <td className="px-4 py-2.5 text-slate-500">
                        {row.is_direct ? "Direct" : "Transitive"}
                      </td>
                      <td className="px-4 py-2.5 font-mono">{row.old_version || "—"}</td>
                      <td className="px-4 py-2.5 font-mono">{row.new_version || "—"}</td>
                      <td className="px-4 py-2.5 uppercase font-semibold">
                        <span
                          className={`rounded px-2 py-0.5 ${
                            row.change_type === "added"
                              ? "bg-emerald-500/20 text-emerald-500"
                              : row.change_type === "upgraded"
                                ? "bg-amber-500/20 text-amber-500"
                                : row.change_type === "removed" || row.change_type === "downgraded"
                                  ? "bg-rose-500/20 text-rose-500"
                                  : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                          }`}
                        >
                          {row.change_type}
                        </span>
                      </td>
                      <td className="px-4 py-2.5">
                        {row.advisories.length > 0 ? (
                          <span className="rounded bg-rose-500/20 px-2 py-0.5 font-mono text-rose-500">
                            {row.advisories.join(", ")}
                          </span>
                        ) : (
                          <span className="text-slate-400">None flagged</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>

      {/* Scenario Comparison Matrix */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
        <div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Side-by-Side Scenario Comparison Matrix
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
                      <th className="px-4 py-2">Package</th>
                      <th className="px-4 py-2">Target Version</th>
                      <th className="px-4 py-2">Static Risk</th>
                      <th className="px-4 py-2">Observed Risk</th>
                      <th className="px-4 py-2">Baseline Tests</th>
                      <th className="px-4 py-2">Upgraded Tests</th>
                      <th className="px-4 py-2">Final Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                    {comparedScenarios.map(({ scenario, test_runs }) => {
                      const entries = Object.entries(scenario.target_packages);
                      const packagesLabel = entries.map(([k]) => k).join(", ") || "—";
                      const versionsLabel = entries.map(([, v]) => v).join(", ") || "—";
                      const baseRun = test_runs.find((r) => r.run_role === "baseline");
                      const upgRun = test_runs.find((r) => r.run_role === "upgraded");
                      return (
                        <tr key={scenario.id}>
                          <td className="px-4 py-3 font-medium">
                            <Link
                              href={`/repos/${scenario.repository_id}/scenarios/${scenario.id}`}
                              className="text-sky-500 hover:underline"
                            >
                              {scenario.name}
                            </Link>
                          </td>
                          <td className="px-4 py-3 font-mono text-xs">{packagesLabel}</td>
                          <td className="px-4 py-3 font-mono text-xs text-sky-400">{versionsLabel}</td>
                          <td className="px-4 py-3 text-xs uppercase">
                            {scenario.static_risk_level ?? "—"} ({scenario.static_risk_score ?? 0})
                          </td>
                          <td className="px-4 py-3 text-xs uppercase">
                            {scenario.observed_risk_level ?? "pending"}
                          </td>
                          <td className="px-4 py-3 text-xs">
                            {baseRun ? (
                              <span
                                className={`rounded px-2 py-0.5 ${
                                  baseRun.exit_code === 0
                                    ? "bg-emerald-500/15 text-emerald-500"
                                    : "bg-rose-500/15 text-rose-500"
                                }`}
                              >
                                {baseRun.passed_count} pass / {baseRun.failed_count} fail
                              </span>
                            ) : (
                              <span className="text-slate-500">Not run</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-xs">
                            {upgRun ? (
                              <span
                                className={`rounded px-2 py-0.5 ${
                                  upgRun.exit_code === 0
                                    ? "bg-emerald-500/15 text-emerald-500"
                                    : "bg-rose-500/15 text-rose-500"
                                }`}
                              >
                                {upgRun.passed_count} pass / {upgRun.failed_count} fail
                              </span>
                            ) : (
                              <span className="text-slate-500">Not run</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-xs uppercase font-medium">
                            {scenario.status}
                          </td>
                        </tr>
                      );
                    })}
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
