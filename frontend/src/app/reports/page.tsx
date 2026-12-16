"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Download, Eye, FileText } from "lucide-react";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { PortfolioReport } from "@/lib/types";

export default function ReportsPage() {
  const [reports, setReports] = useState<PortfolioReport[]>([]);
  const [preview, setPreview] = useState<{
    title: string;
    markdown: string;
    payloadHash: string;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    dtmApi
      .listPortfolioReports()
      .then(setReports)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load reports"))
      .finally(() => setLoading(false));
  }, []);

  const handleOpenPreview = async (item: PortfolioReport) => {
    try {
      const rep = await dtmApi.getScenarioReport(item.scenario_id);
      setPreview({
        title: `${item.repository_name} — ${item.scenario_name}`,
        markdown: rep.markdown,
        payloadHash: rep.payload_hash,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load report markdown");
    }
  };

  const handleDownloadMarkdown = async (item: PortfolioReport) => {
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
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Upgrade Reports</h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          Evidence-partitioned upgrade reports separating observed sandbox test results, static AST/OSV
          signals, and AI summaries with cryptographic payload hashes.
        </p>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      {reports.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-800 dark:bg-slate-900/60">
          <FileText className="h-9 w-9 text-sky-500" />
          <div className="text-sm text-slate-500 dark:text-slate-400">
            No upgrade scenario reports generated yet. Create and run a scenario first.
          </div>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {reports.map((rep) => (
            <div
              key={rep.scenario_id}
              className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
            >
              <div className="space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-xs font-medium text-sky-500">{rep.repository_name}</div>
                    <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                      {rep.scenario_name}
                    </h2>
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
                      Upgraded tests: {rep.upgraded_passed} passed / {rep.upgraded_failed ?? 0} failed
                    </span>
                  )}
                </div>
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleOpenPreview(rep)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <Eye className="h-3.5 w-3.5" /> Preview
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownloadMarkdown(rep)}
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

      {preview && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        >
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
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
            <pre className="mt-4 flex-1 overflow-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 font-mono text-xs text-slate-200">
              {preview.markdown}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
