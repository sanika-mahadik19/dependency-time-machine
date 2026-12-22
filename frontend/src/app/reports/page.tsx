"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Download, Eye, FileSpreadsheet, FileText } from "lucide-react";
import { useToast } from "@/components/providers";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { GeneratedReportRecord, PortfolioReport, RepositorySummary } from "@/lib/types";

interface ReportPreviewState {
  title: string;
  markdown: string;
  payloadHash: string;
  overallStatus?: string;
  summaryText?: string;
  metrics?: Array<{ label: string; value: string }>;
  nextAction?: string;
}

export default function ReportsPage() {
  const { showToast } = useToast();
  const [scenarioReports, setScenarioReports] = useState<PortfolioReport[]>([]);
  const [history, setHistory] = useState<GeneratedReportRecord[]>([]);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [reportType, setReportType] = useState<"repository" | "portfolio">("repository");
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [generating, setGenerating] = useState(false);
  const [preview, setPreview] = useState<ReportPreviewState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadReports = useCallback(async () => {
    try {
      const [scReps, genHist, repoRes] = await Promise.all([
        dtmApi.listPortfolioReports(),
        dtmApi.listGeneratedReportsHistory(),
        dtmApi.listRepositories(),
      ]);
      setScenarioReports(scReps);
      setHistory(genHist);
      setRepos(repoRes.items);
      setSelectedRepoId((prev) => prev || repoRes.items[0]?.id || "");
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load reports");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadReports();
  }, [loadReports]);

  useEffect(() => {
    if (!preview) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPreview(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [preview]);

  const handleGenerate = async (e: React.FormEvent) => {
    e.preventDefault();
    setGenerating(true);
    setError(null);
    try {
      const created = await dtmApi.generateReport({
        report_type: reportType,
        repository_id: reportType === "repository" ? selectedRepoId : undefined,
      });
      showToast("Report generated", "success", created.title);
      setPreview({
        title: created.title,
        markdown: created.markdown,
        payloadHash: created.payload_hash,
        overallStatus: created.report_data.structured_report?.executive_summary?.overall_status,
        summaryText: created.report_data.structured_report?.executive_summary?.summary,
        nextAction:
          created.report_data.structured_report?.executive_summary?.overall_status
            ? "Review vulnerabilities and unresolved dependencies in the repository workbench before merging upgrades."
            : undefined,
      });
      await loadReports();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to generate report";
      setError(msg);
      showToast("Report error", "error", msg);
    } finally {
      setGenerating(false);
    }
  };

  const handleDownloadGenerated = async (
    reportId: string,
    format: "pdf" | "markdown" | "json"
  ) => {
    try {
      const blob = await dtmApi.downloadGeneratedReport(reportId, format);
      const url = URL.createObjectURL(blob);
      const ext = format === "markdown" ? "md" : format;
      const a = document.createElement("a");
      a.href = url;
      a.download = `depinsight-report-${reportId.slice(0, 8)}.${ext}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Download failed";
      setError(msg);
      showToast("Download failed", "error", msg);
    }
  };

  const handleOpenScenarioPreview = async (item: PortfolioReport) => {
    try {
      const rep = await dtmApi.getScenarioReport(item.scenario_id);
      const targetsText = Object.entries(item.target_packages)
        .map(([k, v]) => `${k}${v}`)
        .join(", ");
      const testsText =
        item.upgraded_passed !== null
          ? `${item.upgraded_passed} passed / ${item.upgraded_failed ?? 0} failed`
          : "Not executed";
      setPreview({
        title: `${item.repository_name} — ${item.scenario_name}`,
        markdown: rep.markdown,
        payloadHash: rep.payload_hash,
        overallStatus: item.approval_status,
        summaryText: `Target upgrade ${targetsText || "package"} (${item.status}).`,
        metrics: [
          { label: "Repository", value: item.repository_name },
          { label: "Static Risk", value: `${item.static_risk_level ?? "—"} (${item.static_risk_score ?? 0} pts)` },
          { label: "Observed Risk", value: item.observed_risk_level ?? "not run" },
          { label: "Upgraded Tests", value: testsText },
        ],
        nextAction:
          item.approval_status === "approved"
            ? "Approved for rollout."
            : item.approval_status === "rejected"
              ? "Rejected; review findings before creating a new scenario."
              : "Review sandbox evidence and approve or reject in Governance.",
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load report markdown");
    }
  };

  const handleDownloadScenarioMarkdown = async (item: PortfolioReport) => {
    try {
      const rep = await dtmApi.getScenarioReport(item.scenario_id);
      const blob = new Blob([rep.markdown], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `upgrade-report-${item.scenario_id.slice(0, 8)}.md`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to download report");
    }
  };

  if (loading) return <PanelSkeleton height="h-72" />;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
          Repository &amp; Portfolio Reports
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          Generate evidence-backed Repository or Portfolio Risk Reports and export signed Markdown,
          JSON, or PDF documents.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500"
        >
          {error}
        </div>
      )}

      {/* Report Generator */}
      <form
        onSubmit={handleGenerate}
        className="grid gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70 md:grid-cols-4"
      >
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Report Type</label>
          <select
            value={reportType}
            onChange={(e) => setReportType(e.target.value as "repository" | "portfolio")}
            className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            <option value="repository">Repository Risk Report</option>
            <option value="portfolio">Portfolio Risk Report (All Repositories)</option>
          </select>
        </div>

        <div className="md:col-span-2">
          <label className="mb-1 block text-xs font-medium text-slate-500">Target Scope</label>
          {reportType === "portfolio" ? (
            <div className="rounded-xl border border-slate-200 bg-slate-100 px-3 py-2 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300">
              All {repos.length} repositories owned by your account
            </div>
          ) : (
            <select
              value={selectedRepoId}
              onChange={(e) => setSelectedRepoId(e.target.value)}
              disabled={repos.length === 0}
              className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            >
              {repos.length === 0 && <option value="">No repositories ingested</option>}
              {repos.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-end">
          <button
            type="submit"
            disabled={generating || repos.length === 0 || (reportType === "repository" && !selectedRepoId)}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            <FileSpreadsheet className="h-4 w-4" />
            {generating ? "Generating..." : "Generate Report"}
          </button>
        </div>
      </form>

      {/* Persisted Report History */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white">
          Generated Report History ({history.length})
        </h2>
        {history.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
            No repository or portfolio reports generated yet. Use the form above to generate one.
          </div>
        ) : (
          <div className="space-y-2.5">
            {history.map((rep) => (
              <div
                key={rep.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white px-5 py-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold uppercase text-sky-500">
                      {rep.report_type}
                    </span>
                    <span className="font-semibold text-slate-900 dark:text-white">
                      {rep.title}
                    </span>
                  </div>
                  {rep.report_data.structured_report?.executive_summary && (
                    <div className="space-y-1 text-xs">
                      <span className="inline-block rounded bg-amber-500/15 px-2 py-0.5 font-semibold text-amber-600 dark:text-amber-300">
                        {rep.report_data.structured_report.executive_summary.overall_status ||
                          "Status unavailable"}
                      </span>
                      {rep.report_data.structured_report.executive_summary.summary && (
                        <p className="max-w-3xl text-slate-600 dark:text-slate-400">
                          {rep.report_data.structured_report.executive_summary.summary}
                        </p>
                      )}
                    </div>
                  )}
                  <div className="font-mono text-[11px] text-slate-500">
                    {new Date(rep.created_at).toLocaleString()} • SHA-256:{" "}
                    {rep.payload_hash.slice(0, 16)}...
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      setPreview({
                        title: rep.title,
                        markdown: rep.markdown,
                        payloadHash: rep.payload_hash,
                        overallStatus: rep.report_data.structured_report?.executive_summary?.overall_status,
                        summaryText: rep.report_data.structured_report?.executive_summary?.summary,
                        metrics: [
                          { label: "Report Type", value: rep.report_type },
                          { label: "Status", value: rep.status },
                        ],
                        nextAction:
                          "Inspect unresolved dependencies and prioritized advisories in the Repository workbench.",
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <Eye className="h-3.5 w-3.5" /> Preview
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownloadGenerated(rep.id, "pdf")}
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-500/15 px-3 py-1.5 text-xs font-semibold text-indigo-500 hover:bg-indigo-500/25"
                  >
                    <Download className="h-3.5 w-3.5" /> PDF
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownloadGenerated(rep.id, "markdown")}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    .md
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownloadGenerated(rep.id, "json")}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    .json
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Scenario Reports */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white">
          Scenario Upgrade Evidence Reports ({scenarioReports.length})
        </h2>
        {scenarioReports.length === 0 ? (
          <div className="flex flex-col items-center gap-2 rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center dark:border-slate-800 dark:bg-slate-900/60">
            <FileText className="h-8 w-8 text-sky-500" />
            <div className="text-sm text-slate-500 dark:text-slate-400">
              No scenario reports created yet. Create and run an Upgrade Scenario to export its
              evidence-partitioned report.
            </div>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {scenarioReports.map((rep) => (
              <div
                key={rep.scenario_id}
                className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-xs font-medium text-sky-500">{rep.repository_name}</div>
                      <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                        {rep.scenario_name}
                      </h3>
                    </div>
                    <span
                      className={`rounded-lg px-2.5 py-1 text-xs font-semibold uppercase ${
                        rep.approval_status === "approved"
                          ? "bg-emerald-500/15 text-emerald-500"
                          : rep.approval_status === "rejected"
                            ? "bg-rose-500/15 text-rose-500"
                            : "bg-amber-500/15 text-amber-500"
                      }`}
                    >
                      {rep.approval_status}
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-2 text-xs">
                    <span className="rounded bg-slate-100 px-2 py-1 dark:bg-slate-800">
                      Static: {rep.static_risk_level ?? "—"} ({rep.static_risk_score ?? 0})
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-1 dark:bg-slate-800">
                      Observed: {rep.observed_risk_level ?? "not run"}
                    </span>
                    {rep.upgraded_passed !== null && (
                      <span className="rounded bg-sky-500/15 px-2 py-1 text-sky-600 dark:text-sky-300">
                        Tests: {rep.upgraded_passed} passed / {rep.upgraded_failed ?? 0} failed
                      </span>
                    )}
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => void handleOpenScenarioPreview(rep)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      <Eye className="h-3.5 w-3.5" /> Preview
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDownloadScenarioMarkdown(rep)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      <Download className="h-3.5 w-3.5" /> Markdown
                    </button>
                  </div>
                  <Link
                    href={`/repos/${rep.repository_id}/scenarios/${rep.scenario_id}`}
                    className="text-xs font-semibold text-sky-500 hover:underline"
                  >
                    Full Workbench →
                  </Link>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {preview && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        >
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col gap-4 overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-4 border-b border-slate-200 pb-3 dark:border-slate-800">
              <div>
                <h3 className="text-lg font-semibold text-slate-900 dark:text-white">
                  {preview.title}
                </h3>
                <p className="font-mono text-[11px] text-slate-500">
                  SHA-256: {preview.payloadHash}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPreview(null)}
                className="rounded-lg border border-slate-300 px-3 py-1 text-xs dark:border-slate-700"
              >
                Close
              </button>
            </div>

            {(preview.overallStatus || preview.summaryText || preview.metrics?.length) && (
              <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-950/70">
                {preview.overallStatus && (
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500">Overall Outcome:</span>
                    <span className="rounded bg-sky-500/15 px-2 py-0.5 font-semibold uppercase text-sky-500">
                      {preview.overallStatus}
                    </span>
                  </div>
                )}
                {preview.summaryText && (
                  <p className="text-sm text-slate-700 dark:text-slate-200">{preview.summaryText}</p>
                )}
                {preview.metrics && preview.metrics.length > 0 && (
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {preview.metrics.map((m) => (
                      <div key={m.label} className="rounded-lg border border-slate-200 bg-white px-2.5 py-2 dark:border-slate-800 dark:bg-slate-900">
                        <div className="text-[11px] text-slate-500">{m.label}</div>
                        <div className="font-semibold text-slate-900 dark:text-white">{m.value}</div>
                      </div>
                    ))}
                  </div>
                )}
                {preview.nextAction && (
                  <div className="text-slate-600 dark:text-slate-300">
                    <strong>Recommended next step:</strong> {preview.nextAction}
                  </div>
                )}
              </div>
            )}

            <details className="text-xs">
              <summary className="cursor-pointer font-medium text-sky-500 hover:underline">
                View Complete Technical Report (Markdown)
              </summary>
              <pre className="mt-2 max-h-[45vh] overflow-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 font-mono text-xs text-slate-200">
                {preview.markdown}
              </pre>
            </details>
          </div>
        </div>
      )}
    </div>
  );
}
