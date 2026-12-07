/**
 * The Quality Assurance help pages. Each page is a repository document (docs/qa-manager/*.md, the single source of
 * truth) rendered by MarkdownDoc; the Markdown is loaded on demand so it is not part of the main bundle.
 */

export interface QaDoc {
  /** Route under /docs. */
  path: string;
  /** Repository file name in docs/qa-manager/ (also the key for links between the documents). */
  file: string;
  /** Short label for the side navigation. */
  label: string;
  title: string;
  description: string;
  load: () => Promise<{ default: string }>;
}

export const QA_DOCS: QaDoc[] = [
  {
    path: 'qa',
    file: 'overview.md',
    label: 'QA Manager',
    title: 'QA Manager',
    description:
      'Test plans, cases, manual execution, defects, evidence, automated results, regression and release readiness in one place.',
    load: () => import('../../../../../docs/qa-manager/overview.md?raw'),
  },
  {
    path: 'qa/plans',
    file: 'test-plans.md',
    label: 'Test plans',
    title: 'Test plans',
    description: 'Ordered sets of test cases for a release, subsystem or environment.',
    load: () => import('../../../../../docs/qa-manager/test-plans.md?raw'),
  },
  {
    path: 'qa/cases',
    file: 'test-cases.md',
    label: 'Test cases',
    title: 'Test cases',
    description: 'Fields, immutable versions, and the JSON and CSV import and export formats.',
    load: () => import('../../../../../docs/qa-manager/test-cases.md?raw'),
  },
  {
    path: 'qa/execution',
    file: 'manual-execution.md',
    label: 'Manual execution',
    title: 'Manual execution',
    description: 'Runs, step results, derived outcomes, finalizing and audited corrections.',
    load: () => import('../../../../../docs/qa-manager/manual-execution.md?raw'),
  },
  {
    path: 'qa/defects',
    file: 'defects.md',
    label: 'Defects',
    title: 'Defects',
    description:
      'Status workflow, verification policy, retests, read-only GitHub correlation and issue drafts.',
    load: () => import('../../../../../docs/qa-manager/defects.md?raw'),
  },
  {
    path: 'qa/evidence',
    file: 'evidence.md',
    label: 'Evidence',
    title: 'Evidence',
    description: 'Allowed file types, size limits, privacy, retention and the pre-signed upload flow.',
    load: () => import('../../../../../docs/qa-manager/evidence.md?raw'),
  },
  {
    path: 'qa/automated',
    file: 'automated-results.md',
    label: 'Automated results',
    title: 'Automated results',
    description:
      'POST /v1/qa/reports: JSON and JUnit reports, large uploads, idempotency, rate limits and error codes.',
    load: () => import('../../../../../docs/qa-manager/automated-results.md?raw'),
  },
  {
    path: 'qa/github-actions',
    file: 'github-actions.md',
    label: 'GitHub Actions',
    title: 'GitHub Actions',
    description:
      'Send test results from GitHub Actions with the example workflow, curl script or Python SDK.',
    load: () => import('../../../../../docs/qa-manager/github-actions.md?raw'),
  },
  {
    path: 'qa/sdk',
    file: 'sdk.md',
    label: 'Python SDK',
    title: 'Python SDK for automated results',
    description: 'qa_report, qa_report_junit, sessions and suite failures from Python.',
    load: () => import('../../../../../docs/qa-manager/sdk.md?raw'),
  },
  {
    path: 'qa/regression',
    file: 'regression.md',
    label: 'Regression',
    title: 'Regression selection',
    description: 'Deterministic regression recommendations from changed files, rules and glob patterns.',
    load: () => import('../../../../../docs/qa-manager/regression.md?raw'),
  },
  {
    path: 'qa/readiness',
    file: 'release-readiness.md',
    label: 'Release readiness',
    title: 'Release readiness',
    description: 'Release candidates, every quality gate rule, assessment status and owner approval.',
    load: () => import('../../../../../docs/qa-manager/release-readiness.md?raw'),
  },
  {
    path: 'qa/security',
    file: 'security.md',
    label: 'QA security',
    title: 'QA Manager security',
    description: 'Account isolation, untrusted report contents and evidence safety.',
    load: () => import('../../../../../docs/qa-manager/security.md?raw'),
  },
  {
    path: 'qa/troubleshooting',
    file: 'troubleshooting.md',
    label: 'Troubleshooting',
    title: 'QA Manager troubleshooting',
    description: 'Error codes, rejected uploads, gates that do not pass and live updates.',
    load: () => import('../../../../../docs/qa-manager/troubleshooting.md?raw'),
  },
];

/** Links between the QA documents, rewritten to their help-page routes. */
export const QA_DOC_LINKS: Record<string, string> = Object.fromEntries(
  QA_DOCS.map((d) => [d.file, `/docs/${d.path}`]),
);
