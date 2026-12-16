"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, XCircle } from "lucide-react";
import { useToast } from "@/components/providers";
import { PanelSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { PortfolioApprovalsResponse } from "@/lib/types";

export default function ApprovalsPage() {
  const { showToast } = useToast();
  const [data, setData] = useState<PortfolioApprovalsResponse | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [decisionTarget, setDecisionTarget] = useState<{
    scenarioId: string;
    scenarioName: string;
    mode: "approve" | "reject";
  } | null>(null);
  const [comment, setComment] = useState("");
  const [targetRef, setTargetRef] = useState("PR#1");
  const [submitting, setSubmitting] = useState(false);

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    try {
      const res = await dtmApi.listPortfolioApprovals(statusFilter || undefined);
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load governance approvals");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  const handleConfirmDecision = async () => {
    if (!decisionTarget) return;
    setSubmitting(true);
    try {
      if (decisionTarget.mode === "approve") {
        const rep = await dtmApi.getScenarioReport(decisionTarget.scenarioId);
        await dtmApi.createApproval(decisionTarget.scenarioId, {
          action: "publish_pr_comment",
          target_ref: targetRef.trim() || "PR#1",
          confirm_payload_hash: rep.payload_hash,
          reviewer_comment: comment.trim(),
        });
        showToast("Upgrade approved", "success", `Signed decision recorded for ${decisionTarget.scenarioName}.`);
      } else {
        await dtmApi.rejectApproval(decisionTarget.scenarioId, comment.trim() || "Rejected in governance review.");
        showToast("Upgrade rejected", "info", `Rejection logged for ${decisionTarget.scenarioName}.`);
      }
      setDecisionTarget(null);
      setComment("");
      await loadApprovals();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to submit decision";
      setError(msg);
      showToast("Decision failed", "error", msg);
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) return <PanelSkeleton height="h-72" />;

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            Governance &amp; Approvals
          </h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Cryptographic hash-confirmed human review decisions and immutable audit records.
          </p>
        </div>

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
        >
          <option value="">All statuses</option>
          <option value="pending">Pending review</option>
          <option value="approved">Approved</option>
          <option value="rejected">Rejected</option>
        </select>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500">
          {error}
        </div>
      )}

      {/* Pending Review Queue */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white">
          Awaiting Decision ({data?.pending_scenarios.length ?? 0})
        </h2>
        {!data?.pending_scenarios.length ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-6 text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
            No scenarios currently awaiting approval decision.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {data.pending_scenarios.map((sc) => (
              <div
                key={sc.scenario_id}
                className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
              >
                <div>
                  <div className="text-xs font-medium text-sky-500">{sc.repository_name}</div>
                  <Link
                    href={`/repos/${sc.repository_id}/scenarios/${sc.scenario_id}`}
                    className="mt-0.5 block text-base font-semibold text-slate-900 hover:text-sky-500 dark:text-white"
                  >
                    {sc.scenario_name}
                  </Link>
                  <div className="mt-2 flex flex-wrap gap-2 text-xs">
                    <span className="rounded bg-slate-100 px-2 py-0.5 uppercase dark:bg-slate-800">
                      Status: {sc.status}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 uppercase dark:bg-slate-800">
                      Static: {sc.static_risk_level ?? "—"}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 uppercase dark:bg-slate-800">
                      Observed: {sc.observed_risk_level ?? "not run"}
                    </span>
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
                  <button
                    type="button"
                    onClick={() =>
                      setDecisionTarget({
                        scenarioId: sc.scenario_id,
                        scenarioName: sc.scenario_name,
                        mode: "approve",
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Approve
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setDecisionTarget({
                        scenarioId: sc.scenario_id,
                        scenarioName: sc.scenario_name,
                        mode: "reject",
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs font-semibold text-rose-500 hover:bg-rose-500/10"
                  >
                    <XCircle className="h-3.5 w-3.5" /> Reject
                  </button>
                  <Link
                    href={`/repos/${sc.repository_id}/scenarios/${sc.scenario_id}`}
                    className="ml-auto rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium dark:border-slate-700"
                  >
                    Inspect Evidence →
                  </Link>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Decision History */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white">
          Recorded Decisions ({data?.decisions.length ?? 0})
        </h2>
        {!data?.decisions.length ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-6 text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
            No approval or rejection decisions recorded yet.
          </div>
        ) : (
          <div className="space-y-2.5">
            {data.decisions.map((d) => (
              <div
                key={d.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white px-5 py-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span
                      className={`rounded px-2 py-0.5 text-xs font-semibold uppercase ${
                        d.status === "approved"
                          ? "bg-emerald-500/20 text-emerald-500"
                          : "bg-rose-500/20 text-rose-500"
                      }`}
                    >
                      {d.status}
                    </span>
                    <span className="font-semibold text-slate-900 dark:text-white">
                      {d.scenario_name}
                    </span>
                    <span className="text-xs text-slate-500">({d.repository_name})</span>
                  </div>
                  <div className="text-xs text-slate-500 dark:text-slate-400">
                    Reviewer: <strong>{d.approved_by}</strong> • Target: <code>{d.target_ref}</code>
                    {d.reviewer_comment ? ` • "${d.reviewer_comment}"` : ""}
                  </div>
                </div>
                {d.repository_id && (
                  <Link
                    href={`/repos/${d.repository_id}/scenarios/${d.scenario_id}`}
                    className="text-xs font-semibold text-sky-500 hover:underline"
                  >
                    Audit Trail →
                  </Link>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {decisionTarget && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-md space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <h3 className="text-lg font-semibold text-slate-900 dark:text-white">
              {decisionTarget.mode === "approve" ? "Approve Upgrade Scenario" : "Reject Upgrade Scenario"}
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Scenario: <strong>{decisionTarget.scenarioName}</strong>
            </p>
            {decisionTarget.mode === "approve" && (
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-500">
                  Target Reference
                </label>
                <input
                  value={targetRef}
                  onChange={(e) => setTargetRef(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950"
                />
              </div>
            )}
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                Reviewer Comment
              </label>
              <textarea
                rows={3}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Document reasoning and risk acceptance..."
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDecisionTarget(null)}
                className="rounded-xl border border-slate-300 px-4 py-2 text-sm dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleConfirmDecision()}
                className={`rounded-xl px-4 py-2 text-sm font-semibold text-white disabled:opacity-50 ${
                  decisionTarget.mode === "approve"
                    ? "bg-emerald-600 hover:bg-emerald-500"
                    : "bg-rose-600 hover:bg-rose-500"
                }`}
              >
                {submitting ? "Submitting..." : "Confirm Decision"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
