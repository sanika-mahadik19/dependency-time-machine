"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  FolderGit2,
  Package,
  Plus,
  ShieldAlert,
} from "lucide-react";
import { DependencyTrendChart, RiskDistributionBar } from "@/components/charts";
import { CardSkeleton, PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { DashboardSummary } from "@/lib/types";

export default function OverviewDashboardPage() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    dtmApi
      .getDashboardSummary()
      .then((data) => {
        if (active) {
          setSummary(data);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load overview");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading) {
    return (
      <div className="space-y-6">
        <CardSkeleton count={4} />
        <CardSkeleton count={4} />
        <PanelSkeleton height="h-64" />
      </div>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className="rounded-2xl border border-rose-500/40 bg-rose-500/10 p-6 text-sm text-rose-600 dark:text-rose-200"
      >
        {error}
      </div>
    );
  }

  const kpis = [
    {
      label: "Repositories",
      value: summary?.repository_count ?? 0,
      hint: `${summary?.snapshot_count ?? 0} snapshots recorded`,
      icon: FolderGit2,
      tone: "text-sky-500",
    },
    {
      label: "Total Dependencies",
      value: summary?.total_dependencies ?? 0,
      hint: `${summary?.outdated_dependencies ?? 0} outdated direct packages`,
      icon: Package,
      tone: "text-indigo-500",
    },
    {
      label: "Vulnerable Packages",
      value: summary?.vulnerable_dependencies ?? 0,
      hint: `${summary?.critical_high_vulnerabilities ?? 0} critical / high alerts`,
      icon: ShieldAlert,
      tone: "text-rose-500",
    },
    {
      label: "Pending Approvals",
      value: summary?.pending_approvals ?? 0,
      hint: `${summary?.successful_scenarios ?? 0} completed scenarios`,
      icon: CheckCircle2,
      tone: "text-emerald-500",
    },
  ];

  const hasRepos = (summary?.repository_count ?? 0) > 0;

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Reliability &amp; Dependency Overview
          </h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Real-time portfolio telemetry from your ingested repositories, OSV scans, and sandbox runs.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link
            href="/repositories"
            className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-400"
          >
            <Plus className="h-4 w-4" />
            Add Repository
          </Link>
          <Link
            href="/vulnerabilities"
            className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            View Security Alerts
          </Link>
        </div>
      </div>

      {/* KPI Row */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {kpis.map((item) => {
          const Icon = item.icon;
          return (
            <div
              key={item.label}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  {item.label}
                </span>
                <Icon className={`h-5 w-5 ${item.tone}`} />
              </div>
              <div className="mt-3 text-3xl font-bold text-slate-900 dark:text-white">
                {item.value}
              </div>
              <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">{item.hint}</div>
            </div>
          );
        })}
      </div>

      {!hasRepos ? (
        <div className="grid items-center gap-6 rounded-2xl border border-slate-200 bg-white p-8 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-2">
          <div className="space-y-4">
            <span className="inline-flex items-center gap-2 rounded-full bg-sky-500/15 px-3 py-1 text-xs font-semibold text-sky-600 dark:text-sky-300">
              <Activity className="h-3.5 w-3.5" /> Ready for Ingestion
            </span>
            <h2 className="text-xl font-bold text-slate-900 dark:text-white">
              Connect your first Python repository
            </h2>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              Ingest a public GitHub URL (such as <code>https://github.com/psf/requests</code>), a
              ZIP archive, or an allowlisted local repository to generate dependency graphs, check
              OSV CVEs, and run sandboxed upgrade simulations.
            </p>
            <div className="flex flex-wrap gap-3 pt-1">
              <Link
                href="/repositories"
                className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 hover:bg-sky-400"
              >
                Connect Repository <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                href="/settings"
                className="inline-flex items-center gap-2 rounded-xl border border-slate-300 px-4 py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                View Sandbox Architecture
              </Link>
            </div>
          </div>
          <div className="flex justify-center">
            <Image
              src="/images/empty-workspace.svg"
              alt="Empty workspace dependency constellation ready for repository onboarding"
              width={360}
              height={220}
              unoptimized
              className="rounded-xl border border-slate-800/40 shadow-md"
            />
          </div>
        </div>
      ) : (
        <>
          {/* Secondary Operational Strip */}
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="flex items-center justify-between rounded-2xl border border-slate-200 bg-white px-5 py-4 dark:border-slate-800 dark:bg-slate-900/60">
              <div>
                <div className="text-xs text-slate-500 dark:text-slate-400">Outdated Direct Packages</div>
                <div className="text-xl font-bold text-amber-500">
                  {summary?.outdated_dependencies ?? 0}
                </div>
              </div>
              <Clock className="h-5 w-5 text-amber-500" />
            </div>
            <div className="flex items-center justify-between rounded-2xl border border-slate-200 bg-white px-5 py-4 dark:border-slate-800 dark:bg-slate-900/60">
              <div>
                <div className="text-xs text-slate-500 dark:text-slate-400">Active Simulations</div>
                <div className="text-xl font-bold text-sky-500">
                  {summary?.pending_simulations ?? 0}
                </div>
              </div>
              <Activity className="h-5 w-5 text-sky-500" />
            </div>
            <div className="flex items-center justify-between rounded-2xl border border-slate-200 bg-white px-5 py-4 dark:border-slate-800 dark:bg-slate-900/60">
              <div>
                <div className="text-xs text-slate-500 dark:text-slate-400">Failed Background Jobs</div>
                <div className="text-xl font-bold text-rose-500">{summary?.failed_jobs ?? 0}</div>
              </div>
              <AlertTriangle className="h-5 w-5 text-rose-500" />
            </div>
          </div>

          {/* Analytics Row */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    OSV Vulnerability Risk Distribution
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Severity breakdown across latest repository snapshots
                  </p>
                </div>
                <Link
                  href="/vulnerabilities"
                  className="text-xs font-medium text-sky-500 hover:text-sky-400"
                >
                  Inspect all →
                </Link>
              </div>
              <RiskDistributionBar
                distribution={
                  summary?.risk_distribution ?? {
                    critical: 0,
                    high: 0,
                    medium: 0,
                    low: 0,
                    unknown: 0,
                  }
                }
              />
            </section>

            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    Snapshot Dependency Trends
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Direct vs resolved package footprint across recent commits
                  </p>
                </div>
                <Link
                  href="/comparisons"
                  className="text-xs font-medium text-sky-500 hover:text-sky-400"
                >
                  Compare →
                </Link>
              </div>
              <DependencyTrendChart points={summary?.dependency_trends ?? []} />
            </section>
          </div>

          {/* Recent Activity + Security Alerts */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Recent Repository Activity
                </h2>
                <Link
                  href="/repositories"
                  className="text-xs font-medium text-sky-500 hover:text-sky-400"
                >
                  Manage repositories →
                </Link>
              </div>
              <div className="space-y-2.5">
                {summary?.recent_repositories.map((repo) => (
                  <Link
                    key={repo.id}
                    href={`/repos/${repo.id}`}
                    className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 transition hover:border-sky-500/50 dark:border-slate-800 dark:bg-slate-950/60"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-medium text-slate-900 dark:text-white">
                        {repo.name}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400">
                        {repo.source_type} • Python {repo.python_version}
                        {repo.latest_commit_sha ? ` • ${repo.latest_commit_sha.slice(0, 7)}` : ""}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2 text-xs">
                      <span className="rounded-lg bg-slate-200 px-2 py-1 font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        {repo.node_count} pkgs
                      </span>
                      {repo.vulnerability_count > 0 && (
                        <span className="rounded-lg bg-rose-500/20 px-2 py-1 font-medium text-rose-500">
                          {repo.vulnerability_count} CVE
                        </span>
                      )}
                    </div>
                  </Link>
                ))}
              </div>
            </section>

            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Recent Security Alerts
                </h2>
                <Link
                  href="/vulnerabilities"
                  className="text-xs font-medium text-sky-500 hover:text-sky-400"
                >
                  All advisories →
                </Link>
              </div>
              {summary?.recent_alerts.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500 dark:border-slate-800 dark:text-slate-400">
                  No OSV advisories detected on your latest repository snapshots.
                </div>
              ) : (
                <div className="space-y-2.5">
                  {summary?.recent_alerts.map((alert) => (
                    <Link
                      key={alert.id}
                      href={alert.repository_id ? `/repos/${alert.repository_id}` : "/vulnerabilities"}
                      className="block rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 transition hover:border-rose-500/50 dark:border-slate-800 dark:bg-slate-950/60"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-sm font-semibold text-slate-900 dark:text-white">
                          {alert.package_name} • {alert.advisory_id}
                        </span>
                        <span
                          className={`rounded-md px-2 py-0.5 text-[11px] font-semibold uppercase ${
                            alert.severity === "critical" || alert.severity === "high"
                              ? "bg-rose-500/20 text-rose-500"
                              : "bg-amber-500/20 text-amber-500"
                          }`}
                        >
                          {alert.severity}
                        </span>
                      </div>
                      <p className="mt-1 truncate text-xs text-slate-500 dark:text-slate-400">
                        {alert.repository_name ? `${alert.repository_name}: ` : ""}
                        {alert.summary || "OSV vulnerability advisory"}
                      </p>
                    </Link>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Recent Upgrade Scenarios */}
          {summary && summary.recent_scenarios.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Recent Upgrade Scenarios
                </h2>
                <Link
                  href="/scenarios"
                  className="text-xs font-medium text-sky-500 hover:text-sky-400"
                >
                  All scenarios →
                </Link>
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                {summary.recent_scenarios.map((sc) => (
                  <Link
                    key={sc.id}
                    href={`/repos/${sc.repository_id}/scenarios/${sc.id}`}
                    className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm transition hover:border-sky-500/50 dark:border-slate-800 dark:bg-slate-950/60"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-semibold text-slate-900 dark:text-white">
                        {sc.name}
                      </div>
                      <div className="text-xs text-slate-500 dark:text-slate-400">
                        {sc.repository_name || "Repository"} • Status: {sc.status}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2 text-xs">
                      <span className="rounded bg-slate-200 px-2 py-0.5 uppercase text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        Static: {sc.static_risk_level ?? "—"}
                      </span>
                      {sc.observed_risk_level && (
                        <span className="rounded bg-emerald-500/15 px-2 py-0.5 uppercase text-emerald-500">
                          Observed: {sc.observed_risk_level}
                        </span>
                      )}
                    </div>
                  </Link>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
