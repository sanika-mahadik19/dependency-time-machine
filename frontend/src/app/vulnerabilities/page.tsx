"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { AlertTriangle, ExternalLink, ShieldCheck } from "lucide-react";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type {
  PortfolioVulnerability,
  RepositorySummary,
  VulnerabilitiesPortfolioResponse,
} from "@/lib/types";

const SEVERITIES = ["", "critical", "high", "medium", "low"];

function formatRangeSummary(ranges: PortfolioVulnerability["affected_ranges"]): string {
  if (!ranges || ranges.length === 0) return "See OSV advisory";
  const parts: string[] = [];
  for (const r of ranges) {
    const events = r.events || [];
    const intro = events.find((e) => e.introduced)?.introduced;
    const fixed = events.find((e) => e.fixed)?.fixed;
    if (intro && fixed) parts.push(`>=${intro}, <${fixed}`);
    else if (intro) parts.push(`>=${intro}`);
    else if (fixed) parts.push(`<${fixed}`);
  }
  return parts.length ? parts.join(" | ") : "See OSV advisory";
}

export default function VulnerabilitiesPage() {
  const [payload, setPayload] = useState<VulnerabilitiesPortfolioResponse | null>(null);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [severity, setSeverity] = useState("");
  const [repoId, setRepoId] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sortBy, setSortBy] = useState<"severity" | "package_name" | "risk">("severity");
  const [sortDir, setSortDir] = useState<"desc" | "asc">("desc");
  const [selectedVuln, setSelectedVuln] = useState<PortfolioVulnerability | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search.trim());
    }, 220);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    let active = true;
    dtmApi
      .listRepositories()
      .then((repoList) => {
        if (active) setRepos(repoList.items);
      })
      .catch(() => {
        // Primary vulnerability load surfaces auth/network errors
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!selectedVuln) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelectedVuln(null);
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [selectedVuln]);

  const fetchAlerts = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    try {
      const vulns = await dtmApi.listPortfolioVulnerabilities({
        severity: severity || undefined,
        repo_id: repoId || undefined,
        search: debouncedSearch || undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
      });
      if (seq !== requestSeqRef.current) return;
      setPayload(vulns);
      setError(null);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      setError(err instanceof Error ? err.message : "Failed to load OSV vulnerabilities");
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, [severity, repoId, debouncedSearch, sortBy, sortDir]);

  useEffect(() => {
    void fetchAlerts();
  }, [fetchAlerts]);

  const items = payload?.items ?? [];
  const scanSummary = payload?.scan_summary;

  return (
    <div className="space-y-6">
      <div className="grid items-center gap-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-3">
        <div className="space-y-2 md:col-span-2">
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            OSV Vulnerability Intelligence
          </h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Live OSV advisories matched against resolved package versions, showing risk categories,
            affected version ranges, fixed releases, and direct links to external advisories.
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

      {/* Honest Scan Completeness Indicator */}
      {scanSummary && scanSummary.incomplete_or_failed_scans > 0 && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-700 dark:text-amber-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
          <div>
            <span className="font-semibold">
              {scanSummary.incomplete_or_failed_scans} repository snapshot(s) had an unavailable or
              incomplete OSV scan.
            </span>{" "}
            Absence of reported CVEs on those snapshots must not be treated as verified-safe.
          </div>
        </div>
      )}

      {/* Filters & Sorting */}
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
          aria-label="Filter vulnerabilities by repository"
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
          placeholder="Search package, advisory ID, alias..."
          className="min-w-[200px] flex-1 rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
        />

        <div className="flex items-center gap-2">
          <select
            aria-label="Sort vulnerabilities"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as "severity" | "package_name" | "risk")}
            className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            <option value="severity">Sort: Severity</option>
            <option value="risk">Sort: Risk / CVSS</option>
            <option value="package_name">Sort: Package Name</option>
          </select>
          <button
            type="button"
            onClick={() => setSortDir((d) => (d === "desc" ? "asc" : "desc"))}
            className="rounded-xl border border-slate-300 px-3 py-1.5 text-xs font-medium dark:border-slate-700"
          >
            {sortDir === "desc" ? "Desc ↓" : "Asc ↑"}
          </button>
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

      {loading ? (
        <PanelSkeleton height="h-64" />
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-800 dark:bg-slate-900/60">
          <ShieldCheck className="h-10 w-10 text-emerald-500" />
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            {scanSummary && scanSummary.incomplete_or_failed_scans > 0 && scanSummary.complete_scans === 0
              ? "Vulnerability scan did not complete"
              : scanSummary && (scanSummary.incomplete_resolution_scans ?? 0) > 0
                ? "Dependency resolution was incomplete — vulnerability check is partial"
                : "No matching vulnerability advisories"}
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {repos.length === 0
              ? "Ingest a Python repository to run OSV security lookups."
              : scanSummary && scanSummary.incomplete_or_failed_scans > 0
                ? "OSV advisory retrieval failed or was incomplete for one or more snapshots; absence of findings cannot be guaranteed."
                : scanSummary && scanSummary.not_requested_scans > 0 && scanSummary.complete_scans === 0
                  ? "Selected snapshot(s) were ingested offline without OSV scanning."
                  : scanSummary && (scanSummary.incomplete_resolution_scans ?? 0) > 0
                    ? `Checked ${scanSummary.complete_scans} snapshot(s), but ${scanSummary.incomplete_resolution_scans} had incomplete dependency resolution.`
                    : `Verified ${scanSummary?.complete_scans ?? 0} completed OSV snapshot scan(s); 0 advisories match current filters.`}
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
                <div className="space-y-1.5">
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
                      {v.risk_category}
                      {v.cvss_score !== null ? ` • CVSS ${v.cvss_score}` : ""}
                    </span>
                    {v.is_outdated && v.latest_version && (
                      <span className="rounded-md bg-amber-500/15 px-2 py-0.5 text-xs text-amber-500">
                        Latest PyPI: {v.latest_version}
                      </span>
                    )}
                  </div>
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    {v.summary || "No summary provided by OSV advisory."}
                  </p>
                  <div className="flex flex-wrap gap-3 text-xs text-slate-500 dark:text-slate-400">
                    <span>Repository: {v.repository_name || "—"}</span>
                    <span>Affected: {formatRangeSummary(v.affected_ranges)}</span>
                    <span>
                      Fixed: {v.fixed_versions.length ? v.fixed_versions.join(", ") : "None listed"}
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setSelectedVuln(v)}
                    className="rounded-xl border border-slate-300 px-3 py-2 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    Details
                  </button>
                  {v.repository_id && (
                    <Link
                      href={`/repos/${v.repository_id}`}
                      className="rounded-xl bg-sky-500/15 px-3.5 py-2 text-xs font-semibold text-sky-600 hover:bg-sky-500/25 dark:text-sky-300"
                    >
                      Inspect &amp; Upgrade →
                    </Link>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {selectedVuln && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-xl space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="font-mono text-xs text-sky-500">{selectedVuln.advisory_id}</div>
                <h3 className="text-lg font-bold text-slate-900 dark:text-white">
                  {selectedVuln.package_name} @ {selectedVuln.resolved_version || "unresolved"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSelectedVuln(null)}
                className="rounded-lg border border-slate-300 px-3 py-1 text-xs dark:border-slate-700"
              >
                Close
              </button>
            </div>

            <div className="space-y-2 text-sm text-slate-600 dark:text-slate-300">
              <p>{selectedVuln.summary || "No summary provided by OSV."}</p>
              <div className="grid gap-2 rounded-xl bg-slate-50 p-3 text-xs dark:bg-slate-950/70">
                <div>
                  <strong>Repository:</strong> {selectedVuln.repository_name} (
                  {selectedVuln.snapshot_commit_sha?.slice(0, 8) || "snapshot"})
                </div>
                <div>
                  <strong>Risk Category:</strong> {selectedVuln.risk_category}
                  {selectedVuln.cvss_score !== null ? ` (CVSS ${selectedVuln.cvss_score})` : ""}
                </div>
                <div>
                  <strong>Affected Ranges:</strong> {formatRangeSummary(selectedVuln.affected_ranges)}
                </div>
                <div>
                  <strong>Fixed Versions:</strong>{" "}
                  {selectedVuln.fixed_versions.join(", ") || "None listed"}
                </div>
                {selectedVuln.aliases.length > 0 && (
                  <div>
                    <strong>Aliases:</strong> {selectedVuln.aliases.join(", ")}
                  </div>
                )}
              </div>
            </div>

            <div className="flex flex-wrap gap-2 pt-2">
              {selectedVuln.references.map((ref, idx) => (
                <a
                  key={`${ref.label}-${ref.url}-${idx}`}
                  href={ref.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-500 hover:bg-sky-500/20"
                >
                  {ref.label} <ExternalLink className="h-3 w-3" />
                </a>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
