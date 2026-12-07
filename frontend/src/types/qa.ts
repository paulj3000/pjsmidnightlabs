/**
 * QA Manager (v0.3) API types. This file is the contract between the React app and the
 * backend `qa` package: JSON field names here are exactly what the API returns/accepts.
 * Timestamps are ISO-8601 UTC strings. Enum values are snake_case.
 */

export type QaPriority = 'critical' | 'high' | 'medium' | 'low';
export type PlanStatus = 'draft' | 'ready' | 'in_progress' | 'blocked' | 'completed' | 'archived';
export type TestType =
  | 'manual'
  | 'unit'
  | 'integration'
  | 'end_to_end'
  | 'functional'
  | 'regression'
  | 'performance'
  | 'security'
  | 'accessibility'
  | 'compatibility'
  | 'smoke'
  | 'user_acceptance';
/** Only `passed` counts as passing; skipped/blocked/not_applicable/not_run never do. */
export type TestResult = 'not_run' | 'passed' | 'failed' | 'blocked' | 'skipped' | 'not_applicable';
export type RunStatus = 'in_progress' | 'completed' | 'aborted';
export type QaEnvironment = 'dev' | 'staging' | 'prod';
export type DefectSeverity = 'critical' | 'high' | 'medium' | 'low' | 'informational';
export type DefectStatus =
  | 'open'
  | 'triaged'
  | 'assigned'
  | 'in_development'
  | 'ready_for_retest'
  | 'retesting'
  | 'verified'
  | 'closed'
  | 'reopened'
  | 'deferred'
  | 'duplicate';
export type ReadinessStatus =
  'not_assessed' | 'in_progress' | 'blocked' | 'ready_for_approval' | 'approved' | 'rejected';
export type GateType =
  | 'manual_plans'
  | 'automated_suites'
  | 'github_checks'
  | 'code_review'
  | 'defect_threshold'
  | 'regression'
  | 'security'
  | 'performance'
  | 'owner_approval';
/** `unknown` and `incomplete` never satisfy a gate. */
export type GateResult = 'passed' | 'failed' | 'incomplete' | 'unknown' | 'not_applicable';

/** Counts by result. `pass_rate` is null when nothing has been executed (never a misleading 0%/100%). */
export interface ResultCounts {
  total: number;
  not_run: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  not_applicable: number;
  /** passed / (total - not_run - not_applicable) * 100, or null when that denominator is 0. */
  pass_rate: number | null;
}

// ------------------------------------------------------------------ settings

export interface QaSettings {
  project_id: string;
  /** Defects can only reach `closed` from `verified`, `deferred` or `duplicate` (default true). */
  require_verification_to_close: boolean;
  /** Default gates copied into new release candidates. */
  default_gates: QualityGate[];
  evidence_retention_days: number;
  version: number;
  updated_at?: string;
}

// ------------------------------------------------------------------ plans

export interface TestPlan {
  plan_id: string;
  project_id: string;
  name: string;
  description?: string;
  subsystem?: string;
  feature?: string;
  priority: QaPriority;
  owner?: string;
  /** Free-text tester names/emails; entries starting with `agt_` are agent ids. */
  assigned_testers: string[];
  target_release?: string;
  repository?: string;
  target_branch?: string;
  environment?: QaEnvironment;
  prerequisites?: string;
  acceptance_criteria?: string;
  status: PlanStatus;
  case_count: number;
  /** Set when duplicated from another plan. */
  source_plan_id?: string;
  /** Set on plans created from an approved regression recommendation. */
  recommendation_id?: string;
  metadata?: Record<string, string>;
  version: number;
  created_at: string;
  updated_at: string;
  created_by?: string;
  archived_at?: string;
  /** Latest result per case across the plan's runs (the most recent finalized execution of each case). */
  progress: PlanProgress;
}

export interface PlanProgress extends ResultCounts {
  run_count: number;
  last_run_id?: string;
  last_run_at?: string;
}

export interface TestPlanInput {
  name?: string;
  description?: string | null;
  subsystem?: string | null;
  feature?: string | null;
  priority?: QaPriority;
  owner?: string | null;
  assigned_testers?: string[];
  target_release?: string | null;
  repository?: string | null;
  target_branch?: string | null;
  environment?: QaEnvironment | null;
  prerequisites?: string | null;
  acceptance_criteria?: string | null;
  status?: PlanStatus;
  metadata?: Record<string, string>;
  /** Initial ordered case ids (create only). */
  case_ids?: string[];
  expected_version?: number;
}

