/**
 * AI Code Review Manager types (v0.7, PML05). See docs/ai/code-review.md and docs/api/openapi.yaml (tag AI).
 * Every string from a review (titles, explanations, code evidence) is untrusted data and is rendered as plain text.
 */
import type { AiRun } from './aiPm';

export type ReviewKind = 'code' | 'security' | 'architecture';
export type ReviewTarget = 'pull_request' | 'commit' | 'compare' | 'files';
export type ReviewStatus = 'queued' | 'analyzing' | 'completed' | 'failed';
export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'informational';
export type FindingStatus =
  | 'open'
  | 'acknowledged'
  | 'assigned'
  | 'addressed'
  | 'awaiting_verification'
  | 'verified'
  | 'dismissed'
  | 'accepted_risk'
  | 'superseded';
export type ReferenceStatus =
  'verified' | 'verified_file' | 'invalid_lines' | 'unknown_file' | 'not_applicable';

export const FINDING_STATUSES: FindingStatus[] = [
  'open',
  'acknowledged',
  'assigned',
  'addressed',
  'awaiting_verification',
  'verified',
  'dismissed',
  'accepted_risk',
  'superseded',
];
export const REASON_REQUIRED: FindingStatus[] = ['dismissed', 'accepted_risk', 'verified', 'superseded'];

export interface ReviewSource {
  type: 'github' | 'supplied';
  verified_against_github: boolean;
  sha_known_to_github_manager?: boolean;
  complete?: boolean;
  notes?: string[];
}

export interface Staleness {
  stale: boolean;
  reason: string | null;
  superseded_by_review_id?: string;
  current_head_sha?: string;
}

export interface Review {
  review_id: string;
  thread_id: string | null;
  base_review_id: string | null;
  project_id: string;
  kind: ReviewKind;
  target: ReviewTarget;
  focus: string | null;
  repository: string;
  pull_number: number | null;
  head_sha: string;
  base_sha: string | null;
  incremental: boolean;
  source: ReviewSource;
  file_count: number | null;
  status: ReviewStatus;
  run_id: string | null;
  error: { code: string; message: string } | null;
  summary: string | null;
  reevaluation_areas: string[] | null;
  missing_information: string[] | null;
  limitations: string | null;
  counts: Record<string, number> | null;
  references: Partial<Record<ReferenceStatus, number>> | null;
  context_truncated: boolean | null;
  created_at: string;
  completed_at: string | null;
  tool_findings_count: number;
  simulated: boolean;
  label: string | null;
  advisory: true;
  advisory_label?: string;
  notice: string;
  github_posting: 'disabled';
  staleness: Staleness;
}

export interface CodeLine {
  line: number;
  text: string;
  changed: boolean;
}

export interface FindingHistory {
  at: string;
  actor: string;
  status: FindingStatus;
  reason?: string | null;
  evidence?: string | null;
  note?: string | null;
}

export interface ReviewFinding {
  finding_id: string;
  review_id: string;
  review_kind: ReviewKind;
  repository: string;
  reviewed_sha: string;
  file_path: string | null;
  line_start: number | null;
  line_end: number | null;
  reference: {
    status: ReferenceStatus;
    file_ref: string | null;
    line_start: number | null;
    line_end: number | null;
    reason?: string;
  } | null;
  code_evidence: CodeLine[];
  category: string;
  severity: Severity;
  title: string;
  explanation: string;
  impact: string;
  recommended_correction: string;
  recommended_tests: string[];
  limitations: string | null;
  standard: string;
  status: FindingStatus;
  confirmation: 'suspected' | 'confirmed' | null;
  reevaluation: string | null;
  dismissal: { reason: string; evidence: string | null } | null;
  task_id: string | null;
  recommendation_ids: string[];
  history: FindingHistory[];
  version: number | null;
  simulated: boolean;
  label: string | null;
  evidence_type: 'ai_recommendation';
  location_verified: boolean;
  in_this_review?: boolean;
  copy: { github_comment: string; corrective_prompt: string };
}

export interface SnapshotFile {
  file_ref: string;
  path: string;
  status: string | null;
  previous_path: string | null;
  hunks: [number, number][];
  truncated: boolean;
  binary: boolean;
  has_content: boolean;
}

export interface ReviewDetail extends Review {
  findings: ReviewFinding[];
  snapshot: SnapshotFile[];
}

