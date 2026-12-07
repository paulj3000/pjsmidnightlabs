/**
 * Human-readable labels and badge tones for every QA Manager enum. Kept separate from the badge
 * components so non-component modules can import them.
 */
import type {
  AutomatedStatus,
  DefectSeverity,
  DefectStatus,
  EvidenceKind,
  GateResult,
  GateType,
  PlanStatus,
  QaEnvironment,
  QaPriority,
  ReadinessStatus,
  ReportOutcome,
  ResultCounts,
  RunStatus,
  TestResult,
  TestType,
} from '../types/qa';

export type QaTone = 'good' | 'info' | 'warn' | 'bad' | 'neutral';

export const PRIORITY_LABELS: Record<QaPriority, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
};
export const PRIORITIES = Object.keys(PRIORITY_LABELS) as QaPriority[];

export const PLAN_STATUS_LABELS: Record<PlanStatus, string> = {
  draft: 'Draft',
  ready: 'Ready',
  in_progress: 'In progress',
  blocked: 'Blocked',
  completed: 'Completed',
  archived: 'Archived',
};
export const PLAN_STATUSES = Object.keys(PLAN_STATUS_LABELS) as PlanStatus[];

export const TEST_TYPE_LABELS: Record<TestType, string> = {
  manual: 'Manual',
  unit: 'Unit',
  integration: 'Integration',
  end_to_end: 'End-to-end',
  functional: 'Functional',
  regression: 'Regression',
  performance: 'Performance',
  security: 'Security',
  accessibility: 'Accessibility',
  compatibility: 'Compatibility',
  smoke: 'Smoke',
  user_acceptance: 'User acceptance',
};
export const TEST_TYPES = Object.keys(TEST_TYPE_LABELS) as TestType[];

export const RESULT_LABELS: Record<TestResult, string> = {
  not_run: 'Not run',
  passed: 'Passed',
  failed: 'Failed',
  blocked: 'Blocked',
  skipped: 'Skipped',
  not_applicable: 'N/A',
};
export const TEST_RESULTS = Object.keys(RESULT_LABELS) as TestResult[];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  in_progress: 'In progress',
  completed: 'Completed',
  aborted: 'Aborted',
};
export const RUN_STATUSES = Object.keys(RUN_STATUS_LABELS) as RunStatus[];

export const ENVIRONMENT_LABELS: Record<QaEnvironment, string> = {
  dev: 'Development',
  staging: 'Staging',
  prod: 'Production',
};
export const ENVIRONMENTS = Object.keys(ENVIRONMENT_LABELS) as QaEnvironment[];

export const SEVERITY_LABELS: Record<DefectSeverity, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  informational: 'Informational',
};
export const SEVERITIES = Object.keys(SEVERITY_LABELS) as DefectSeverity[];

export const DEFECT_STATUS_LABELS: Record<DefectStatus, string> = {
  open: 'Open',
  triaged: 'Triaged',
  assigned: 'Assigned',
  in_development: 'In development',
  ready_for_retest: 'Ready for retest',
  retesting: 'Retesting',
  verified: 'Verified',
  closed: 'Closed',
  reopened: 'Reopened',
  deferred: 'Deferred',
  duplicate: 'Duplicate',
};
export const DEFECT_STATUSES = Object.keys(DEFECT_STATUS_LABELS) as DefectStatus[];

export const READINESS_LABELS: Record<ReadinessStatus, string> = {
  not_assessed: 'Not assessed',
  in_progress: 'In progress',
  blocked: 'Blocked',
  ready_for_approval: 'Ready for approval',
  approved: 'Approved',
  rejected: 'Rejected',
};
export const READINESS_STATUSES = Object.keys(READINESS_LABELS) as ReadinessStatus[];

export const GATE_TYPE_LABELS: Record<GateType, string> = {
  manual_plans: 'Manual test plans',
  automated_suites: 'Automated suites',
  github_checks: 'GitHub checks',
  code_review: 'Code review',
  defect_threshold: 'Defect threshold',
  regression: 'Regression',
  security: 'Security',
  performance: 'Performance',
  owner_approval: 'Owner approval',
};
export const GATE_TYPES = Object.keys(GATE_TYPE_LABELS) as GateType[];

export const GATE_RESULT_LABELS: Record<GateResult, string> = {
  passed: 'Passed',
  failed: 'Failed',
  incomplete: 'Incomplete',
  unknown: 'Unknown',
  not_applicable: 'Not applicable',
};

