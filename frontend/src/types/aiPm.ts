/**
 * AI Project Manager (v0.6, PML02): AI runs of the `pm.*` features and the report schedule. Every AI string is
 * plain text (render with text nodes only, never as HTML or Markdown). Simulated runs carry `label: "Simulated"`;
 * costs are estimates.
 */

export type AiRunStatus = 'queued' | 'running' | 'succeeded' | 'failed';

export interface AiRunCost {
  amount_usd: number;
  kind: 'calculated' | 'estimated' | 'unknown' | 'simulated' | 'none' | string;
  label: string | null;
}

export interface AiProvenance {
  ref: string;
  kind: string;
  source: string;
  project_id?: string | null;
  retrieved_at?: string;
  data_as_of?: string | null;
  truncated?: boolean;
}

export interface AiRun<O = unknown> {
  run_id: string;
  feature: string;
  project_id?: string | null;
  status: AiRunStatus;
  trigger?: 'user' | 'scheduled' | 'evaluation' | 'system';
  simulated: boolean;
  label: string | null;
  provider?: string | null;
  model?: string | null;
  prompt?: { template_id: string; version: string };
  output?: O | null;
  cost?: AiRunCost;
  provenance?: AiProvenance[];
  links?: Record<string, unknown> | null;
  error?: { code: string; message: string } | null;
  input?: Record<string, unknown>;
  created_at: string;
  finished_at?: string | null;
  idempotent_replay?: boolean;
}

export const PM_FEATURES = {
  status: 'pm.project_status',
  portfolio: 'pm.portfolio',
  prioritization: 'pm.prioritization',
  requirements: 'pm.requirements',
  plan: 'pm.development_plan',
  risks: 'pm.risks',
  report: 'pm.report',
} as const;

export type PmFeature = (typeof PM_FEATURES)[keyof typeof PM_FEATURES];

export type Severity = 'info' | 'low' | 'medium' | 'high' | 'critical';

export interface Finding {
  title: string;
  detail: string;
  severity: Severity;
  evidence_refs: string[];
}

export interface StatusOutput {
  executive_summary: string;
  health: 'on_track' | 'at_risk' | 'off_track' | 'unknown';
  current_status: string;
  development_progress: string;
  qa_progress: string;
  accomplishments: Finding[];
  outstanding_work: Finding[];
  critical_blockers: Finding[];
  integration_risks: Finding[];
  security_concerns: Finding[];
  agent_utilization: string;
  recommended_next_actions: {
    action: string;
    rationale: string;
    priority: string;
    evidence_refs: string[];
  }[];
  missing_evidence: string[];
  release_readiness: { verdict: string; rationale: string; evidence_refs: string[] };
  limitations?: string | null;
}

export interface PortfolioOutput {
  summary: string;
  projects: { headline: string; attention: string; suggested_focus: string; evidence_refs: string[] }[];
  recommendations: {
    kind: string;
    title: string;
    detail: string;
    respects_owner_priorities: boolean;
    evidence_refs: string[];
  }[];
  conflicts: Finding[];
  capacity: string;
  missing_information: string[];
  limitations?: string | null;
}

export interface PrioritizationOutput {
  summary: string;
  ranked: {
    rank: number;
    task_id: string;
    classification: string;
    recommended_priority: string;
    reasoning: string;
    factors: string[];
    evidence_refs: string[];
  }[];
  owner_decisions: string[];
  missing_information: string[];
  limitations?: string | null;
}

export interface RequirementsOutput {
  summary: string;
  requirements: {
    key: string;
    type: string;
    title: string;
    description: string;
    priority: string;
    acceptance_criteria: string[];
    rationale: string;
    evidence_refs: string[];
  }[];
  dependencies: string[];
  risks: string[];
  assumptions: string[];
  open_questions: string[];
  limitations?: string | null;
}

export interface PlanOutput {
  summary: string;
  objectives: string[];
  scope: string;
  exclusions: string[];
  architecture_considerations: string[];
  workstreams: { name: string; description: string; suggested_agent?: string | null }[];
  tasks: {
    key: string;
    title: string;
    description: string;
    type: string;
    priority: string;
    workstream: string;
    milestone?: string | null;
    depends_on: string[];
    suggested_agent?: string | null;
    estimate_hours: { low: number; high: number };
    acceptance_criteria: string[];
    evidence_refs: string[];
  }[];
  milestones: { name: string; description: string; task_keys: string[] }[];
  integration_strategy: string;
  test_strategy: string;
  qa_requirements: string[];
  security_considerations: string[];
  risks: string[];
  owner_decisions: string[];
  confirmed_requirements: { evidence_refs: string[] };
  assumptions: string[];
  limitations?: string | null;
}

export interface RisksOutput {
  summary: string;
  risks: {
    title: string;
    description: string;
    category: string;
    severity: 'low' | 'medium' | 'high' | 'critical';
    affected_task_ids: string[];
    mitigation: string;
    owner_decision?: string | null;
    evidence_refs: string[];
  }[];
  critical_path: { summary: string; evidence_refs: string[] };
  missing_information: string[];
  limitations?: string | null;
}

export interface Statement {
  statement: string;
  evidence_refs: string[];
}

export interface ReportOutput {
  title: string;
  summary: string;
  facts: Statement[];
  history: Statement[];
  recommendations: Statement[];
  metrics: { label: string; value: string; evidence_refs: string[] }[];
  missing_information: string[];
  limitations?: string | null;
}

export type ReportType =
  | 'daily_summary'
  | 'morning_plan'
  | 'end_of_day'
  | 'weekly_project'
  | 'weekly_quality'
  | 'weekly_qa'
  | 'agent_productivity'
  | 'release_readiness'
  | 'cross_project_executive';

export interface ReportScheduleEntry {
  report_type: ReportType;
  project_id: string | null;
  cadence: 'daily' | 'weekly';
}

export interface ReportSchedule {
  enabled: boolean;
  timezone: string;
  hour: number;
  weekday: number;
  notify: boolean;
  entries: ReportScheduleEntry[];
  version: number;
  updated_at?: string;
  platform_enabled: boolean;
  scheduled_ai_enabled: boolean;
  ai_enabled: boolean;
  report_types: { report_type: ReportType; label: string; scope: 'project' | 'account' }[];
  history: {
    period: string;
    report_type: ReportType;
    project_id: string | null;
    status: 'claimed' | 'enqueued' | 'skipped' | 'failed';
    reason: string | null;
    run_id: string | null;
    at: string;
    /** Set when the schedule's time zone could not be resolved and the period was computed in UTC. */
    timezone_fallback?: { configured: string; used: string } | null;
  }[];
  notes: string[];
}

export type ReportScheduleUpdate = Partial<
  Pick<ReportSchedule, 'enabled' | 'timezone' | 'hour' | 'weekday' | 'notify' | 'entries' | 'version'>
>;
