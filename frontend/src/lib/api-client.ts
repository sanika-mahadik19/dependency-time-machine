import type {
  FindingDTO,
  GraphResponse,
  JobStatusResponse,
  PackageVersionComparison,
  RepositoryDetail,
  RepositorySummary,
  ScenarioDetail,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/api/v1";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`API ${resp.status}: ${errText}`);
  }
  return (await resp.json()) as T;
}

export const dtmApi = {
  listRepositories: () =>
    apiFetch<{ items: RepositorySummary[]; total: number }>("/repositories"),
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
      baseline: Record<string, unknown> | null;
      upgraded: Record<string, unknown> | null;
      newly_failing: Array<{ nodeid: string; error_type: string; message: string; traceback: string }>;
      newly_passing: Array<{ nodeid: string }>;
      preexisting_failures: Array<{ nodeid: string }>;
      unexecuted_tests: string[];
    }>(`/scenarios/${scenarioId}/test-runs`),
  getScenarioFindings: (scenarioId: string) =>
    apiFetch<FindingDTO[]>(`/scenarios/${scenarioId}/findings`),
  getScenarioReport: (scenarioId: string) =>
    apiFetch<{ markdown: string; payload_hash: string }>(`/scenarios/${scenarioId}/report`),
  createApproval: (
    scenarioId: string,
    payload: {
      action: string;
      target_ref: string;
      approved_by: string;
      confirm_payload_hash: string;
    }
  ) =>
    apiFetch<{ id: string; approved_at: string }>(`/scenarios/${scenarioId}/approvals`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
