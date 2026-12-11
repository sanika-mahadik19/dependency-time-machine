"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { EvidenceBadge } from "@/components/evidence-badge";
import { RiskBadge } from "@/components/risk-badge";
import { dtmApi } from "@/lib/api-client";
import type { EvidenceType, FindingDTO, ScenarioDetail } from "@/lib/types";

export default function ScenarioWorkbenchPage() {
  const { scenarioId } = useParams<{ scenarioId: string }>();
  const [scenario, setScenario] = useState<ScenarioDetail | null>(null);
  const [findings, setFindings] = useState<FindingDTO[]>([]);
  const [filterType, setFilterType] = useState<"all" | EvidenceType>("all");
  const [testDiff, setTestDiff] = useState<{
    newly_failing: Array<{ nodeid: string; error_type: string; message: string; traceback: string }>;
    unexecuted_tests: string[];
  } | null>(null);
  const [report, setReport] = useState<{ markdown: string; payload_hash: string } | null>(null);
  const [showApproval, setShowApproval] = useState(false);
  const [targetRef, setTargetRef] = useState("PR#1");
  const [approvedBy, setApprovedBy] = useState("");
  const [approvalMsg, setApprovalMsg] = useState<string | null>(null);

  const loadAll = async () => {
    const [sc, f, td, rep] = await Promise.all([
      dtmApi.getScenario(scenarioId),
      dtmApi.getScenarioFindings(scenarioId),
      dtmApi.getScenarioTestRuns(scenarioId),
      dtmApi.getScenarioReport(scenarioId),
    ]);
    setScenario(sc);
    setFindings(f);
    setTestDiff(td);
    setReport(rep);
  };

  useEffect(() => {
    void loadAll();
  }, [scenarioId]);

  const handleRunSimulation = async () => {
    const { job_id } = await dtmApi.runScenario(scenarioId);
    const poll = setInterval(async () => {
      const job = await dtmApi.getJob(job_id);
      if (job.status === "completed" || job.status === "failed") {
        clearInterval(poll);
        await loadAll();
      }
    }, 2000);
  };

  const handleApprove = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!report) return;
    const res = await dtmApi.createApproval(scenarioId, {
      action: "publish_pr_comment",
      target_ref: targetRef,
      approved_by: approvedBy,
      confirm_payload_hash: report.payload_hash,
    });
    setApprovalMsg(`Approval ${res.id} recorded at ${res.approved_at}`);
    setShowApproval(false);
  };

  if (!scenario) {
    return <div className="text-sm text-slate-400">Loading scenario...</div>;
  }

  const visibleFindings =
    filterType === "all" ? findings : findings.filter((f) => f.evidence_type === filterType);

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">{scenario.name}</h1>
          <p className="text-sm text-slate-400">
            Status: {scenario.status} • Targets: {JSON.stringify(scenario.target_packages)}
          </p>
        </div>
        <div className="flex gap-3">
          <button
            onClick={handleRunSimulation}
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400"
          >
            Run Sandbox Simulation
          </button>
          <button
            onClick={() => setShowApproval(true)}
            className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm text-slate-200 hover:border-slate-500"
          >
            Approve PR Report Action
          </button>
        </div>
      </div>

      {approvalMsg && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 p-3 text-sm text-emerald-300">
          {approvalMsg}
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <RiskBadge
          title="Pre-Upgrade Static Risk (Rules)"
          level={scenario.static_risk_level}
          subtitle={`${scenario.static_risk_score ?? 0} points (${scenario.static_risk_reasons.length} rules)`}
        />
        <RiskBadge
          title="Post-Simulation Observed Result"
          level={scenario.observed_risk_level}
          subtitle={
            scenario.observed_risk_reasons[0]?.summary || "Run sandbox simulation to observe tests"
          }
        />
      </div>

      {testDiff && testDiff.unexecuted_tests.length > 0 && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/15 p-4 text-sm text-amber-200">
          <strong>Partial Test Coverage Disclosure:</strong> {testDiff.unexecuted_tests.length}{" "}
          tests were NOT run in targeted mode.
        </div>
      )}

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-white">Findings & Evidence</h2>
          <div className="flex gap-2 text-xs">
            {(["all", "observed", "static", "inferred"] as const).map((t) => (
              <button
                key={t}
                onClick={() => setFilterType(t)}
                className={`rounded-full px-3 py-1 capitalize ${
                  filterType === t ? "bg-sky-500 text-slate-950" : "bg-slate-800 text-slate-300"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
        </div>
        <div className="space-y-3">
          {visibleFindings.map((f) => (
            <div key={f.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-white">{f.title}</div>
                <EvidenceBadge type={f.evidence_type} />
              </div>
              <p className="mt-2 text-sm text-slate-300">{f.explanation}</p>
              {f.uncertainty && (
                <p className="mt-1 text-xs italic text-slate-400">Uncertainty: {f.uncertainty}</p>
              )}
            </div>
          ))}
        </div>
      </section>

      {report && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold text-white">Partitioned Upgrade Report</h2>
          <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950 p-4 text-xs text-slate-200">
            {report.markdown}
          </pre>
        </section>
      )}

      {showApproval && report && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form
            onSubmit={handleApprove}
            className="w-full max-w-lg space-y-4 rounded-xl border border-slate-700 bg-slate-900 p-6"
          >
            <h3 className="text-lg font-bold text-white">Confirm Explicit PR Action Approval</h3>
            <p className="text-xs text-slate-400">
              Action: <code>publish_pr_comment</code> • Payload SHA256:{" "}
              <code className="break-all">{report.payload_hash}</code>
            </p>
            <input
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
              placeholder="Target PR ref (e.g. PR#42)"
              value={targetRef}
              onChange={(e) => setTargetRef(e.target.value)}
              required
            />
            <input
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
              placeholder="Reviewer name"
              value={approvedBy}
              onChange={(e) => setApprovedBy(e.target.value)}
              required
            />
            <div className="flex justify-end gap-3">
              <button
                type="button"
                onClick={() => setShowApproval(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-sm"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950"
              >
                Record Approval
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
