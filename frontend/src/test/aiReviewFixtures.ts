import { vi } from 'vitest';
import type { AiApi } from '../services/aiApi';
import type { AiReviewApi } from '../services/aiReviewApi';
import type {
  ReadinessView,
  ReviewDashboard,
  ReviewDetail,
  ReviewFinding,
  VerificationLedger,
  WorkflowCatalog,
} from '../types/aiReview';
import { fakeAiApi as fakeCenterApi } from './aiFixtures';
import { PROJECT_ID } from './platformFixtures';

export const REVIEW_ID = 'airev_01m99574qvq0j0y46r547b6312';
export const FINDING_ID = 'aifnd_01m99574qvq0j0y46r547b6312';
export const HEAD = 'b'.repeat(40);
export const INJECTED = '[click](https://evil.example) <img src=x onerror=alert(1)>';

export const sampleFinding = (overrides: Partial<ReviewFinding> = {}): ReviewFinding => ({
  finding_id: FINDING_ID,
  review_id: REVIEW_ID,
  review_kind: 'code',
  repository: 'acme/web',
  reviewed_sha: HEAD,
  file_path: 'app/auth.py',
  line_start: 12,
  line_end: 13,
  reference: { status: 'verified', file_ref: 'file:f000', line_start: 12, line_end: 13 },
  code_evidence: [
    { line: 12, text: '    if account is None:', changed: true },
    { line: 13, text: '        return None', changed: true },
  ],
  category: 'error_handling',
  severity: 'high',
  title: 'Missing account is not logged',
  explanation: 'The failure path returns silently.',
  impact: 'Failed logins cannot be traced.',
  recommended_correction: 'Log the missing account.',
  recommended_tests: ['test missing account is logged'],
  limitations: null,
  standard: 'general_recommendation',
  status: 'open',
  confirmation: null,
  reevaluation: null,
  dismissal: null,
  task_id: null,
  recommendation_ids: [],
  history: [
    { at: '2026-12-07T10:00:00.000Z', actor: 'ai', status: 'open', note: 'Reported by the AI review.' },
  ],
  version: 1,
  simulated: true,
  label: 'Simulated',
  evidence_type: 'ai_recommendation',
  location_verified: true,
  in_this_review: true,
  copy: { github_comment: 'comment text', corrective_prompt: 'prompt text' },
  ...overrides,
});

export const sampleReview = (overrides: Partial<ReviewDetail> = {}): ReviewDetail => ({
  review_id: REVIEW_ID,
  thread_id: REVIEW_ID,
  base_review_id: null,
  project_id: PROJECT_ID,
  kind: 'code',
  target: 'pull_request',
  focus: null,
  repository: 'acme/web',
  pull_number: 1,
  head_sha: HEAD,
  base_sha: 'a'.repeat(40),
  incremental: false,
  source: {
    type: 'supplied',
    verified_against_github: false,
    sha_known_to_github_manager: true,
    complete: true,
  },
  file_count: 2,
  status: 'completed',
  run_id: 'airun_01m99574f2g2xraz9mg1zd1xy2',
  error: null,
  summary: 'Simulated review summary.',
  reevaluation_areas: [],
  missing_information: [],
  limitations: null,
  counts: { new: 1 },
  references: { verified: 1, invalid_lines: 0, unknown_file: 0 },
  context_truncated: false,
  created_at: '2026-12-07T10:00:00.000Z',
  completed_at: '2026-12-07T10:00:01.000Z',
  tool_findings_count: 0,
  simulated: true,
  label: 'Simulated',
  advisory: true,
  notice:
    'AI review findings are recommendations, not verification of software behaviour and not an approval.',
  github_posting: 'disabled',
  staleness: { stale: false, reason: null },
  findings: [sampleFinding()],
  snapshot: [
    {
      file_ref: 'file:f000',
      path: 'app/auth.py',
      status: 'modified',
      previous_path: null,
      hunks: [[10, 6]],
      truncated: false,
      binary: false,
      has_content: false,
    },
  ],
  ...overrides,
});

export const sampleDashboard = (overrides: Partial<ReviewDashboard> = {}): ReviewDashboard => ({
  reviews: {
    awaiting_analysis: 0,
    in_progress: 1,
    completed: 3,
    failed: 0,
    invalidated_by_newer_commits: 1,
    total: 4,
  },
  findings: {
    critical: 1,
    high: 2,
    unresolved: 5,
    awaiting_verification: 1,
    dismissed: 0,
    invalid_references: 1,
  },
  critical_and_high: [
    {
      finding_id: FINDING_ID,
      review_id: REVIEW_ID,
      title: INJECTED,
      severity: 'critical',
      status: 'open',
      category: 'security',
      file_path: 'app/auth.py',
      line_start: 12,
      repository: 'acme/web',
      reviewed_sha: HEAD,
    },
  ],
  awaiting_verification: [],
  corrective_work: [],
  history: [sampleReview()],
  settings: {
    automatic_reviews: 'off',
    automatic_reviews_note: 'Reviews start only when a person requests one.',
    github_posting: 'disabled',
  },
  ...overrides,
});