export interface PlanCase {
  case_id: string;
  position: number;
  /** When set, runs use this case version instead of the case's current version. */
  pinned_version?: number;
  case: TestCaseSummary;
  latest_result?: TestResult;
  latest_run_id?: string;
}

export interface TestPlanDetail extends TestPlan {
  cases: PlanCase[];
}

// ------------------------------------------------------------------ cases

export interface TestStep {
  /** 1-based, ordered. */
  index: number;
  instruction: string;
  expected_result?: string;
}

export interface TestCaseSummary {
  case_id: string;
  title: string;
  feature?: string;
  priority: QaPriority;
  test_type: TestType;
  tags: string[];
  current_version: number;
  status: 'active' | 'archived';
  updated_at: string;
}

export interface TestCase extends TestCaseSummary {
  project_id: string;
  description?: string;
  preconditions?: string;
  steps: TestStep[];
  /** Overall expected result. */
  expected_result?: string;
  estimated_minutes?: number;
  requirements: string[];
  /** GitHub issue references: "owner/repo#123" or issue URLs. */
  github_issues: string[];
  /** Repository full names "owner/name". */
  repositories: string[];
  /** Repository-relative paths or glob patterns, e.g. "backend/qa/**". */
  source_paths: string[];
  /** Name of the linked automated test ("suite::classname::name" or free text). */
  automated_test_id?: string;
  metadata?: Record<string, string>;
  version: number;
  created_at: string;
  created_by?: string;
}

export interface TestCaseInput {
  title?: string;
  description?: string | null;
  feature?: string | null;
  preconditions?: string | null;
  steps?: Array<{ instruction: string; expected_result?: string }>;
  expected_result?: string | null;
  priority?: QaPriority;
  test_type?: TestType;
  estimated_minutes?: number | null;
  tags?: string[];
  requirements?: string[];
  github_issues?: string[];
  repositories?: string[];
  source_paths?: string[];
  automated_test_id?: string | null;
  metadata?: Record<string, string>;
  /** Optional note stored on the new version. */
  change_note?: string;
  expected_version?: number;
}

/** Immutable snapshot. Runs record the exact version executed. */
export interface TestCaseVersion {
  case_id: string;
  version: number;
  title: string;
  description?: string;
  preconditions?: string;
  steps: TestStep[];
  expected_result?: string;
  priority: QaPriority;
  test_type: TestType;
  feature?: string;
  tags: string[];
  change_note?: string;
  created_at: string;
  created_by?: string;
}

export interface CaseImportResult {
  created: number;
  updated: number;
  skipped: number;
  errors: Array<{ row: number; field?: string; issue: string }>;
  case_ids: string[];
}

export interface CaseExport {
  format: 'json' | 'csv';
  filename: string;
  content: string;
  count: number;
}

// ------------------------------------------------------------------ runs and executions

export interface TestRun {
  run_id: string;
  project_id: string;
  plan_id: string;
  plan_name: string;
  name?: string;
  repository?: string;
  branch?: string;
  commit_sha?: string;
  build_id?: string;
  environment: QaEnvironment;
  tester?: string;
  status: RunStatus;
  started_at: string;
  completed_at?: string;
  notes?: string;
  counts: ResultCounts;
  version: number;
  created_by?: string;
}

export interface TestRunInput {
  plan_id: string;
  name?: string;
  repository?: string;
  branch?: string;
  commit_sha?: string;
  build_id?: string;
  environment: QaEnvironment;
  tester?: string;
  notes?: string;
  /** Subset of the plan's cases (default: all). */
  case_ids?: string[];
}

export interface StepResult {
  index: number;
  result: TestResult;
  actual_result?: string;
  notes?: string;
  evidence_ids: string[];
}

export interface ExecutionSummary {
  run_id: string;
  case_id: string;
  case_version: number;
  title: string;
  position: number;
  result: TestResult;
  finalized: boolean;
  executed_by?: string;
  updated_at?: string;
  defect_ids: string[];
}

export interface TestExecution extends ExecutionSummary {
  /** Snapshot of the case version that is executed (immutable). */
  case_snapshot: TestCaseVersion;
  steps: StepResult[];
  notes?: string;
  evidence_ids: string[];
  started_at?: string;
  finalized_at?: string;
  version: number;
  corrections: ExecutionCorrection[];
}

export interface ExecutionCorrection {
  correction_id: string;
  from_result: TestResult;
  to_result: TestResult;
  reason: string;
  actor: string;
  at: string;
}

export interface TestRunDetail extends TestRun {
  executions: ExecutionSummary[];
}