export const OUTCOME_LABELS: Record<ReportOutcome, string> = {
  passed: 'Passed',
  failed: 'Failed',
  no_tests: 'No tests',
};

export const AUTOMATED_STATUS_LABELS: Record<AutomatedStatus, string> = {
  passed: 'Passed',
  failed: 'Failed',
  skipped: 'Skipped',
  error: 'Error',
};

export const EVIDENCE_KIND_LABELS: Record<EvidenceKind, string> = {
  screenshot: 'Screenshot',
  video: 'Video',
  log: 'Log',
  console: 'Console output',
  json: 'JSON',
  artifact: 'Artifact',
  other: 'Other',
};

export const CASE_STATUS_LABELS: Record<'active' | 'archived', string> = {
  active: 'Active',
  archived: 'Archived',
};

// ------------------------------------------------------------------ tones

export const PRIORITY_TONES: Record<QaPriority, QaTone> = {
  critical: 'bad',
  high: 'warn',
  medium: 'info',
  low: 'neutral',
};

export const PLAN_STATUS_TONES: Record<PlanStatus, QaTone> = {
  draft: 'neutral',
  ready: 'info',
  in_progress: 'info',
  blocked: 'warn',
  completed: 'good',
  archived: 'neutral',
};

export const RESULT_TONES: Record<TestResult, QaTone> = {
  not_run: 'neutral',
  passed: 'good',
  failed: 'bad',
  blocked: 'warn',
  skipped: 'neutral',
  not_applicable: 'neutral',
};

export const RUN_STATUS_TONES: Record<RunStatus, QaTone> = {
  in_progress: 'info',
  completed: 'good',
  aborted: 'neutral',
};

export const SEVERITY_TONES: Record<DefectSeverity, QaTone> = {
  critical: 'bad',
  high: 'bad',
  medium: 'warn',
  low: 'info',
  informational: 'neutral',
};

export const DEFECT_STATUS_TONES: Record<DefectStatus, QaTone> = {
  open: 'bad',
  triaged: 'warn',
  assigned: 'info',
  in_development: 'info',
  ready_for_retest: 'warn',
  retesting: 'info',
  verified: 'good',
  closed: 'good',
  reopened: 'bad',
  deferred: 'neutral',
  duplicate: 'neutral',
};

export const READINESS_TONES: Record<ReadinessStatus, QaTone> = {
  not_assessed: 'neutral',
  in_progress: 'info',
  blocked: 'bad',
  ready_for_approval: 'warn',
  approved: 'good',
  rejected: 'bad',
};

export const GATE_RESULT_TONES: Record<GateResult, QaTone> = {
  passed: 'good',
  failed: 'bad',
  incomplete: 'warn',
  unknown: 'neutral',
  not_applicable: 'neutral',
};

export const OUTCOME_TONES: Record<ReportOutcome, QaTone> = {
  passed: 'good',
  failed: 'bad',
  no_tests: 'neutral',
};

export const AUTOMATED_STATUS_TONES: Record<AutomatedStatus, QaTone> = {
  passed: 'good',
  failed: 'bad',
  skipped: 'neutral',
  error: 'bad',
};

// ------------------------------------------------------------------ helpers

/** "73.5%" or "—" when nothing has been executed (never a misleading 0%). */
export function formatPassRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || Number.isNaN(rate)) return '—';
  const rounded = Math.round(rate * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)}%`;
}

/** Number of executions that count towards the pass rate. */
export function executedCount(counts: ResultCounts): number {
  return counts.passed + counts.failed + counts.blocked + counts.skipped;
}

/** Splits "a, b\nc" into trimmed non-empty entries. */
export function splitList(value: string): string[] {
  return value
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** Error message of an API error, with a friendlier text for optimistic-concurrency conflicts. */
export function qaErrorMessage(err: unknown, fallback = 'The request failed.'): string {
  const details = (err as { details?: Array<{ field: string; issue: string }> } | null)?.details;
  if (isConflict(err)) {
    return 'This item was changed by someone else since you loaded it. Reload to see the latest version, then apply your changes again.';
  }
  if (err instanceof Error && err.message) {
    if (details?.length) return `${err.message} ${details.map((d) => `${d.field}: ${d.issue}`).join('; ')}`;
    return err.message;
  }
  return fallback;
}

export function isConflict(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const e = err as { status?: number; code?: string };
  return e.code === 'version_conflict' || (e.status === 409 && !e.code);
}
