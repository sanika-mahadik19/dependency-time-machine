export type EvidenceType = "observed" | "static" | "inferred";
export type RiskLevel = "low" | "medium" | "high" | "critical";
export type Severity = "info" | "low" | "medium" | "high" | "critical";

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  role: string;
  created_at: string;
}

export interface RepositorySummary {
  id: string;
  name: string;
  slug: string;
  ecosystem: string;
  source_type: string;
  default_branch: string;
  test_command: string;
  python_version: string;
  created_at: string;
}

export interface SnapshotSummary {
  id: string;
  repository_id: string;
  commit_sha: string;
  commit_message: string | null;
  committed_at: string | null;
  manifest_hashes: Record<string, string>;
  analyzer_version: string;
  status: string;
  stats: Record<string, unknown>;
  created_at: string;
}

export interface RepositoryDetail extends RepositorySummary {
  source_uri: string;
  snapshots: SnapshotSummary[];
}

export interface PackageNodeDTO {
  id: string;
  name: string;
  ecosystem: string;
  specifier: string | null;
  resolved_version: string | null;
  is_direct: boolean;
  depth: number;
  pypi_metadata: Record<string, unknown>;
  source: string;
  vulnerability_count: number;
  latest_version?: string | null;
  is_outdated?: boolean;
  dependency_scope?: string;
  dependency_group?: string | null;
}

export interface DependencyEdgeDTO {
  id: string;
  parent_node_id: string | null;
  child_node_id: string;
  parent_name: string | null;
  child_name: string;
  constraint_expr: string;
  edge_type: string;
  extras: string[];
  environment_marker: string | null;
}

export interface GraphResponse {
  snapshot_id: string;
  commit_sha: string;
  nodes: PackageNodeDTO[];
  edges: DependencyEdgeDTO[];
  stats: Record<string, unknown>;
  graph_status?: string;
  status_message?: string;
  group_nodes?: PackageNodeDTO[];
  group_edges?: DependencyEdgeDTO[];
  unresolved_details?: Array<{ package_name: string; reason: string }>;
}

export interface DashboardRiskPackage {
  name: string;
  version: string | null;
  repository_name: string;
  risk_level: RiskLevel;
  advisory_ids: string[];
}

export interface DashboardSummary {
  repository_count: number;
  snapshot_count: number;
  total_dependencies: number;
  direct_dependencies: number;
  transitive_dependencies: number;
  vulnerable_dependencies: number;
  critical_high_vulnerabilities: number;
  outdated_dependencies: number;
  pending_simulations: number;
  completed_scenarios?: number;
  successful_scenarios: number;
  pending_approvals: number;
  vulnerability_count: number;
  failed_jobs: number;
  osv_scan_status: "complete" | "incomplete" | "not_requested";
  risk_distribution: {
    critical: number;
    high: number;
    medium: number;
    low: number;
    unknown: number;
  };
  risk_breakdown: {
    denominator: number;
    denominator_label: string;
    safe_count: number;
    categories: {
      critical: { count: number; percentage: number; packages: DashboardRiskPackage[] };
      high: { count: number; percentage: number; packages: DashboardRiskPackage[] };
      medium: { count: number; percentage: number; packages: DashboardRiskPackage[] };
      low: { count: number; percentage: number; packages: DashboardRiskPackage[] };
    };
  };
  recent_scenarios: Array<{
    id: string;
    repository_id: string;
    repository_name?: string;
    name: string;
    status: string;
    static_risk_level: RiskLevel | null;
    observed_risk_level?: RiskLevel | null;
    created_at: string;
  }>;
  recent_repositories: Array<{
    id: string;
    name: string;
    source_type: string;
    python_version: string;
    latest_snapshot_id: string | null;
    latest_commit_sha: string | null;
    node_count: number;
    vulnerability_count: number;
    created_at: string;
  }>;
  recent_alerts: Array<{
    id: string;
    advisory_id: string;
    package_name: string;
    severity: Severity;
    cvss_score: number | null;
    repository_id: string | null;
    repository_name: string;
    summary: string;
  }>;
  recent_jobs: Array<{
    id: string;
    job_type: string;
    repository_id: string | null;
    repository_name: string;
    scenario_id: string | null;
    status: "queued" | "running" | "completed" | "failed";
    progress_pct: number;
    current_step: string | null;
    error_message: string | null;
    created_at: string;
    finished_at: string | null;
  }>;
  dependency_trends: Array<{
    label: string;
    node_count: number;
    direct_count: number;
    vulnerability_count: number;
    created_at: string;
  }>;
}

