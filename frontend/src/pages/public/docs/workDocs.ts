/**
 * The Task Manager (docs/work/*.md) and Integrations (docs/integrations/*.md) help pages. Like the QA pages, each
 * page is the repository document itself (single source of truth) rendered by MarkdownDoc and loaded on demand.
 */
import type { QaDoc } from './qaDocs';
import { QA_DOCS } from './qaDocs';

/** A help page backed by one repository Markdown document. */
export type MarkdownHelpDoc = QaDoc;

export const TASK_DOCS: MarkdownHelpDoc[] = [
  {
    path: 'tasks',
    file: 'task-manager.md',
    label: 'Task Manager',
    title: 'Task Manager',
    description:
      'Native tasks with acceptance criteria, assignments, a policy-driven workflow, history, comments and bulk operations.',
    load: () => import('../../../../../docs/work/task-manager.md?raw'),
  },
  {
    path: 'tasks/kanban',
    file: 'kanban.md',
    label: 'Kanban board',
    title: 'Kanban board, lists and saved views',
    description:
      'Accessible drag and drop with a keyboard alternative, filters, presets, saved views and bulk actions.',
    load: () => import('../../../../../docs/work/kanban.md?raw'),
  },
  {
    path: 'tasks/requirements',
    file: 'requirements.md',
    label: 'Requirements',
    title: 'Requirements',
    description:
      'Versioned requirements, their workflow, the verification rule and traceability to tests and QA.',
    load: () => import('../../../../../docs/work/requirements.md?raw'),
  },
  {
    path: 'tasks/milestones',
    file: 'milestones.md',
    label: 'Milestones',
    title: 'Milestones',
    description: 'Release planning with explainable progress and QA release readiness.',
    load: () => import('../../../../../docs/work/milestones.md?raw'),
  },
  {
    path: 'tasks/dependencies',
    file: 'dependencies.md',
    label: 'Dependencies',
    title: 'Task dependencies',
    description:
      'Prerequisites, blocking and related links, subtasks, cross-project edges, cycles and overrides.',
    load: () => import('../../../../../docs/work/dependencies.md?raw'),
  },
  {
    path: 'tasks/defect-to-task',
    file: 'defect-to-task.md',
    label: 'Defect-to-task',
    title: 'Defect-to-task workflow',
    description: 'Failed QA → defect → corrective task → development → retest → verification.',
    load: () => import('../../../../../docs/work/defect-to-task.md?raw'),
  },
  {
    path: 'tasks/security',
    file: 'security.md',
    label: 'Task security',
    title: 'Task Manager and integrations security',
    description:
      'Account isolation, who can verify, credentials, write gating, webhooks and untrusted content.',
    load: () => import('../../../../../docs/work/security.md?raw'),
  },
  {
    path: 'tasks/troubleshooting',
    file: 'troubleshooting.md',
    label: 'Task troubleshooting',
    title: 'Task Manager and integrations troubleshooting',
    description: 'Error codes and fixes for tasks, requirements, milestones, Trello and GitHub Issues.',
    load: () => import('../../../../../docs/work/troubleshooting.md?raw'),
  },
  {
    path: 'tasks/costs',
    file: 'costs.md',
    label: 'Costs',
    title: 'Task Manager and integrations costs',
    description:
      'Rough monthly estimates: single-table items, the integration queue and Lambdas, and secrets.',
    load: () => import('../../../../../docs/work/costs.md?raw'),
  },
  {
    path: 'tasks/owner-qa',
    file: 'owner-qa-checklist.md',
    label: 'Owner QA checklist',
    title: 'Owner QA checklist — v0.4',
    description: 'What to check after deploying v0.4, including a real Trello account.',
    load: () => import('../../../../../docs/work/owner-qa-checklist.md?raw'),
  },
  {
    path: 'tasks/owner-qa-plans',
    file: 'owner-qa-plans.md',
    label: 'Owner QA test plans',
    title: 'Owner QA test plans (v0.4)',
    description: 'Import QA-V04-01 … QA-V04-05 into your own account and run them with the QA Manager.',
    load: () => import('../../../../../docs/work/owner-qa-plans.md?raw'),
  },
];

export const INTEGRATION_DOCS: MarkdownHelpDoc[] = [
  {
    path: 'integrations',
    file: 'overview.md',
    label: 'Integrations overview',
    title: 'Integrations overview',
    description:
      'The Universal Integration Engine: adapters, capabilities, bindings, field ownership, conflicts and loop prevention.',
    load: () => import('../../../../../docs/integrations/overview.md?raw'),
  },
  {
    path: 'integrations/trello',
    file: 'trello.md',
    label: 'Trello',
    title: 'Trello integration',
    description:
      'API key, token and application secret, webhooks, rate limits, what is imported, write capabilities and disconnect.',
    load: () => import('../../../../../docs/integrations/trello.md?raw'),
  },
  {
    path: 'integrations/github-issues',
    file: 'github-issues.md',
    label: 'GitHub Issues',
    title: 'GitHub Issues integration',
    description: 'Link and import issues with the existing read-only GitHub App; copyable issue drafts.',
    load: () => import('../../../../../docs/integrations/github-issues.md?raw'),
  },
  {
    path: 'integrations/synchronization',
    file: 'synchronization-policies.md',
    label: 'Synchronization policies',
    title: 'Synchronization policies',
    description: 'Field ownership, status policies, conflicts, duplicates, ordering and retries.',
    load: () => import('../../../../../docs/integrations/synchronization-policies.md?raw'),
  },
];

function routes(docs: MarkdownHelpDoc[], prefix = ''): Record<string, string> {
  return Object.fromEntries(docs.map((d) => [`${prefix}${d.file}`, `/docs/${d.path}`]));
}

/** Links inside docs/work/*.md (same directory, plus the sibling integration and QA guides). */
export const TASK_DOC_LINKS: Record<string, string> = {
  ...routes(TASK_DOCS),
  ...routes(INTEGRATION_DOCS, '../integrations/'),
  ...routes(QA_DOCS, '../qa-manager/'),
};

/** Links inside docs/integrations/*.md. */
export const INTEGRATION_DOC_LINKS: Record<string, string> = {
  ...routes(INTEGRATION_DOCS),
  ...routes(TASK_DOCS, '../work/'),
  ...routes(QA_DOCS, '../qa-manager/'),
  '../github/github-app-setup.md': '/docs/github-integration',
};