export interface ReviewRequest {
  project_id: string;
  kind: ReviewKind;
  repository: string;
  target: ReviewTarget;
  pull_number?: number;
  head_sha?: string;
  base_sha?: string;
  base_review_id?: string;
  focus?: string;
  source: { type: 'github' | 'supplied'; diff?: string };
}

export interface FindingStatusUpdate {
  status?: FindingStatus;
  reason?: string;
  evidence?: string;
  task_id?: string;
  confirmation?: 'suspected' | 'confirmed';
  expected_version?: number;
}

export type ProposalAction = 'corrective_task' | 'qa_plan' | 'defect';

export interface Proposal {
  recommendation_id: string;
  kind: string;
  status: string;
  finding_id: string;
}

export interface SourceContext {
  available: boolean;
  reason?: string;
  file_path?: string;
  sha?: string;
  lines?: CodeLine[];
}

export interface BriefFinding {
  finding_id: string;
  review_id: string;
  title: string;
  severity: Severity;
  status: FindingStatus;
  category: string;
  file_path: string | null;
  line_start: number | null;
  repository: string | null;
  reviewed_sha: string;
}

export interface ReviewDashboard {
  reviews: {
    awaiting_analysis: number;
    in_progress: number;
    completed: number;
    failed: number;
    invalidated_by_newer_commits: number;
    total: number;
  };
  findings: {
    critical: number;
    high: number;
    unresolved: number;
    awaiting_verification: number;
    dismissed: number;
    invalid_references: number;
  };
  critical_and_high: BriefFinding[];
  awaiting_verification: BriefFinding[];
  corrective_work: { finding_id: string; task_id: string | null; recommendation_ids: string[] }[];
  history: Review[];
  settings: { automatic_reviews: 'off'; automatic_reviews_note: string; github_posting: 'disabled' };
}

export interface VerificationStep {
  step: string;
  label: string;
  evidence_type: string;
  satisfied: boolean;
  advisory: boolean;
}

export interface VerificationLedger {
  review_id: string;
  repository: string;
  head_sha: string;
  policy: string;
  policy_customizable: boolean;
  steps: VerificationStep[];
  evidence: Record<string, { present: boolean; note?: string; [key: string]: unknown }>;
  independently_verified: boolean;
  note: string;
}

export interface ReviewReportMarkdown {
  format: 'markdown';
  content: string;
  simulated: boolean;
}

export interface TemplateStep {
  step: string;
  kind: string;
  component: string;
  advisory: boolean;
}

export interface WorkflowTemplate {
  template_id: string;
  name: string;
  purpose: string;
  steps: TemplateStep[];
  valid: boolean;
}

export interface WorkflowCatalog {
  templates: WorkflowTemplate[];
  lifecycle: (TemplateStep & { position: number; stage: string; control: string })[];
  limits: Record<string, string | number>;
  customization: 'not_available';
}

export type ReadinessDecision =
  | 'do_not_release'
  | 'insufficient_information'
  | 'release_after_blockers_resolved'
  | 'ready_for_owner_decision';

export interface ReadinessItem {
  title: string;
  detail: string;
  severity: string;
  evidence_refs: string[];
}

export interface ReadinessOutput {
  summary: string;
  critical_blockers: ReadinessItem[];
  outstanding_verification: ReadinessItem[];
  known_risks: ReadinessItem[];
  recommended_mitigation: string[];
  suggested_qa_actions: string[];
  recommended_decision: ReadinessDecision;
  decision_rationale: string;
  missing_information: string[];
  limitations: string | null;
}

export interface ReadinessView {
  project_id: string;
  rc_id: string;
  release: { name: string; environment: string; status: string };
  authoritative: {
    source: 'deterministic_quality_gates';
    status: string;
    assessment_id: string | null;
    assessed_at: string | null;
    gates: {
      gate_id: string;
      type: string;
      label: string;
      required: boolean;
      result: string;
      summary: string;
    }[];
    owner_decision: { decision: string; actor?: string; decided_at?: string } | null;
  };
  ai_advisory: {
    run: AiRun<ReadinessOutput>;
    label: string;
    simulated: boolean;
    recommended_decision: ReadinessDecision | null;
    effective_ai_recommendation: ReadinessDecision;
    conflicts_with_gates: boolean;
    note: string;
  } | null;
  history: { run_id: string; status: string; simulated: boolean; created_at: string }[];
  decision_authority: string;
  formal_approval: false;
}
