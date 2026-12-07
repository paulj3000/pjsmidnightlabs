/**
 * AI QA Manager (v0.7, PML04): outputs of the `qa.*` features, the visual QA settings and the AI QA dashboard. Every
 * AI string is untrusted and rendered as plain text. AI output is advisory: it never records a test as passed and
 * only proposes changes through the Recommendation Center. See docs/ai/qa-manager.md.
 */

export const QA_FEATURES = {
  manager: 'qa.manager_report',
  plan: 'qa.test_plan',
  cases: 'qa.test_cases',
  manual: 'qa.manual_assistant',
  visual: 'qa.visual_review',
  regression: 'qa.regression',
  coverage: 'qa.coverage',
  defect: 'qa.defect_analysis',
  failure: 'qa.failure_analysis',
} as const;

export type QaPriority = 'critical' | 'high' | 'medium' | 'low';

export interface CaseRef {
  case_ref: string;
  reason: string;
  evidence_refs: string[];
}

export interface ProposedTask {
  title: string;
  description: string;
  priority: QaPriority;
  evidence_refs: string[];
}

export interface AiTestCase {
  key: string;
  title: string;
  description: string;
  test_type: string;
  priority: QaPriority;
  preconditions: string;
  steps: { instruction: string; expected_result: string }[];
  expected_result: string;
  requirement_refs: string[];
  duplicate_of: string | null;
  evidence_refs: string[];
}

export interface TitledFinding {
  title: string;
  detail: string;
  evidence_refs: string[];
}

export interface ManagerReportOutput {
  summary: string;
  quality_assessment: 'insufficient_evidence' | 'concerns' | 'no_blocking_concerns_found';
  assessment_reasoning: string;
  coverage_gaps: TitledFinding[];
  recommended_tests: TitledFinding[];
  retest_priorities: { target_ref: string; priority: QaPriority; reason: string; evidence_refs: string[] }[];
  release_risks: TitledFinding[];
  missing_information: string[];
}

export interface TestPlanOutput {
  summary: string;
  plan: {
    name: string;
    objectives: string[];
    scope: string;
    out_of_scope: string[];
    preconditions: string[];
    environments: string[];
    test_data: string[];
    expected_outcomes: string[];
    acceptance_criteria: string[];
    priority: QaPriority;
  };
  test_cases: AiTestCase[];
  automated_test_recommendations: { title: string; level: string; reason: string }[];
  regression_cases: CaseRef[];
  missing_information: string[];
  limitations: string | null;
}

export interface TestCasesOutput {
  summary: string;
  test_cases: AiTestCase[];
  missing_information: string[];
  limitations: string | null;
}

export interface ManualAssistantOutput {
  summary: string;
  prerequisites: string[];
  steps: { instruction: string; expected_behavior: string }[];
  clarifications: string[];
  additional_observations: string[];
  error_interpretation: string | null;
  suggested_screenshots: string[];
  related_cases: CaseRef[];
  related_refs: string[];
  defect_report: {
    title: string;
    description: string;
    severity: string;
    severity_reasoning: string;
    reproduction_steps: string[];
    expected_behavior: string;
    actual_behavior: string;
    environment: string;
    evidence_refs: string[];
  }[];
  recommended_agent: { agent_ref: string | null; reason: string }[];
  corrective_prompt: string | null;
  regression_suggestions: CaseRef[];
  retest_instructions: string[];
  missing_information: string[];
}

export interface VisualReviewOutput {
  summary: string;
  observations: {
    kind: 'observation' | 'inferred_cause';
    category: string;
    title: string;
    detail: string;
    evidence_refs: string[];
  }[];
  comparisons: { expected_ref: string; actual_ref: string; differences: string[] }[];
  requires_interactive_verification: string[];
  limitations: string[];
}

export interface RegressionOutput {
  summary: string;
  affected_areas: { name: string; impact: string; reason: string; evidence_refs: string[] }[];
  recommended_cases: (CaseRef & { impact: string })[];
  new_tests: AiTestCase[];
  information_limitations: string[];
  coverage_statement: string;
}