export interface ExecutionSaveInput {
  steps?: Array<{
    index: number;
    result?: TestResult;
    actual_result?: string;
    notes?: string;
    evidence_ids?: string[];
  }>;
  /** Overall result; defaults to derived from steps when omitted on finalize. */
  result?: TestResult;
  notes?: string;
  evidence_ids?: string[];
  expected_version?: number;
}

// ------------------------------------------------------------------ defects

export interface DefectHistoryEntry {
  at: string;
  actor: string;
  action: 'created' | 'status_changed' | 'updated' | 'retest_recorded' | 'linked';
  from_status?: DefectStatus;
  to_status?: DefectStatus;
  fields?: string[];
  note?: string;
}

export interface Defect {
  defect_id: string;
  /** Human-readable key, e.g. "DEF-12" (unique within the project). */
  key: string;
  project_id: string;
  title: string;
  description?: string;
  severity: DefectSeverity;
  priority: QaPriority;
  status: DefectStatus;
  environment?: QaEnvironment;
  reproduction_steps?: string;
  expected_behavior?: string;
  actual_behavior?: string;
  affected_version?: string;
  affected_commit?: string;
  repository?: string;
  case_id?: string;
  case_version?: number;
  run_id?: string;
  /** "owner/repo#123" or a GitHub issue URL. */
  github_issue?: string;
  pull_requests: string[];
  /** Free-text developer, or an agent id (agt_...) */
  assignee?: string;
  assignee_type?: 'agent' | 'developer';
  evidence_ids: string[];
  resolution_notes?: string;
  fix_commit?: string;
  retest_result?: TestResult;
  retest_run_id?: string;
  duplicate_of?: string;
  /** v0.4: the corrective task created from this defect (one per defect), if any. */
  corrective_task_id?: string | null;
  tags: string[];
  metadata?: Record<string, string>;
  version: number;
  created_at: string;
  updated_at: string;
  created_by?: string;
  closed_at?: string;
}

export interface DefectDetail extends Defect {
  history: DefectHistoryEntry[];
  /** Statuses the current status may move to under the project's QA policy. */
  allowed_transitions: DefectStatus[];
}

export interface DefectInput {
  title?: string;
  description?: string | null;
  severity?: DefectSeverity;
  priority?: QaPriority;
  status?: DefectStatus;
  environment?: QaEnvironment | null;
  reproduction_steps?: string | null;
  expected_behavior?: string | null;
  actual_behavior?: string | null;
  affected_version?: string | null;
  affected_commit?: string | null;
  repository?: string | null;
  github_issue?: string | null;
  pull_requests?: string[];
  assignee?: string | null;
  resolution_notes?: string | null;
  fix_commit?: string | null;
  duplicate_of?: string | null;
  evidence_ids?: string[];
  tags?: string[];
  metadata?: Record<string, string>;
  /** Create from a failed execution: prefills fields from the run/case. */
  run_id?: string;
  case_id?: string;
  /** Note recorded in history with a status change. */
  note?: string;
  expected_version?: number;
}

export interface GitHubLinkRef {
  kind: 'issue' | 'pull_request' | 'branch' | 'commit' | 'workflow_run' | 'check_run';
  label: string;
  url: string;
  state?: string;
  conclusion?: string;
  updated_at?: string;
}

/** Read-only correlation. `possible_retest_ready` is a hint only; it never changes the defect. */
export interface DefectGitHubCorrelation {
  repository_tracked: boolean;
  links: GitHubLinkRef[];
  possible_retest_ready: boolean;
  signals: string[];
  /** Explanations of what could not be determined (e.g. repository not tracked). */
  notes: string[];
}

export interface IssueDraft {
  title: string;
  body: string;
  /** github.com/<repo>/issues/new link with the title prefilled (the body is copied manually). */
  new_issue_url?: string;
}

// ------------------------------------------------------------------ evidence

export type EvidenceKind = 'screenshot' | 'video' | 'log' | 'console' | 'json' | 'artifact' | 'other';

export interface EvidenceAttachment {
  evidence_id: string;
  project_id: string;
  filename: string;
  content_type: string;
  size: number;
  kind: EvidenceKind;
  status: 'pending' | 'available' | 'rejected';
  rejection_reason?: string;
  run_id?: string;
  case_id?: string;
  step_index?: number;
  defect_id?: string;
  description?: string;
  uploaded_by?: string;
  created_at: string;
  expires_at_iso?: string;
}

