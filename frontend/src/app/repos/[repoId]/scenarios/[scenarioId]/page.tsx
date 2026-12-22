"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { EvidenceBadge } from "@/components/evidence-badge";
import { RiskBadge } from "@/components/risk-badge";
import { dtmApi } from "@/lib/api-client";
import type {
  ApprovalDTO,
  AuditLogDTO,
  EvidenceType,
  FindingDTO,
  JobStatusResponse,
  RecommendationDTO,
  ScenarioDependencyDiffResponse,
  ScenarioDetail,
  TestCaseDiffItem,
  TestRunSummary,
} from "@/lib/types";

const SCENARIO_STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  selecting_upgrade_candidates: "Selecting upgrade candidates",
  running_baseline_sandbox_tests: "Running baseline sandbox tests",
  running_upgraded_sandbox_tests: "Running upgraded sandbox tests",
  evaluating_results_and_risk: "Evaluating test diff & observed risk",
  generating_investigation_summary: "Generating failure investigation summary",
  saving_scenario: "Saving scenario results",
  completed: "Completed",
};

export default function ScenarioWorkbenchPage() {
  const { repoId, scenarioId } = useParams<{ repoId: string; scenarioId: string }>();
  const [scenario, setScenario] = useState<ScenarioDetail | null>(null);
  const [scenarioDiff, setScenarioDiff] = useState<ScenarioDependencyDiffResponse | null>(null);
  const [findings, setFindings] = useState<FindingDTO[]>([]);
  const [recommendations, setRecommendations] = useState<RecommendationDTO[]>([]);
  const [approvals, setApprovals] = useState<ApprovalDTO[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogDTO[]>([]);
  const [filterType, setFilterType] = useState<"all" | EvidenceType>("all");
  const [testDiff, setTestDiff] = useState<{
    baseline: TestRunSummary | null;
    upgraded: TestRunSummary | null;
    newly_failing: TestCaseDiffItem[];
    newly_passing: TestCaseDiffItem[];
    preexisting_failures: TestCaseDiffItem[];
    unexecuted_tests: string[];
  } | null>(null);
  const [report, setReport] = useState<{ markdown: string; payload_hash: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [simJob, setSimJob] = useState<JobStatusResponse | null>(null);
  const [simRunning, setSimRunning] = useState(false);

  const [showApproval, setShowApproval] = useState(false);
  const [approvalMode, setApprovalMode] = useState<"approve" | "reject">("approve");
  const [targetRef, setTargetRef] = useState("PR#1");
  const [reviewerComment, setReviewerComment] = useState("");
  const [submittingDecision, setSubmittingDecision] = useState(false);
  const [approvalMsg, setApprovalMsg] = useState<string | null>(null);
  const [copiedReport, setCopiedReport] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [sc, scDiff, f, td, rep, recs, apps, audits] = await Promise.all([
        dtmApi.getScenario(scenarioId),
        dtmApi.getScenarioDiff(scenarioId),
        dtmApi.getScenarioFindings(scenarioId),
        dtmApi.getScenarioTestRuns(scenarioId),
        dtmApi.getScenarioReport(scenarioId),
        dtmApi.getScenarioRecommendations(scenarioId),
        dtmApi.listApprovals(scenarioId),
        dtmApi.listScenarioAudit(scenarioId),
      ]);
      setScenario(sc);
      setScenarioDiff(scDiff);
      setFindings(f);
      setTestDiff(td);
      setReport(rep);
      setRecommendations(recs);
      setApprovals(apps);
      setAuditLogs(audits);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Failed to load scenario.");
    } finally {
      setLoading(false);
    }
  }, [scenarioId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const simJobId = simJob?.id;
  const simJobStatus = simJob?.status;

  useEffect(() => {
    if (!simJobId || simJobStatus === "completed" || simJobStatus === "failed") {
      return;
    }
    const poll = setInterval(async () => {
      try {
        const job = await dtmApi.getJob(simJobId);
        setSimJob(job);
        if (job.status === "completed" || job.status === "failed") {
          setSimRunning(false);
          if (job.status === "failed" && job.error_message) {
            setError(`Simulation failed: ${job.error_message}`);
          }
          await loadAll();
        }
      } catch (cause) {
        setSimRunning(false);
        setError(cause instanceof Error ? cause.message : "Failed polling simulation job.");
        clearInterval(poll);
      }
    }, 2000);
    return () => clearInterval(poll);
  }, [simJobId, simJobStatus, loadAll]);

  useEffect(() => {
    if (!showApproval) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !submittingDecision) {
        setShowApproval(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showApproval, submittingDecision]);

  const handleRunSimulation = async () => {
    setError(null);
    setSimRunning(true);
    try {
      const { job_id } = await dtmApi.runScenario(scenarioId);
      const job = await dtmApi.getJob(job_id);
      setSimJob(job);
      if (job.status === "failed") {
        setSimRunning(false);
        setError(job.error_message || "Simulation failed to dispatch.");
        await loadAll();
      } else if (job.status === "completed") {
        setSimRunning(false);
        await loadAll();
      }
    } catch (cause) {
      setSimRunning(false);
      setError(cause instanceof Error ? cause.message : "Failed to start simulation.");
    }
  };

  const handleSubmitDecision = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmittingDecision(true);
    try {
      if (approvalMode === "approve") {
        if (!report) return;
        const res = await dtmApi.createApproval(scenarioId, {
          action: "publish_pr_comment",
          target_ref: targetRef,
          confirm_payload_hash: report.payload_hash,
          reviewer_comment: reviewerComment,
        });
        setApprovalMsg(`Approval ${res.id} (${res.status}) recorded at ${res.approved_at}`);
      } else {
        const res = await dtmApi.rejectApproval(scenarioId, reviewerComment);
        setApprovalMsg(`Rejection ${res.id} (${res.status}) recorded at ${res.approved_at}`);
      }
      setShowApproval(false);
      setReviewerComment("");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Failed to record decision.");
    } finally {
      setSubmittingDecision(false);
    }
  };

  const handleDownloadMarkdown = () => {
    if (!report || !scenario) return;
    const blob = new Blob([report.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `dtm-report-${scenario.id.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleCopyMarkdown = async () => {
    if (!report) return;
    try {
      await navigator.clipboard.writeText(report.markdown);
      setCopiedReport(true);
      setTimeout(() => setCopiedReport(false), 2000);
    } catch {
      setError("Unable to copy markdown to clipboard in this browser.");
    }
  };

  if (loading) {
    return <div className="text-sm text-slate-400">Loading scenario...</div>;
  }

  if (!scenario) {
    return (
      <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
        {error || "Scenario was not found."}
      </div>
    );
  }

  const visibleFindings =
    filterType === "all" ? findings : findings.filter((f) => f.evidence_type === filterType);

  const targetEntries = Object.entries(scenario.target_packages || {});
  const formattedTargets = targetEntries.map(([k, v]) => `${k}${v}`).join(", ") || "—";
  const baseRun = testDiff?.baseline ?? null;
  const upgRun = testDiff?.upgraded ?? null;
  const newlyFailingCount = testDiff?.newly_failing?.length ?? 0;
  const finalOutcome = (() => {
    if (!baseRun || !upgRun) return "Simulation Pending";
    if (upgRun.total_tests === 0 || upgRun.error_count > 0 || baseRun.error_count > 0) {
      return "Verification Incomplete (Setup / Collection Errors)";
    }
    if (newlyFailingCount > 0 || upgRun.failed_count > baseRun.failed_count) {
      return `Regression Detected (${newlyFailingCount} new failure${newlyFailingCount === 1 ? "" : "s"})`;
    }
    if (upgRun.exit_code === 0 && upgRun.passed_count > 0) {
      return "Passed Sandbox Verification";
    }
    return "Completed With Pre-existing Failures";
  })();

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link href={`/repos/${repoId}`} className="text-xs text-sky-400 hover:underline">
            ← Back to Repository
          </Link>
          <h1 className="mt-1 text-2xl font-bold text-slate-900 dark:text-white">{scenario.name}</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Target: <span className="font-mono text-sky-500 dark:text-sky-300">{formattedTargets}</span> •{" "}
            <span className="uppercase">{scenario.status}</span>
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          <button
            onClick={handleRunSimulation}
            disabled={simRunning}
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            {simRunning ? "Running Sandbox..." : "Run Sandbox Simulation"}
          </button>
          <button
            onClick={() => {
              setApprovalMode("approve");
              setShowApproval(true);
            }}
            className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-4 py-2 text-sm font-medium text-emerald-700 hover:bg-emerald-500/25 dark:text-emerald-200"
          >
            Approve PR Report Action
          </button>
          <button
            onClick={() => {
              setApprovalMode("reject");
              setShowApproval(true);
            }}
            className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2 text-sm font-medium text-rose-700 hover:bg-rose-500/25 dark:text-rose-200"
          >
            Reject Upgrade
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      {simJob && (
        <div className="rounded-xl border border-sky-500/40 bg-sky-500/10 p-4 text-sm text-sky-200">
          <div className="flex items-center justify-between">
            <span>
              Simulation Job ({simJob.status}) —{" "}
              {SCENARIO_STAGE_LABELS[simJob.current_step || "queued"] ||
                simJob.current_step ||
                "queued"}
            </span>
            <span className="font-mono">{simJob.progress_pct}%</span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full bg-sky-500 transition-all"
              style={{ width: `${simJob.progress_pct}%` }}
            />
          </div>
          {simJob.error_message && (
            <p className="mt-2 text-xs text-rose-300">{simJob.error_message}</p>
          )}
        </div>
      )}

      {approvalMsg && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 p-3 text-sm text-emerald-300">
          {approvalMsg}
        </div>
      )}

      {/* Concise Outcome Summary */}
      <section className="grid grid-cols-2 gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs sm:grid-cols-3 lg:grid-cols-5">
        <div>
          <div className="text-slate-400">Package &amp; Target</div>
          <div className="mt-1 font-mono font-semibold text-sky-300">{formattedTargets}</div>
        </div>
        <div>
          <div className="text-slate-400">Install / Resolution</div>
          <div className="mt-1 font-semibold text-white">
            {scenarioDiff
              ? scenarioDiff.dry_run_success
                ? "Resolved cleanly"
                : "Conflicts / Incomplete"
              : "Checking..."}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Baseline Tests</div>
          <div className="mt-1 font-semibold text-slate-200">
            {baseRun
              ? `${baseRun.passed_count} pass / ${baseRun.failed_count} fail / ${baseRun.error_count} err`
              : "Not run"}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Upgraded Tests</div>
          <div className="mt-1 font-semibold text-slate-200">
            {upgRun
              ? `${upgRun.passed_count} pass / ${upgRun.failed_count} fail / ${upgRun.error_count} err`
              : "Not run"}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Final Outcome</div>
          <div
            className={`mt-1 font-semibold ${
              finalOutcome === "Passed Sandbox Verification"
                ? "text-emerald-400"
                : finalOutcome.startsWith("Regression")
                  ? "text-rose-400"
                  : "text-amber-300"
            }`}
          >
            {finalOutcome}
          </div>
        </div>
      </section>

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

      {scenarioDiff && (
        <details className="rounded-xl border border-slate-800 bg-slate-900/50 p-5">
          <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 text-base font-semibold text-white">
            <span>
              Expected Dependency Changes (+{scenarioDiff.added.length} added, {scenarioDiff.upgraded.length}{" "}
              upgraded, -{scenarioDiff.removed.length} removed)
            </span>
            <span
              className={`rounded px-2 py-0.5 text-xs font-semibold ${
                scenarioDiff.dry_run_success
                  ? "bg-emerald-500/20 text-emerald-300"
                  : "bg-amber-500/20 text-amber-300"
              }`}
            >
              {scenarioDiff.dry_run_success ? "Dry-Run Resolved Cleanly" : "Conflicts / Incomplete"}
            </span>
          </summary>

          <div className="mt-4 space-y-4">
            {scenarioDiff.package_transitions.length > 0 && (
              <div className="grid gap-3 md:grid-cols-2">
                {scenarioDiff.package_transitions.map((pt) => (
                  <div
                    key={pt.package}
                    className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs"
                  >
                    <div className="font-mono font-semibold text-sky-300">{pt.package}</div>
                    <div className="mt-1 text-slate-300">
                      Current: <code>{pt.current_version || "unpinned"}</code> → Proposed:{" "}
                      <code>{pt.proposed_version || pt.target_specifier}</code>
                    </div>
                    <div className="mt-1 text-slate-400">
                      Latest PyPI: <code>{pt.latest_pypi_version || "—"}</code>
                      {pt.is_outdated_in_base ? " • Base snapshot is outdated" : ""}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {scenarioDiff.conflicts.length > 0 && (
              <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
                <strong>Compatibility / Resolver Conflicts:</strong>{" "}
                {scenarioDiff.conflicts.join("; ")}
              </div>
            )}

            {scenarioDiff.proposed_vulnerabilities.length > 0 && (
              <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
                <strong>Vulnerabilities in Proposed Version(s):</strong>{" "}
                {scenarioDiff.proposed_vulnerabilities
                  .map((pv) => `${pv.package_name} (${pv.advisory_id}, ${pv.severity})`)
                  .join("; ")}
              </div>
            )}

            <div className="grid gap-3 sm:grid-cols-4 text-xs">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="text-emerald-400 font-semibold">Added ({scenarioDiff.added.length})</div>
                <div className="mt-1 font-mono text-slate-300">
                  {scenarioDiff.added.slice(0, 5).map((i) => `${i.name}@${i.new_version}`).join(", ") || "None"}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="text-amber-400 font-semibold">Upgraded ({scenarioDiff.upgraded.length})</div>
                <div className="mt-1 font-mono text-slate-300">
                  {scenarioDiff.upgraded.slice(0, 5).map((i) => `${i.name} ${i.old_version}→${i.new_version}`).join(", ") || "None"}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="text-rose-400 font-semibold">Removed ({scenarioDiff.removed.length})</div>
                <div className="mt-1 font-mono text-slate-300">
                  {scenarioDiff.removed.slice(0, 5).map((i) => i.name).join(", ") || "None"}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="text-slate-400 font-semibold">Downgraded ({scenarioDiff.downgraded.length})</div>
                <div className="mt-1 font-mono text-slate-300">
                  {scenarioDiff.downgraded.slice(0, 5).map((i) => i.name).join(", ") || "None"}
                </div>
              </div>
            </div>
          </div>
        </details>
      )}

      {scenario.static_risk_reasons.length > 0 && (
        <details className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <summary className="cursor-pointer text-sm font-semibold text-white">
            Pre-Upgrade Risk Rule Breakdown ({scenario.static_risk_reasons.length} rules)
          </summary>
          <ul className="mt-2 space-y-1.5 text-xs text-slate-300">
            {scenario.static_risk_reasons.map((r, i) => (
              <li key={`${r.rule_id}-${i}`}>
                <span className="font-mono text-amber-300">[{r.rule_id}]</span> (+{r.points} pts,{" "}
                {r.evidence_type}): {r.summary}
              </li>
            ))}
          </ul>
        </details>
      )}

      {testDiff && testDiff.unexecuted_tests.length > 0 && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/15 p-4 text-sm text-amber-200">
          <strong>Partial Test Coverage Disclosure:</strong> {testDiff.unexecuted_tests.length}{" "}
          tests were NOT run in targeted mode ({testDiff.unexecuted_tests.slice(0, 5).join(", ")}).
        </div>
      )}

      {testDiff && (testDiff.baseline || testDiff.upgraded) && (
        <section className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Baseline vs. Upgraded Test Diff</h2>
            <EvidenceBadge type="observed" />
          </div>
          {/* Concise Outcome Summary */}
      <section className="grid grid-cols-2 gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs sm:grid-cols-3 lg:grid-cols-5">
        <div>
          <div className="text-slate-400">Package &amp; Target</div>
          <div className="mt-1 font-mono font-semibold text-sky-300">{formattedTargets}</div>
        </div>
        <div>
          <div className="text-slate-400">Install / Resolution</div>
          <div className="mt-1 font-semibold text-white">
            {scenarioDiff
              ? scenarioDiff.dry_run_success
                ? "Resolved cleanly"
                : "Conflicts / Incomplete"
              : "Checking..."}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Baseline Tests</div>
          <div className="mt-1 font-semibold text-slate-200">
            {baseRun
              ? `${baseRun.passed_count} pass / ${baseRun.failed_count} fail / ${baseRun.error_count} err`
              : "Not run"}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Upgraded Tests</div>
          <div className="mt-1 font-semibold text-slate-200">
            {upgRun
              ? `${upgRun.passed_count} pass / ${upgRun.failed_count} fail / ${upgRun.error_count} err`
              : "Not run"}
          </div>
        </div>
        <div>
          <div className="text-slate-400">Final Outcome</div>
          <div
            className={`mt-1 font-semibold ${
              finalOutcome === "Passed Sandbox Verification"
                ? "text-emerald-400"
                : finalOutcome.startsWith("Regression")
                  ? "text-rose-400"
                  : "text-amber-300"
            }`}
          >
            {finalOutcome}
          </div>
        </div>
      </section>

      <div className="grid gap-4 md:grid-cols-2">
            {[testDiff.baseline, testDiff.upgraded].map((run) =>
              run ? (
                <div key={run.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
                  <div className="flex items-center justify-between font-semibold uppercase text-slate-200">
                    <span>{run.run_role} Run</span>
                    <span className={run.exit_code === 0 ? "text-emerald-300" : "text-rose-300"}>
                      exit={run.exit_code} • {run.duration_ms}ms
                    </span>
                  </div>
                  <div className="mt-2 text-slate-300">
                    {run.passed_count} passed · {run.failed_count} failed · {run.error_count} errors ·{" "}
                    {run.skipped_count} skipped
                  </div>
                  <div className="mt-1 truncate text-slate-500">
                    Image: <code>{run.container_image}</code>
                  </div>
                  {run.logs_excerpt && (
                    <details className="mt-2">
                      <summary className="cursor-pointer text-sky-400 hover:underline">
                        View sandbox execution output
                      </summary>
                      <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-2 font-mono text-[11px] text-slate-300">
                        {run.logs_excerpt}
                      </pre>
                    </details>
                  )}
                </div>
              ) : null
            )}
          </div>

          {testDiff.newly_failing.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-sm font-semibold text-rose-300">
                Newly Failing Tests ({testDiff.newly_failing.length})
              </h3>
              {testDiff.newly_failing.map((t, idx) => (
                <details
                  key={`${t.nodeid}-${idx}`}
                  open
                  className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-4 text-xs"
                >
                  <summary className="cursor-pointer font-mono font-semibold text-rose-200">
                    {t.nodeid} — {t.error_type}: {t.message}
                  </summary>
                  {t.traceback && (
                    <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-slate-950 p-3 text-slate-300">
                      {t.traceback}
                    </pre>
                  )}
                </details>
              ))}
            </div>
          )}

          {testDiff.preexisting_failures.length > 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-3 text-xs text-slate-400">
              Pre-existing failures (failed in both baseline and upgraded):{" "}
              {testDiff.preexisting_failures.map((t) => t.nodeid).join(", ")}
            </div>
          )}
        </section>
      )}

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Findings & Evidence</h2>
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
          {visibleFindings.length === 0 ? (
            <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">
              No findings match the current filter.
            </p>
          ) : (
            visibleFindings.map((f) => (
              <div key={f.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-white">{f.title}</div>
                  <EvidenceBadge type={f.evidence_type} />
                </div>
                <p className="mt-2 text-sm text-slate-300">{f.explanation}</p>
                {f.affected_paths.length > 0 && (
                  <p className="mt-1 font-mono text-xs text-slate-400">
                    Affected: {f.affected_paths.join(", ")}
                  </p>
                )}
                {f.uncertainty && (
                  <p className="mt-1 text-xs italic text-slate-400">Uncertainty: {f.uncertainty}</p>
                )}
              </div>
            ))
          )}
        </div>
      </section>

      {recommendations.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Recommendations</h2>
          <div className="space-y-3">
            {recommendations.map((rec) => (
              <div key={rec.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-white">
                    #{rec.rank} {rec.plan_type} ({rec.validation_status})
                  </span>
                  <EvidenceBadge type={rec.evidence_type} />
                </div>
                <p className="mt-2 text-slate-300">{rec.rationale}</p>
              </div>
            ))}
          </div>
        </section>
      )}

      {report && (
        <section className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Upgrade Report Summary</h2>
              <p className="text-xs text-slate-400">
                Outcome: <span className="font-semibold text-slate-200">{finalOutcome}</span> • Static:{" "}
                {scenario.static_risk_level ?? "—"} • Observed: {scenario.observed_risk_level ?? "pending"}
              </p>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={handleCopyMarkdown}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:border-slate-400 dark:border-slate-700 dark:text-slate-200 dark:hover:border-slate-500"
              >
                {copiedReport ? "Copied!" : "Copy Markdown"}
              </button>
              <button
                type="button"
                onClick={handleDownloadMarkdown}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:border-slate-400 dark:border-slate-700 dark:text-slate-200 dark:hover:border-slate-500"
              >
                Download .md
              </button>
            </div>
          </div>
          <details className="text-xs">
            <summary className="cursor-pointer font-medium text-sky-400 hover:underline">
              View Full Partitioned Technical Report (Markdown)
            </summary>
            <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950 p-4 text-xs text-slate-200">
              {report.markdown}
            </pre>
          </details>
        </section>
      )}

      <section className="grid gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <h2 className="text-sm font-semibold text-white">Recorded Decisions ({approvals.length})</h2>
          {approvals.length === 0 ? (
            <p className="mt-2 text-xs text-slate-400">No approval or rejection decisions recorded yet.</p>
          ) : (
            <ul className="mt-2 space-y-2 text-xs text-slate-300">
              {approvals.map((a) => (
                <li key={a.id} className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="font-medium text-white">
                    {a.status.toUpperCase()} • {a.action} ({a.target_ref})
                  </div>
                  <div className="text-slate-400">
                    Reviewer: {a.approved_by} • {a.approved_at}
                  </div>
                  {a.reviewer_comment && <div className="mt-1 text-slate-300">{a.reviewer_comment}</div>}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <h2 className="text-sm font-semibold text-white">Audit Log ({auditLogs.length})</h2>
          {auditLogs.length === 0 ? (
            <p className="mt-2 text-xs text-slate-400">No audit events recorded yet.</p>
          ) : (
            <ul className="mt-2 space-y-2 text-xs text-slate-300">
              {auditLogs.map((log) => (
                <li key={log.id} className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="font-mono text-sky-300">{log.event_type}</div>
                  <div className="text-slate-400">
                    Actor: {log.actor} • {log.created_at}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      {showApproval && report && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form
            onSubmit={handleSubmitDecision}
            className="w-full max-w-lg space-y-4 rounded-xl border border-slate-700 bg-slate-900 p-6"
          >
            <h3 className="text-lg font-bold text-white">
              {approvalMode === "approve"
                ? "Confirm Explicit PR Action Approval"
                : "Record Upgrade Rejection"}
            </h3>
            <p className="text-xs text-sky-300">
              Decision will be recorded under your authenticated reviewer session along with the{" "}
              <code>SHA-256</code> report payload hash.
            </p>
            {approvalMode === "approve" && (
              <>
                <p className="text-xs text-slate-400">
                  Action: <code>publish_pr_comment</code> • Payload SHA256:{" "}
                  <code className="break-all">{report.payload_hash}</code>
                </p>
                <input
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500"
                  placeholder="Target PR ref (e.g. PR#42)"
                  value={targetRef}
                  onChange={(e) => setTargetRef(e.target.value)}
                  required
                />
              </>
            )}
            <textarea
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500"
              placeholder="Reviewer comment"
              value={reviewerComment}
              onChange={(e) => setReviewerComment(e.target.value)}
              rows={3}
            />
            <div className="flex justify-end gap-3">
              <button
                type="button"
                disabled={submittingDecision}
                onClick={() => setShowApproval(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-sm text-slate-200 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submittingDecision}
                className={`rounded-lg px-4 py-2 text-sm font-semibold text-slate-950 disabled:opacity-50 ${
                  approvalMode === "approve" ? "bg-emerald-500" : "bg-rose-400"
                }`}
              >
                {submittingDecision
                  ? "Recording..."
                  : approvalMode === "approve"
                    ? "Record Approval"
                    : "Record Rejection"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
