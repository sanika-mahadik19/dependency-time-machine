export type EvidenceType = "observed" | "static" | "inferred";
export type RiskLevel = "low" | "medium" | "high" | "critical";
export type Severity = "info" | "low" | "medium" | "high" | "critical";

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

export interface PackageVersionComparison {
  snapshot_id: string;
  package_name: string;
  current_version: string | null;
  available_versions: string[];
  latest_version: string | null;
  api_changes: Array<{
    symbol_path: string;
    change_type: string;
    introduced_in_version: string;
    replacement_symbol: string | null;
    details: string;
    file_path: string;
    line_number: number;
  }>;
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