export interface EvidenceUploadRequest {
  filename: string;
  content_type: string;
  size: number;
  kind?: EvidenceKind;
  run_id?: string;
  case_id?: string;
  step_index?: number;
  defect_id?: string;
  description?: string;
}

export interface EvidenceUpload {
  evidence: EvidenceAttachment;
  /** Pre-signed S3 POST: send multipart/form-data with `fields` followed by `file`. */
  upload: { url: string; fields: Record<string, string>; expires_at: string };
}

// ------------------------------------------------------------------ automated results

export type AutomatedStatus = 'passed' | 'failed' | 'skipped' | 'error';
/** Test outcome of a report (independent of the CI workflow conclusion). */
export type ReportOutcome = 'passed' | 'failed' | 'no_tests';

export interface AutomatedReport {
  report_id: string;
  project_id: string;
  repository?: string;
  branch?: string;
  commit_sha?: string;
  build_id?: string;
  build_url?: string;
  environment?: QaEnvironment;
  framework?: string;
  suite: string;
  source_format: 'json' | 'junit';
  totals: { total: number; passed: number; failed: number; skipped: number; errors: number };
  /** passed / (total - skipped), null when nothing ran. */
  pass_rate: number | null;
  outcome: ReportOutcome;
  /** CI workflow conclusion as reported (e.g. "success"); never used as test results. */
  workflow_conclusion?: string;
  workflow_run_url?: string;
  duration_ms?: number;
  started_at?: string;
  received_at: string;
  artifacts: Array<{ name: string; url: string }>;
  metadata?: Record<string, string>;
  results_truncated: boolean;
  /** Totals given by the client disagreed with the individual results (results win). */
  totals_mismatch: boolean;
}

export interface AutomatedSuite {
  index: number;
  name: string;
  totals: { total: number; passed: number; failed: number; skipped: number; errors: number };
  duration_ms?: number;
}

export interface AutomatedResult {
  index: number;
  suite: string;
  name: string;
  classname?: string;
  file?: string;
  status: AutomatedStatus;
  duration_ms?: number;
  /** Plain text, truncated; always rendered as text. */
  message?: string;
}

export interface AutomatedReportDetail extends AutomatedReport {
  suites: AutomatedSuite[];
}

export interface AutomatedSummaryEntry {
  suite: string;
  branch?: string;
  latest: AutomatedReport;
  /** Up to 20 most recent outcomes, newest first. */
  trend: Array<{
    report_id: string;
    outcome: ReportOutcome;
    pass_rate: number | null;
    received_at: string;
    commit_sha?: string;
  }>;
}

// ------------------------------------------------------------------ regression