export interface PortfolioVulnerability {
  id: string;
  package_name: string;
  resolved_version: string | null;
  latest_version: string | null;
  is_outdated: boolean;
  advisory_id: string;
  aliases: string[];
  severity: Severity;
  risk_category: string;
  cvss_score: number | null;
  affected_ranges: Array<{
    type?: string;
    events?: Array<Record<string, string>>;
  }>;
  fixed_versions: string[];
  summary: string;
  references: Array<{ label: string; url: string }>;
  retrieved_at: string;
  snapshot_id: string | null;
  snapshot_commit_sha: string | null;
  repository_id: string | null;
  repository_name: string;
}

export interface VulnerabilitiesPortfolioResponse {
  items: PortfolioVulnerability[];
  scan_summary: {
    total_snapshots_checked: number;
    complete_scans: number;
    incomplete_or_failed_scans: number;
    not_requested_scans: number;
    incomplete_resolution_scans?: number;
  };
}

export interface PortfolioScenario {
  id: string;
  repository_id: string;
  repository_name: string;
  base_snapshot_id: string;
  name: string;
  status: string;
  target_packages: Record<string, string>;
  static_risk_level: RiskLevel | null;
  static_risk_score: number | null;
  observed_risk_level: RiskLevel | null;
  findings_count: number;
  approval_status: string;
  created_at: string;
  completed_at: string | null;
}

export interface PortfolioReport {
  scenario_id: string;
  repository_id: string;
  repository_name: string;
  scenario_name: string;
  status: string;
  target_packages: Record<string, string>;
  static_risk_level: RiskLevel | null;
  static_risk_score: number | null;
  observed_risk_level: RiskLevel | null;
  baseline_passed: number | null;
  baseline_failed: number | null;
  upgraded_passed: number | null;
  upgraded_failed: number | null;
  approval_status: string;
  approved_by: string | null;
  created_at: string;
}

export interface PortfolioApprovalsResponse {
  pending_scenarios: Array<{
    scenario_id: string;
    repository_id: string;
    repository_name: string;
    scenario_name: string;
    status: string;
    target_packages: Record<string, string>;
    package_transitions: Array<{
      package: string;
      current_version: string | null;
      proposed_version: string | null;
      target_specifier: string;
    }>;
    vulnerability_impact: {
      resolved_vulns_count: number;
      proposed_vulns_count: number;
    };
    test_run_summary: {
      exit_code: number;
      passed: number;
      failed: number;
    } | null;
    static_risk_level: RiskLevel | null;
    static_risk_score: number | null;
    observed_risk_level: RiskLevel | null;
    payload_hash: string;
    created_at: string;
  }>;
  decisions: Array<{
    id: string;
    scenario_id: string;
    scenario_name: string;
    repository_id: string | null;
    repository_name: string;
    action: string;
    target_ref: string;
    payload_hash: string;
    status: string;
    approved_by: string;
    reviewer_comment: string;
    approved_at: string;
    executed_at: string | null;
  }>;
  audit_logs: Array<{
    id: string;
    actor: string;
    event_type: string;
    approval_id: string | null;
    event_metadata: Record<string, unknown>;
    created_at: string;
  }>;
}

export interface GeneratedReportRecord {
  id: string;
  report_type: "repository" | "portfolio";
  repository_id: string | null;
  title: string;
  status: string;
  payload_hash: string;
  markdown: string;
  report_data: {
    structured_report?: {
      executive_summary?: {
        overall_status?: string;
        summary?: string;
      };
    };
  };
  created_at: string;
}

export interface ScenarioDependencyDiffResponse {
  scenario_id: string;
  scenario_name: string;
  base_snapshot_id: string;
  dry_run_success: boolean;
  conflicts: string[];
  package_transitions: Array<{
    package: string;
    current_version: string | null;
    proposed_version: string | null;
    target_specifier: string;
    is_outdated_in_base: boolean;
    latest_pypi_version: string | null;
  }>;
  proposed_vulnerabilities: Array<{
    package_name: string;
    advisory_id: string;
    severity: string;
    summary: string;
    fixed_versions: string[];
  }>;
  added: Array<{
    name: string;
    old_version: string | null;
    new_version: string | null;
    is_direct: boolean;
    baseline_advisories?: string[];
  }>;
  removed: Array<{
    name: string;
    old_version: string | null;
    new_version: string | null;
    is_direct: boolean;
    baseline_advisories?: string[];
  }>;
  upgraded: Array<{
    name: string;
    old_version: string | null;
    new_version: string | null;
    is_direct: boolean;
    baseline_advisories?: string[];
  }>;
  downgraded: Array<{
    name: string;
    old_version: string | null;
    new_version: string | null;
    is_direct: boolean;
    baseline_advisories?: string[];
  }>;
  unchanged: Array<{
    name: string;
    old_version: string | null;
    new_version: string | null;
    is_direct: boolean;
    baseline_advisories?: string[];
  }>;
}