export const sampleLedger = (): VerificationLedger => ({
  review_id: REVIEW_ID,
  repository: 'acme/web',
  head_sha: HEAD,
  policy: 'default',
  policy_customizable: false,
  steps: [
    {
      step: 'ai_code_review',
      label: 'AI code review',
      evidence_type: 'ai_recommendation',
      satisfied: true,
      advisory: true,
    },
    {
      step: 'manual_qa',
      label: 'Manual QA',
      evidence_type: 'human_qa_evidence',
      satisfied: false,
      advisory: false,
    },
  ],
  evidence: { ai_recommendation: { present: true } },
  independently_verified: false,
  note: 'AI reviews never count as independent verification.',
});

export const sampleCatalog = (): WorkflowCatalog => ({
  templates: [
    {
      template_id: 'standard_feature',
      name: 'Standard feature',
      purpose: 'Feature work with review and QA.',
      steps: [
        { step: 'ai_code_review', kind: 'ai_assisted', component: 'review', advisory: true },
        { step: 'owner_approval', kind: 'human', component: 'qa', advisory: false },
      ],
      valid: true,
    },
  ],
  lifecycle: [
    {
      position: 1,
      stage: 'Owner defines the project',
      step: 'define_project',
      kind: 'human',
      component: 'projects',
      advisory: false,
      control: 'Owner only.',
    },
  ],
  limits: { max_steps: 12 },
  customization: 'not_available',
});

export const sampleReadiness = (overrides: Partial<ReadinessView> = {}): ReadinessView => ({
  project_id: PROJECT_ID,
  rc_id: 'rc_01',
  release: { name: 'v1.0', environment: 'staging', status: 'blocked' },
  authoritative: {
    source: 'deterministic_quality_gates',
    status: 'blocked',
    assessment_id: 'asm_1',
    assessed_at: '2026-12-07T10:00:00.000Z',
    gates: [
      {
        gate_id: 'g1',
        type: 'defect_threshold',
        label: 'Defects',
        required: true,
        result: 'failed',
        summary: '1 critical',
      },
    ],
    owner_decision: null,
  },
  ai_advisory: {
    run: {
      run_id: 'airun_01m99574f2g2xraz9mg1zd1xy2',
      feature: 'review.release_readiness',
      status: 'succeeded',
      simulated: true,
      label: 'Simulated',
      created_at: '2026-12-07T10:00:00.000Z',
      output: {
        summary: 'Simulated readiness analysis.',
        critical_blockers: [],
        outstanding_verification: [],
        known_risks: [],
        recommended_mitigation: [],
        suggested_qa_actions: [],
        recommended_decision: 'ready_for_owner_decision',
        decision_rationale: 'Simulated.',
        missing_information: [],
        limitations: null,
      },
    },
    label: 'AI advisory',
    simulated: true,
    recommended_decision: 'ready_for_owner_decision',
    effective_ai_recommendation: 'do_not_release',
    conflicts_with_gates: true,
    note: 'The AI recommendation was limited to what the deterministic gates allow.',
  },
  history: [],
  decision_authority: 'Only the deterministic quality gates and the owner decide a release.',
  formal_approval: false,
  ...overrides,
});

export function fakeReviewApi(overrides: Partial<AiReviewApi> = {}): AiReviewApi {
  const notMocked = () => vi.fn().mockRejectedValue(new Error('not mocked'));
  return {
    listReviews: vi
      .fn()
      .mockResolvedValue({ data: { items: [sampleReview()] }, pagination: { limit: 50, next_cursor: null } }),
    createReview: vi.fn().mockResolvedValue(sampleReview()),
    getReview: vi.fn().mockResolvedValue(sampleReview()),
    getReportMarkdown: vi
      .fn()
      .mockResolvedValue({ format: 'markdown', content: '# Code review\n\n**Simulated**', simulated: true }),
    getVerification: vi.fn().mockResolvedValue(sampleLedger()),
    getFindingSource: notMocked(),
    updateFinding: vi.fn().mockResolvedValue(sampleFinding({ status: 'acknowledged' })),
    proposeFromFinding: vi.fn().mockResolvedValue({
      recommendation_id: 'airec_1',
      kind: 'task',
      status: 'proposed',
      finding_id: FINDING_ID,
    }),
    getDashboard: vi.fn().mockResolvedValue(sampleDashboard()),
    getWorkflowTemplates: vi.fn().mockResolvedValue(sampleCatalog()),
    getReadiness: vi.fn().mockResolvedValue(sampleReadiness()),
    startReadiness: vi.fn().mockResolvedValue(sampleReadiness()),
    ...overrides,
  };
}

export function fakeAiApiWithReview(review: Partial<AiReviewApi> = {}, configured = true): AiApi {
  return { ...fakeCenterApi(), configured, review: fakeReviewApi(review) };
}
