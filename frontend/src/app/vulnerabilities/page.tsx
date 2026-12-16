"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { ShieldCheck } from "lucide-react";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { PortfolioVulnerability, RepositorySummary } from "@/lib/types";

const SEVERITIES = ["", "critical", "high", "medium", "low"];

export default function VulnerabilitiesPage() {
  const [items, setItems] = useState<PortfolioVulnerability[]>([]);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [severity, setSeverity] = useState("");
  const [repoId, setRepoId] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchAlerts = useCallback(async () => {
    setLoading(true);
    try {
      const [vulns, repoList] = await Promise.all([
        dtmApi.listPortfolioVulnerabilities({
          severity: severity || undefined,
          repo_id: repoId || undefined,
          search: search.trim() || undefined,
        }),
        dtmApi.listRepositories(),
      ]);
      setItems(vulns);
      setRepos(repoList.items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load OSV vulnerabilities");
    } finally {
      setLoading(false);
    }
  }, [severity, repoId, search]);

  useEffect(() => {
    void fetchAlerts();
  }, [fetchAlerts]);

  return (
    <div className="space-y-6">
      <div className="grid items-center gap-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-3">
        <div className="md:col-span-2 space-y-2">
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            OSV Vulnerability Intelligence
          </h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Active CVEs and PyPI security advisories matched against resolved versions across your
            latest repository snapshots.
          </p>
        </div>
        <div className="flex justify-end">
          <Image
            src="/images/security-radar.svg"
            alt="OSV vulnerability scanning and patch readiness radar"
            width={280}
            height={175}
            unoptimized
            className="rounded-xl border border-slate-800/40"
          />
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex flex-wrap gap-1.5">
          {SEVERITIES.map((sev) => (
            <button
              key={sev || "all"}
              type="button"
              onClick={() => setSeverity(sev)}
              className={`rounded-xl px-3 py-1.5 text-xs font-semibold uppercase transition ${
                severity === sev
                  ? "bg-sky-500 text-slate-950"
                  : "border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              {sev || "All"}
            </button>
          ))}
        </div>

        <select
          value={repoId}
          onChange={(e) => setRepoId(e.target.value)}
          className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
        >
          <option value="">All repositories</option>
          {repos.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>

        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search package, advisory ID, summary..."
          className="min-w-[220px] flex-1 rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
        />
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      {loading ? (
        <PanelSkeleton height="h-64" />
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-800 dark:bg-slate-900/60">
          <ShieldCheck className="h-10 w-10 text-emerald-500" />
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            No matching vulnerability advisories
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {repos.length === 0
              ? "Ingest a Python repository to run OSV security lookups."
              : "No OSV alerts match the current filter across your latest snapshots."}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((v) => (
            <div
              key={v.id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-base font-bold text-slate-900 dark:text-white">
                      {v.package_name} {v.resolved_version ? `@ ${v.resolved_version}` : ""}
                    </span>
                    <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      {v.advisory_id}
                    </span>
                    <span
                      className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${
                        v.severity === "critical" || v.severity === "high"
                          ? "bg-rose-500/20 text-rose-500"
                          : v.severity === "medium"
                            ? "bg-amber-500/20 text-amber-500"
                            : "bg-sky-500/20 text-sky-500"
                      }`}
                    >
                      {v.severity}
                      {v.cvss_score !== null ? ` (${v.cvss_score})` : ""}
                    </span>
                    {v.is_outdated && v.latest_version && (
                      <span className="rounded-md bg-amber-500/15 px-2 py-0.5 text-xs text-amber-500">
                        Latest: {v.latest_version}
                      </span>
                    )}
                  </div>
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    {v.summary || "No summary provided by OSV advisory."}
                  </p>
                  <div className="flex flex-wrap gap-3 text-xs text-slate-500 dark:text-slate-400">
                    <span>Repository: {v.repository_name || "—"}</span>
                    <span>
                      Fixed versions: {v.fixed_versions.length ? v.fixed_versions.join(", ") : "None listed"}
                    </span>
                    {v.aliases.length > 0 && <span>Aliases: {v.aliases.join(", ")}</span>}
                  </div>
                </div>

                {v.repository_id && (
                  <Link
                    href={`/repos/${v.repository_id}`}
                    className="shrink-0 rounded-xl bg-sky-500/15 px-3.5 py-2 text-xs font-semibold text-sky-600 hover:bg-sky-500/25 dark:text-sky-300"
                  >
                    Inspect &amp; Upgrade →
                  </Link>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