export interface ChatProposedAction {
  action_type: "create_scenario" | "generate_report";
  title: string;
  description: string;
  params: Record<string, unknown>;
  _consumed?: boolean;
}

export interface ChatMessageDTO {
  id: string;
  conversation_id: string;
  repository_id: string | null;
  role: "user" | "assistant" | "system";
  content: string;
  tool_calls_used: string[];
  suggested_actions: ChatProposedAction[];
  feedback: "helpful" | "not_helpful" | null;
  provider_metadata: {
    provider?: string;
    model?: string;
    fallback?: boolean;
    reason?: string;
    usage?: {
      input_tokens?: number;
      output_tokens?: number;
      total_tokens?: number;
    };
  };
  created_at: string;
}

export interface ChatConversationSummary {
  id: string;
  repository_id: string | null;
  title: string;
  beginner_mode: boolean;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface ChatConversationDetail extends ChatConversationSummary {
  messages: ChatMessageDTO[];
}

export interface RiskReasonDTO {
  rule_id: string;
  signal_name: string;
  points: number;
  evidence_type: EvidenceType;
  summary: string;
}

export interface ScenarioDetail {
  id: string;
  repository_id: string;
  base_snapshot_id: string;
  name: string;
  target_packages: Record<string, string>;
  status: string;
  static_risk_level: RiskLevel | null;
  static_risk_score: number | null;
  static_risk_reasons: RiskReasonDTO[];
  observed_risk_level: RiskLevel | null;
  observed_risk_reasons: RiskReasonDTO[];
  resolution_result: Record<string, unknown>;
  test_selection_mode: "full" | "targeted";
  created_at: string;
  completed_at: string | null;
}

export interface FindingDTO {
  id: string;
  category: string;
  severity: Severity;
  evidence_type: EvidenceType;
  title: string;
  explanation: string;
  affected_paths: string[];
  evidence_refs: { type: string; id: string; detail: string }[];
  uncertainty: string | null;
}

export interface JobStatusResponse {
  id: string;
  job_type: string;
  status: "queued" | "running" | "completed" | "failed";
  progress_pct: number;
  current_step: string | null;
  error_message: string | null;
  result_ref: Record<string, unknown>;
}

export interface ApiUsageDTO {
  id: string;
  snapshot_id: string;
  package_name: string;
  file_path: string;
  line_number: number;
  col_offset: number;
  symbol_path: string;
  usage_kind: string;
  snippet: string;
}

export interface PackageVersionComparison {
  snapshot_id: string;
  package_name: string;
  current_version: string | null;
  compared_version: string | null;
  compatibility_status: "compared" | "candidate_unavailable";
  available_versions: string[];
  latest_version: string | null;
  metadata_error?: string | null;
  api_changes: Array<{
    symbol_path: string;
    change_type: string;
    introduced_in_version: string;
    replacement_symbol: string | null;
    details: string;
    file_path: string;
    line_number: number;
  }>;
  api_usages?: ApiUsageDTO[];
  osv_advisories: Array<{
    id: string;
    advisory_id: string;
    severity: string;
    fixed_versions: string[];
    summary: string;
  }>;
  blast_radius: {
    upstream_packages?: string[];
    direct_dependents?: string[];
    sample_paths?: string[];
  };
}

export interface TestRunSummary {
  id: string;
  run_role: string;
  container_image: string;
  command: string;
  exit_code: number;
  duration_ms: number;
  total_tests: number;
  passed_count: number;
  failed_count: number;
  error_count: number;
  skipped_count: number;
  unexecuted_tests: string[];
  logs_excerpt: string;
}

export interface TestCaseDiffItem {
  nodeid: string;
  status: string;
  duration_ms: number;
  error_type: string;
  message: string;
  traceback: string;
}

export interface RecommendationDTO {
  id: string;
  rank: number;
  plan_type: string;
  candidate_plan: Record<string, unknown>;
  evidence_type: EvidenceType;
  validation_status: string;
  rationale: string;
  trade_offs: Record<string, unknown>;
}

export interface ApprovalDTO {
  id: string;
  action: string;
  target_ref: string;
  payload_hash: string;
  approved_by: string;
  status: string;
  reviewer_comment: string;
  approved_at: string;
  executed_at: string | null;
}

export interface AuditLogDTO {
  id: string;
  actor: string;
  event_type: string;
  event_metadata: Record<string, unknown>;
  created_at: string;
}
