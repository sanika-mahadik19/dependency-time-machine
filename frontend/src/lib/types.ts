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
}

export interface DashboardSummary {
  repository_count: number;
  snapshot_count: number;
  total_dependencies: number;
  vulnerable_dependencies: number;
  critical_high_vulnerabilities: number;
  outdated_dependencies: number;
  pending_simulations: number;
  successful_scenarios: number;
  pending_approvals: number;
  vulnerability_count: number;
  failed_jobs: number;
  risk_distribution: {
    critical: number;
    high: number;
    medium: number;
    low: number;
    unknown: number;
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
  cvss_score: number | null;
  fixed_versions: string[];
  summary: string;
  retrieved_at: string;
  snapshot_id: string | null;
  repository_id: string | null;
  repository_name: string;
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
    static_risk_level: RiskLevel | null;
    observed_risk_level: RiskLevel | null;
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
    status: string;
    approved_by: string;
    reviewer_comment: string;
    approved_at: string;
  }>;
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
