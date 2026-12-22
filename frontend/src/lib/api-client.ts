import type {
  ApprovalDTO,
  AuditLogDTO,
  ChatConversationDetail,
  ChatConversationSummary,
  ChatMessageDTO,
  DashboardSummary,
  FindingDTO,
  GeneratedReportRecord,
  GraphResponse,
  JobStatusResponse,
  PackageVersionComparison,
  PortfolioApprovalsResponse,
  PortfolioReport,
  PortfolioScenario,
  RecommendationDTO,
  RepositoryDetail,
  RepositorySummary,
  ScenarioDependencyDiffResponse,
  ScenarioDetail,
  SnapshotSummary,
  TestCaseDiffItem,
  TestRunSummary,
  UserProfile,
  VulnerabilitiesPortfolioResponse,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/api/v1";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function parseApiErrorDetail(rawText: string, status: number): string {
  try {
    const parsed = JSON.parse(rawText) as { detail?: unknown };
    if (typeof parsed.detail === "string") {
      return parsed.detail;
    }
    if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const first = parsed.detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
  } catch {
    // Plain text fallback
  }
  return rawText || `Request failed (${status})`;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!resp.ok) {
    const errText = await resp.text();
    const detail = parseApiErrorDetail(errText, resp.status);
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

export const dtmApi = {
  // Authentication & user profile
  register: (payload: { email: string; full_name: string; password: string }) =>
    apiFetch<{ message: string; user: UserProfile }>("/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  login: (payload: { email: string; password: string }) =>
    apiFetch<{ message: string; user: UserProfile }>("/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  logout: () =>
    apiFetch<{ message: string; user: null }>("/auth/logout", {
      method: "POST",
    }),
  getMe: () => apiFetch<UserProfile>("/auth/me"),
  updateMe: (payload: {
    full_name?: string;
    current_password?: string;
    new_password?: string;
  }) =>
    apiFetch<UserProfile>("/auth/me", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  // Dashboard & Portfolio views
  getDashboardSummary: (repoId?: string) =>
    apiFetch<DashboardSummary>(
      `/dashboard/summary${repoId ? `?repo_id=${encodeURIComponent(repoId)}` : ""}`
    ),
  listPortfolioVulnerabilities: (params?: {
    severity?: string;
    repo_id?: string;
    search?: string;
    sort_by?: "severity" | "package_name" | "risk";
    sort_dir?: "asc" | "desc";
  }) => {
    const qs = new URLSearchParams();
    if (params?.severity) qs.set("severity", params.severity);
    if (params?.repo_id) qs.set("repo_id", params.repo_id);
    if (params?.search) qs.set("search", params.search);
    if (params?.sort_by) qs.set("sort_by", params.sort_by);
    if (params?.sort_dir) qs.set("sort_dir", params.sort_dir);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<VulnerabilitiesPortfolioResponse>(`/vulnerabilities${suffix}`);
  },
  listPortfolioScenarios: (params?: { repo_id?: string; status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.repo_id) qs.set("repo_id", params.repo_id);
    if (params?.status) qs.set("status", params.status);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<PortfolioScenario[]>(`/scenarios${suffix}`);
  },
  listPortfolioReports: () => apiFetch<PortfolioReport[]>("/reports"),
  generateReport: (payload: { report_type: "repository" | "portfolio"; repository_id?: string }) =>
    apiFetch<GeneratedReportRecord>("/reports/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listGeneratedReportsHistory: () => apiFetch<GeneratedReportRecord[]>("/reports/history"),
  downloadGeneratedReport: async (
    reportId: string,
    format: "pdf" | "markdown" | "json"
  ): Promise<Blob> => {
    const resp = await fetch(`${API_BASE}/reports/${reportId}/download?format=${format}`, {
      credentials: "include",
      cache: "no-store",
    });
    if (!resp.ok) {
      const errText = await resp.text();
      throw new ApiError(resp.status, parseApiErrorDetail(errText, resp.status));
    }
    return resp.blob();
  },
  listPortfolioApprovals: (statusFilter?: string) =>
    apiFetch<PortfolioApprovalsResponse>(
      `/approvals${statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ""}`
    ),

  // Repositories & Snapshots
  listRepositories: () =>
    apiFetch<{ items: RepositorySummary[]; total: number }>("/repositories?limit=100"),
  deleteRepository: (repoId: string) =>
    apiFetch<void>(`/repositories/${repoId}`, { method: "DELETE" }),
  getRepository: (repoId: string) => apiFetch<RepositoryDetail>(`/repositories/${repoId}`),
  listRepositorySnapshots: (repoId: string) =>
    apiFetch<{ items: SnapshotSummary[]; total: number }>(`/repositories/${repoId}/snapshots?limit=50`),
  registerRepository: (payload: {
    name: string;
    source_type: "local_path" | "git_url";
    source_uri: string;
    test_command?: string;
    python_version?: string;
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
  createSnapshots: (repoId: string, commitShas: string[]) =>
    apiFetch<{ job_id: string; status: string; poll_url: string }>(
      `/repositories/${repoId}/snapshots`,
      { method: "POST", body: JSON.stringify({ commit_shas: commitShas }) }
    ),
  listSnapshotVulnerabilities: (snapshotId: string) =>
    apiFetch<
      Array<{
        id: string;
        package_name: string;
        advisory_id: string;
        aliases: string[];
        severity: string;
        cvss_score: number | null;
        fixed_versions: string[];
        summary: string;
      }>
    >(`/snapshots/${snapshotId}/vulnerabilities`),
  diffSnapshots: (baseId: string, targetId: string) =>
    apiFetch<{
      added: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
      removed: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
      upgraded: Array<{ name: string; from_version: string; to_version: string; is_direct?: boolean; advisories?: string[] }>;
      downgraded: Array<{ name: string; from_version: string; to_version: string; is_direct?: boolean; advisories?: string[] }>;
      unchanged: Array<{ name: string; version: string | null; is_direct?: boolean; advisories?: string[] }>;
      unchanged_count: number;
      identical: boolean;
    }>(`/snapshots/diff?base_snapshot_id=${baseId}&target_snapshot_id=${targetId}`),
  getScenarioDiff: (scenarioId: string) =>
    apiFetch<ScenarioDependencyDiffResponse>(`/scenarios/${scenarioId}/diff`),
  comparePackageVersions: (snapshotId: string, pkg: string, targetVersion?: string) =>
    apiFetch<PackageVersionComparison>(
      `/snapshots/${snapshotId}/packages/${encodeURIComponent(pkg)}/versions${targetVersion ? `?target_version=${encodeURIComponent(targetVersion)}` : ""
      }`
    ),

  // Scenarios, Sandbox Simulation, AI Investigation, Reports & Approvals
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
    apiFetch<{ job_id: string; status?: string }>(`/scenarios/${scenarioId}/run`, {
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
          id?: string;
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

  // Dependency Intelligence Assistant (Chatbot)
  getChatSuggestions: (repositoryId?: string) =>
    apiFetch<{ suggestions: string[] }>(
      `/chat/suggestions${repositoryId ? `?repository_id=${encodeURIComponent(repositoryId)}` : ""}`
    ),
  listChatConversations: () => apiFetch<ChatConversationSummary[]>("/chat/conversations"),
  createChatConversation: (payload: {
    repository_id?: string | null;
    title?: string;
    beginner_mode?: boolean;
  }) =>
    apiFetch<ChatConversationDetail>("/chat/conversations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getChatConversation: (conversationId: string) =>
    apiFetch<ChatConversationDetail>(`/chat/conversations/${conversationId}`),
  updateChatConversation: (
    conversationId: string,
    payload: {
      title?: string;
      repository_id?: string | null;
      clear_repository?: boolean;
      beginner_mode?: boolean;
    }
  ) =>
    apiFetch<ChatConversationSummary>(`/chat/conversations/${conversationId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteChatConversation: (conversationId: string) =>
    apiFetch<void>(`/chat/conversations/${conversationId}`, { method: "DELETE" }),
  sendChatMessage: (
    conversationId: string,
    payload: { content: string; repository_id?: string | null; beginner_mode?: boolean }
  ) =>
    apiFetch<ChatMessageDTO>(`/chat/conversations/${conversationId}/messages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  submitChatFeedback: (messageId: string, feedback: "helpful" | "not_helpful") =>
    apiFetch<ChatMessageDTO>(`/chat/messages/${messageId}/feedback`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    }),
  confirmChatAction: (payload: {
    conversation_id: string;
    message_id: string;
    action_type: "create_scenario" | "generate_report";
    params: Record<string, unknown>;
  }) =>
    apiFetch<{
      status: string;
      action_type: string;
      url: string;
      download_pdf_url?: string;
      title?: string;
      scenario_id?: string;
      report_id?: string;
    }>("/chat/actions/confirm", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