export interface CoverageOutput {
  summary: string;
  measured_coverage_note: string;
  gaps: {
    category: string;
    basis: 'measured' | 'inferred';
    title: string;
    detail: string;
    evidence_refs: string[];
  }[];
  proposed_tasks: ProposedTask[];
  missing_information: string[];
}

export interface DefectAnalysisOutput {
  summary: string;
  suspected_components: { name: string; evidence_refs: string[] }[];
  hypotheses: {
    cause: string;
    status: 'hypothesis';
    confidence: 'low' | 'medium' | 'high';
    supporting_evidence_refs: string[];
    how_to_verify: string;
  }[];
  alternative_explanations: string[];
  diagnostic_steps: string[];
  corrective_tasks: ProposedTask[];
  recommended_agent: { agent_ref: string | null; reason: string }[];
  regression_tests: CaseRef[];
  retest_procedure: string[];
  similar_defect_refs: string[];
  missing_information: string[];
}

export interface FailureAnalysisOutput {
  summary: string;
  failures: {
    test_name: string;
    category: string;
    confidence: 'low' | 'medium' | 'high';
    reasoning: string;
    related_changes: string[];
    historical_note: string;
    evidence_refs: string[];
  }[];
  investigation_steps: string[];
  proposed_tasks: ProposedTask[];
  proposed_defects: { title: string; description: string; severity: string; evidence_refs: string[] }[];
  missing_information: string[];
}

export interface AiQaSettings {
  visual_qa_enabled: boolean;
  visual_qa_project_ids: string[];
  visual_qa_allow_external_providers: boolean;
  visual_qa_include_notes: boolean;
  visual_qa_max_evidence: number;
  visual_qa_max_bytes: number;
  version: number;
  updated_at?: string | null;
  updated_by?: string | null;
  note?: string;
}

export type AiQaSettingsUpdate = Partial<Omit<AiQaSettings, 'note' | 'updated_at' | 'updated_by'>>;

export interface DefectBrief {
  defect_id: string;
  key?: string | null;
  severity?: string | null;
  status?: string | null;
  title?: string | null;
}

export interface QaRecommendationView {
  recommendation_id: string;
  kind: string;
  title: string;
  status: string;
  feature: string | null;
  impact: string | null;
  simulated: boolean | null;
  created_at: string | null;
  action_type: string | null;
  label: string | null;
}

export interface QaRunBrief {
  run_id: string;
  feature: string;
  status: string;
  simulated?: boolean;
  label?: string | null;
  created_at: string;
  finished_at?: string | null;
}

export interface AiQaDashboard {
  project_id: string;
  measured: {
    label: string;
    facts: {
      definition?: string;
      active_cases?: number;
      cases_by_latest_result?: Record<string, number>;
      cases_never_executed?: number;
      requirements_considered?: number;
      requirements_without_linked_cases?: number;
      [key: string]: unknown;
    };
    untested_requirements: { requirement_id: string; key?: string | null; title?: string | null }[];
    failed_automated_tests: {
      report_id: string;
      suite?: string | null;
      framework?: string | null;
      outcome?: string | null;
      branch?: string | null;
      commit_sha?: string | null;
      received_at?: string | null;
      failed_tests: { index: number; name: string; status?: string | null }[];
    }[];
    defects_requiring_analysis: DefectBrief[];
    defects_awaiting_retest: DefectBrief[];
  };
  ai: {
    label: string;
    recommended_tests: QaRecommendationView[];
    qa_plans: QaRecommendationView[];
    regression_tests: QaRecommendationView[];
    proposed_defects: QaRecommendationView[];
    proposed_tasks: QaRecommendationView[];
    recent_analyses: QaRunBrief[];
  };
  visual_qa: { enabled: boolean; external_providers_allowed: boolean };
  related: { code_review: string; release_readiness: string };
}