export interface RegressionRule {
  rule_id: string;
  project_id: string;
  name: string;
  description?: string;
  /** Glob patterns over changed file paths ("backend/qa/**", "*.tsx"). */
  file_patterns: string[];
  repositories: string[];
  subsystems: string[];
  features: string[];
  tags: string[];
  /** Explicit cases always recommended when the rule matches. */
  case_ids: string[];
  /** Other rules triggered when this one matches (dependencies). */
  depends_on_rule_ids: string[];
  enabled: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export type RegressionRuleInput = Partial<
  Pick<
    RegressionRule,
    | 'name'
    | 'description'
    | 'file_patterns'
    | 'repositories'
    | 'subsystems'
    | 'features'
    | 'tags'
    | 'case_ids'
    | 'depends_on_rule_ids'
    | 'enabled'
  >
> & { expected_version?: number };

export interface RecommendedCase {
  case_id: string;
  title: string;
  test_type: TestType;
  priority: QaPriority;
  /** Human-readable reasons, e.g. 'Rule "QA backend" matched backend/qa/plans.py'. */
  reasons: string[];
}

export interface RegressionRecommendation {
  recommendation_id: string;
  project_id: string;
  repository?: string;
  pull_number?: number;
  commit_sha?: string;
  base_sha?: string;
  changed_files: string[];
  /** Where changed files came from. */
  changed_files_source: 'github_pull_request' | 'github_commit' | 'manual' | 'none';
  /** False when changed-file data was missing/partial: coverage cannot be fully determined. */
  coverage_complete: boolean;
  explanation: string[];
  matched_rule_ids: string[];
  cases: RecommendedCase[];
  status: 'proposed' | 'approved' | 'rejected';
  plan_id?: string;
  decided_by?: string;
  decided_at?: string;
  created_at: string;
  created_by?: string;
}

export interface RegressionRequest {
  repository?: string;
  pull_number?: number;
  commit_sha?: string;
  /** Manual list used when GitHub data is unavailable. */
  changed_files?: string[];
}

// ------------------------------------------------------------------ readiness

export interface QualityGate {
  gate_id: string;
  type: GateType;
  label: string;
  required: boolean;
  /** Type-specific configuration:
   * manual_plans: { plan_ids: string[] }
   * automated_suites: { suites: string[] }  (empty = every suite reported for the commit)
   * github_checks: { check_names?: string[] } (empty = all check runs on the commit)
   * code_review: { min_approvals: number }
   * defect_threshold: { max_critical: number; max_high: number }
   * regression: { recommendation_id?: string }
   * security / performance: { suites?: string[]; plan_ids?: string[] }
   * owner_approval: {}
   */
  config: Record<string, unknown>;
}

export interface ReleaseCommit {
  repository: string;
  commit_sha: string;
  pull_number?: number;
}

export interface ReleaseCandidate {
  rc_id: string;
  project_id: string;
  name: string;
  version_label?: string;
  environment: QaEnvironment;
  commits: ReleaseCommit[];
  gates: QualityGate[];
  status: ReadinessStatus;
  latest_assessment_id?: string;
  notes?: string;
  version: number;
  created_at: string;
  updated_at: string;
  created_by?: string;
}

export interface ReleaseCandidateInput {
  name?: string;
  version_label?: string | null;
  environment?: QaEnvironment;
  commits?: ReleaseCommit[];
  gates?: Array<Omit<QualityGate, 'gate_id'> & { gate_id?: string }>;
  notes?: string | null;
  expected_version?: number;
}

export interface QualityGateResult {
  gate_id: string;
  type: GateType;
  label: string;
  required: boolean;
  result: GateResult;
  /** Short explanation always present; details list what was missing/failed. */
  summary: string;
  details: string[];
  evidence: Array<{ label: string; ref?: string; url?: string }>;
}

export interface ReadinessAssessment {
  assessment_id: string;
  rc_id: string;
  status: ReadinessStatus;
  results: QualityGateResult[];
  assessed_at: string;
  assessed_by?: string;
  /** Commits the assessment was evaluated against (results for other commits are never used). */
  commits: ReleaseCommit[];
}

export interface QaApproval {
  approval_id: string;
  rc_id: string;
  assessment_id: string;
  decision: 'approved' | 'rejected';
  notes?: string;
  actor: string;
  at: string;
}

export interface ReleaseCandidateDetail extends ReleaseCandidate {
  latest_assessment?: ReadinessAssessment;
  approvals: QaApproval[];
}

// ------------------------------------------------------------------ overview / summaries

export interface QaOverview {
  /** Project filter applied, or null for the whole account. */
  project_id: string | null;
  generated_at: string;
  plans: { total: number; by_status: Partial<Record<PlanStatus, number>> };
  cases: { total: number; by_type: Partial<Record<TestType, number>> };
  runs: { active: number; completed_recent: number };
  /** Latest applicable result per case (most recent finalized execution), not all history. */
  latest_results: ResultCounts;
  /** Every finalized execution in the window (historical). */
  historical_results: ResultCounts;
  awaiting_execution: number;
  defects: {
    open: number;
    critical_open: number;
    high_open: number;
    awaiting_retest: number;
    by_severity: Partial<Record<DefectSeverity, number>>;
  };
  automated: {
    reports_recent: number;
    latest_outcomes: Array<{
      project_id: string;
      suite: string;
      branch?: string;
      outcome: ReportOutcome;
      pass_rate: number | null;
      received_at: string;
      report_id: string;
    }>;
    trend: Array<{ date: string; passed: number; failed: number; reports: number }>;
  };
  manual_trend: Array<{ date: string; passed: number; failed: number; blocked: number; executions: number }>;
  regression: { proposed: number; recent: RegressionRecommendation[] };
  readiness: Array<{
    project_id: string;
    rc_id: string;
    name: string;
    status: ReadinessStatus;
    updated_at: string;
  }>;
  /** Projects included (bounded); `partial` true when limits were hit. */
  projects_included: number;
  partial: boolean;
}

export interface ProjectQaSummary {
  project_id: string;
  plans: TestPlan[];
  coverage: {
    cases: number;
    cases_in_plans: number;
    automated_linked: number;
    by_type: Partial<Record<TestType, number>>;
  };
  recent_runs: TestRun[];
  open_defects: Defect[];
  latest_automated: AutomatedReport[];
  readiness: ReleaseCandidate[];
}

export interface AgentQaSummary {
  agent_id: string;
  defects: Defect[];
  plans: TestPlan[];
}
