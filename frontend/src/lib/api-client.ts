import type {
  ApprovalDTO,
  AuditLogDTO,
  FindingDTO,
  GraphResponse,
  JobStatusResponse,
  PackageVersionComparison,
  RecommendationDTO,
  RepositoryDetail,
  RepositorySummary,
  ScenarioDetail,
  TestCaseDiffItem,
  TestRunSummary,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/api/v1";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      "X-DTM-Reviewer": "local-reviewer",
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`API ${resp.status}: ${errText}`);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

export const dtmApi = {
  getDashboardSummary: () =>
    apiFetch<{
      repository_count: number;
      snapshot_count: number;
      pending_simulations: number;
      vulnerability_count: number;
      failed_jobs: number;
      recent_scenarios: Array<{
        id: string;
        repository_id: string;
        name: string;
        status: string;
        static_risk_level: string | null;
        created_at: string;
      }>;
    }>("/dashboard/summary"),
  listRepositories: () =>
    apiFetch<{ items: RepositorySummary[]; total: number }>("/repositories"),
  deleteRepository: (repoId: string) =>
    apiFetch<void>(`/repositories/${repoId}`, { method: "DELETE" }),
  getRepository: (repoId: string) => apiFetch<RepositoryDetail>(`/repositories/${repoId}`),
  registerRepository: (payload: {
    name: string;
    source_type: "local_path" | "git_url";
    source_uri: string;
    test_command?: string;
  }) =>
    apiFetch<{
      repository: RepositorySummary;
      job_id: string;
      status: JobStatusResponse["status"];
      poll_url: string;
    }>("/repositories", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  uploadRepositoryZip: (formData: FormData) =>
    apiFetch<{
      repository: RepositorySummary;
      job_id: string;
      status: JobStatusResponse["status"];
      poll_url: string;
    }>("/repositories/upload", {
      method: "POST",
      body: formData,
    }),
  getJob: (jobId: string) => apiFetch<JobStatusResponse>(`/jobs/${jobId}`),
  getSnapshotGraph: (snapshotId: string, depth?: number) =>
    apiFetch<GraphResponse>(
      `/snapshots/${snapshotId}/graph${depth ? `?depth=${depth}` : ""}`
    ),
  diffSnapshots: (baseId: string, targetId: string) =>
    apiFetch<{
      added: Array<{ name: string; version: string | null }>;
      removed: Array<{ name: string; version: string | null }>;
      upgraded: Array<{ name: string; from_version: string; to_version: string }>;
      downgraded: Array<{ name: string; from_version: string; to_version: string }>;
      unchanged_count: number;
    }>(`/snapshots/diff?base_snapshot_id=${baseId}&target_snapshot_id=${targetId}`),
  comparePackageVersions: (snapshotId: string, pkg: string, targetVersion?: string) =>
    apiFetch<PackageVersionComparison>(
      `/snapshots/${snapshotId}/packages/${encodeURIComponent(pkg)}/versions${
        targetVersion ? `?target_version=${encodeURIComponent(targetVersion)}` : ""
      }`
    ),
  listScenarios: (repoId: string) =>
    apiFetch<ScenarioDetail[]>(`/repositories/${repoId}/scenarios`),
  createScenario: (
    repoId: string,
    payload: {
      base_snapshot_id: string;
      name: string;
      target_packages: Record<string, string>;
      test_selection_mode?: "full" | "targeted";
    }
  ) =>
    apiFetch<ScenarioDetail>(`/repositories/${repoId}/scenarios`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getScenario: (scenarioId: string) => apiFetch<ScenarioDetail>(`/scenarios/${scenarioId}`),
  runScenario: (scenarioId: string) =>
    apiFetch<{ job_id: string }>(`/scenarios/${scenarioId}/run`, {
      method: "POST",
      body: JSON.stringify({ run_baseline: true, enable_llm_investigation: true }),
    }),
  getScenarioTestRuns: (scenarioId: string) =>
    apiFetch<{
      baseline: TestRunSummary | null;
      upgraded: TestRunSummary | null;
      newly_failing: TestCaseDiffItem[];
      newly_passing: TestCaseDiffItem[];
      preexisting_failures: TestCaseDiffItem[];
      unexecuted_tests: string[];
    }>(`/scenarios/${scenarioId}/test-runs`),
  getScenarioFindings: (scenarioId: string) =>
    apiFetch<FindingDTO[]>(`/scenarios/${scenarioId}/findings`),
  getScenarioRecommendations: (scenarioId: string) =>
    apiFetch<RecommendationDTO[]>(`/scenarios/${scenarioId}/recommendations`),
  getScenarioReport: (scenarioId: string) =>
    apiFetch<{ markdown: string; payload_hash: string }>(`/scenarios/${scenarioId}/report`),
  compareScenarios: (scenarioIds: string[]) =>
    apiFetch<{
      scenarios: Array<{
        scenario: ScenarioDetail;
        test_runs: Array<{
          run_role: string;
          exit_code: number;
          passed_count: number;
          failed_count: number;
          unexecuted_count: number;
        }>;
      }>;
    }>(`/scenarios/compare?scenario_ids=${encodeURIComponent(scenarioIds.join(","))}`),
  listApprovals: (scenarioId: string) =>
    apiFetch<ApprovalDTO[]>(`/scenarios/${scenarioId}/approvals`),
  createApproval: (
    scenarioId: string,
    payload: {
      action: string;
      target_ref: string;
      confirm_payload_hash: string;
      reviewer_comment?: string;
    }
  ) =>
    apiFetch<ApprovalDTO>(`/scenarios/${scenarioId}/approvals`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectApproval: (scenarioId: string, reviewerComment: string) =>
    apiFetch<ApprovalDTO>(`/scenarios/${scenarioId}/approvals/reject`, {
      method: "POST",
      body: JSON.stringify({ reviewer_comment: reviewerComment }),
    }),
  listScenarioAudit: (scenarioId: string) =>
    apiFetch<AuditLogDTO[]>(`/scenarios/${scenarioId}/audit`),
};
