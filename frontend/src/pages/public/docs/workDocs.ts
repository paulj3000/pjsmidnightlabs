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
    path: 'tasks/wip-limits',
    file: 'wip-limits.md',
    label: 'WIP limits',
    title: 'Work-in-progress limits',
    description:
      'Stage, project, agent, capability-group and host limits, where they are enforced, overrides and concurrency.',
    load: () => import('../../../../../docs/work/wip-limits.md?raw'),
  },
  {
    path: 'tasks/branches',
    file: 'branches.md',
    label: 'Task branches',
    title: 'Task branches',
    description:
      'Associate tasks with repositories, branches, worktrees, jobs, commits and pull requests; branch warnings.',
    load: () => import('../../../../../docs/work/branches.md?raw'),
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
    path: 'integrations/trello-pilot',
    file: 'trello-pilot-v0.5.1.md',
    label: 'Trello pilot',
    title: 'Real-world Trello pilot (v0.5.1)',
    description: 'Read-only verification against real Trello on a disposable board, with writes disabled.',
    load: () => import('../../../../../docs/integrations/trello-pilot-v0.5.1.md?raw'),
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

/** Remote orchestration help pages (docs/orchestrator/*.md, v0.5). */
export const ORCHESTRATOR_DOCS: MarkdownHelpDoc[] = [
  {
    path: 'orchestrator',
    file: 'overview.md',
    label: 'Orchestration overview',
    title: 'Remote orchestration overview',
    description: 'Architecture, concepts, safety defaults and what must be true before a host runs a job.',
    load: () => import('../../../../../docs/orchestrator/overview.md?raw'),
  },
  {
    path: 'orchestrator/installation',
    file: 'installation.md',
    label: 'Installation',
    title: 'Installing and registering the Orchestrator',
    description:
      'Virtual environment or pipx, registration with a one-time token on stdin, and enabling execution locally.',
    load: () => import('../../../../../docs/orchestrator/installation.md?raw'),
  },
  {
    path: 'orchestrator/install-platforms',
    file: 'install-platforms.md',
    label: 'Installer platforms',
    title: 'Platform notes for the installer (v0.5.1)',
    description: 'Ubuntu, Linux Mint, Debian, WSL 2 and EC2 prerequisites for the user-level installer.',
    load: () => import('../../../../../docs/orchestrator/install-platforms.md?raw'),
  },
  {
    path: 'orchestrator/upgrade-and-uninstall',
    file: 'upgrade-and-uninstall.md',
    label: 'Upgrade and uninstall',
    title: 'Upgrade and uninstall (v0.5.1)',
    description: 'Upgrade order, rollback and an uninstaller that never touches repositories or agents.',
    load: () => import('../../../../../docs/orchestrator/upgrade-and-uninstall.md?raw'),
  },
  {
    path: 'orchestrator/linux-systemd',
    file: 'linux-systemd.md',
    label: 'Linux service',
    title: 'Linux service with systemd',
    description:
      'The systemd user unit, restart and stop behaviour, hardening, resource limits and log rotation.',
    load: () => import('../../../../../docs/orchestrator/linux-systemd.md?raw'),
  },
  {
    path: 'orchestrator/wsl',
    file: 'windows-wsl.md',
    label: 'Windows (WSL)',
    title: 'Windows with WSL 2',
    description: 'Running the Orchestrator inside WSL 2, with or without systemd.',
    load: () => import('../../../../../docs/orchestrator/windows-wsl.md?raw'),
  },
  {
    path: 'orchestrator/aws-ec2',
    file: 'aws-ec2.md',
    label: 'AWS EC2 host',
    title: 'Optional AWS EC2 development host',
    description: 'No inbound ports, Session Manager instead of SSH, a minimal instance role and costs.',
    load: () => import('../../../../../docs/orchestrator/aws-ec2.md?raw'),
  },
  {
    path: 'orchestrator/claude-code',
    file: 'claude-code.md',
    label: 'Claude Code',
    title: 'Claude Code provider',
    description: 'Verified flags, local tool and permission settings, authentication and costs.',
    load: () => import('../../../../../docs/orchestrator/claude-code.md?raw'),
  },
  {
    path: 'orchestrator/codex',
    file: 'codex.md',
    label: 'Codex CLI',
    title: 'OpenAI Codex CLI provider',
    description: 'Verified flags and sandboxes, the unverified Copilot CLI opt-in and custom local adapters.',
    load: () => import('../../../../../docs/orchestrator/codex.md?raw'),
  },
  {
    path: 'orchestrator/jobs',
    file: 'jobs-and-approvals.md',
    label: 'Jobs and approvals',
    title: 'Jobs, approvals, dispatch and recovery',
    description:
      'Lifecycle, approval bound to the prompt hash, dispatch, leases, fencing, Recovery Required and logs.',
    load: () => import('../../../../../docs/orchestrator/jobs-and-approvals.md?raw'),
  },
  {
    path: 'orchestrator/worktrees',
    file: 'worktrees.md',
    label: 'Worktrees',
    title: 'Git worktree policy',
    description: 'One worktree and branch per job; nothing destructive, ever.',
    load: () => import('../../../../../docs/orchestrator/worktrees.md?raw'),
  },
  {
    path: 'orchestrator/rules',
    file: 'rules-and-recommendations.md',
    label: 'Workflow rules',
    title: 'Workflow rules and recommendations',
    description: 'The fixed rule catalogue, recommend-first mode, idempotency and loop prevention.',
    load: () => import('../../../../../docs/orchestrator/rules-and-recommendations.md?raw'),
  },
  {
    path: 'orchestrator/notifications',
    file: 'notifications.md',
    label: 'Notifications',
    title: 'Notifications (v0.5)',
    description: 'Stored notifications, preferences, duplicate suppression and flood control.',
    load: () => import('../../../../../docs/orchestrator/notifications.md?raw'),
  },
  {
    path: 'orchestrator/emergency-shutdown',
    file: 'emergency-shutdown.md',
    label: 'Emergency shutdown',
    title: 'Emergency shutdown',
    description: 'Every way to stop execution and what happens to running jobs.',
    load: () => import('../../../../../docs/orchestrator/emergency-shutdown.md?raw'),
  },
  {
    path: 'orchestrator/security',
    file: 'security.md',
    label: 'Orchestrator security',
    title: 'Remote orchestration security',
    description: 'Opt-in layers, no remote shell, host credentials, local execution safety and redaction.',
    load: () => import('../../../../../docs/orchestrator/security.md?raw'),
  },
  {
    path: 'orchestrator/threat-model',
    file: 'threat-model.md',
    label: 'Threat model',
    title: 'Threat model — remote orchestration',
    description: 'Assets, trust boundaries, attackers, mitigations as implemented and residual risks.',
    load: () => import('../../../../../docs/orchestrator/threat-model.md?raw'),
  },
  {
    path: 'orchestrator/troubleshooting',
    file: 'troubleshooting.md',
    label: 'Orchestrator troubleshooting',
    title: 'Troubleshooting remote orchestration',
    description: 'Registration, offline hosts, jobs that are never claimed, recovery and provider problems.',
    load: () => import('../../../../../docs/orchestrator/troubleshooting.md?raw'),
  },
  {
    path: 'orchestrator/costs',
    file: 'costs.md',
    label: 'Orchestration costs',
    title: 'Remote orchestration costs',
    description: 'Every-minute evaluators, per-host heartbeats and polls, per-job logs, with examples.',
    load: () => import('../../../../../docs/orchestrator/costs.md?raw'),
  },
  {
    path: 'orchestrator/budgets',
    file: 'budgets.md',
    label: 'Budgets and cost enforcement',
    title: 'Budgets and cost enforcement',
    description:
      'Job, agent, project and account limits; what each provider can enforce and what is only estimated.',
    load: () => import('../../../../../docs/orchestrator/budgets.md?raw'),
  },
  {
    path: 'orchestrator/runtime-safety',
    file: 'runtime-safety.md',
    label: 'Runtime safety and limits',
    title: 'Runtime safety: non-root execution, watchdog and resource limits (v0.5.1)',
    description:
      'Why jobs never run as root, disconnected-host cancellation, process-tree termination and local resource limits.',
    load: () => import('../../../../../docs/orchestrator/runtime-safety.md?raw'),
  },
  {
    path: 'orchestrator/concurrency',
    file: 'concurrency.md',
    label: 'Concurrency guarantees',
    title: 'Concurrency guarantees and race testing (v0.5.1)',
    description:
      'Conditional writes for claims, leases, cancellation and dispatch, and the DynamoDB Local race suite.',
    load: () => import('../../../../../docs/orchestrator/concurrency.md?raw'),
  },
  {
    path: 'orchestrator/migration',
    file: 'migration.md',
    label: 'Migration',
    title: 'Migrating to v0.5',
    description: 'Upgrading from v0.4 and moving existing tmux or systemd agent setups over safely.',
    load: () => import('../../../../../docs/orchestrator/migration.md?raw'),
  },
  {
    path: 'orchestrator/samples',
    file: 'samples.md',
    label: 'Samples',
    title: 'Sample configurations and prompt templates',
    description: 'Example host configurations, profiles, templates and rules with fake values.',
    load: () => import('../../../../../docs/orchestrator/samples.md?raw'),
  },
  {
    path: 'orchestrator/owner-qa',
    file: 'owner-qa-checklist.md',
    label: 'Owner QA checklist (v0.5)',
    title: 'Owner QA checklist — v0.5',
    description: 'What to check after deploying v0.5 with your own host.',
    load: () => import('../../../../../docs/orchestrator/owner-qa-checklist.md?raw'),
  },
  {
    path: 'orchestrator/owner-qa-plans',
    file: 'owner-qa-plans.md',
    label: 'Owner QA test plans (v0.5)',
    title: 'Owner QA test plans (v0.5)',
    description: 'Import QA-V05-01 … QA-V05-07 into your own account and run them with the QA Manager.',
    load: () => import('../../../../../docs/orchestrator/owner-qa-plans.md?raw'),
  },
  {
    path: 'orchestrator/pilot',
    file: 'pilot-v0.5.1.md',
    label: 'Pilot procedure',
    title: 'Real-world Orchestrator pilot (v0.5.1)',
    description:
      'The 22-step first pilot on one noncritical computer and a disposable repository, with rollback.',
    load: () => import('../../../../../docs/orchestrator/pilot-v0.5.1.md?raw'),
  },
  {
    path: 'orchestrator/api-contract',
    file: 'api-contract.md',
    label: 'API contract',
    title: 'Remote orchestration API contract',
    description: 'The host-facing Orchestrator API and the v0.5 dashboard routes.',
    load: () => import('../../../../../docs/orchestrator/api-contract.md?raw'),
  },
];

/**
 * Operations, release and architecture pages (v0.5.1). They come from several docs/ directories, so `file` is the
 * path relative to docs/ (for example `operations/readiness.md`).
 */
export const PLATFORM_DOCS: MarkdownHelpDoc[] = [
  {
    path: 'operations/owner-qa-v0.5.1',
    file: 'qa/v0.5.1-owner-qa.md',
    label: 'Owner QA (v0.1–v0.5.1)',
    title: 'Consolidated owner QA checklist — v0.1 to v0.5.1',
    description: 'QA-01 … QA-20 with steps, expected results and evidence; importable into the QA Manager.',
    load: () => import('../../../../../docs/qa/v0.5.1-owner-qa.md?raw'),
  },
  {
    path: 'operations/readiness',
    file: 'operations/readiness.md',
    label: 'Readiness page',
    title: 'Production readiness page (v0.5.1)',
    description: 'What each readiness component checks and why nothing unverified is shown as healthy.',
    load: () => import('../../../../../docs/operations/readiness.md?raw'),
  },
  {
    path: 'operations/deployment-verification',
    file: 'deployment/verification-v0.5.1.md',
    label: 'Deployment verification',
    title: 'Production deployment verification (v0.5.1)',
    description: 'What was verified read-only, the gaps found, and the owner commands for the rest.',
    load: () => import('../../../../../docs/deployment/verification-v0.5.1.md?raw'),
  },
  {
    path: 'operations/email',
    file: 'notifications/email.md',
    label: 'Email notifications',
    title: 'Email notifications (optional, Amazon SES)',
    description: 'Off by default: owner SES configuration, preferences, limits and delivery history.',
    load: () => import('../../../../../docs/notifications/email.md?raw'),
  },
  {
    path: 'architecture/owner-decisions',
    file: 'architecture/adr/0029-v051-owner-decisions.md',
    label: 'Owner decisions (v0.5.1)',
    title: 'ADR-0029: v0.5.1 owner decisions',
    description:
      'No root execution, synthetic-only simulated prompt logging, and the integration secrets namespace.',
    load: () => import('../../../../../docs/architecture/adr/0029-v051-owner-decisions.md?raw'),
  },
  {
    path: 'architecture/review-v0.5.1',
    file: 'architecture/review-v0.5.1.md',
    label: 'Architecture review',
    title: 'Architecture and technical-debt review (v0.5.1)',
    description: 'Route inventory, modules, cross-cutting concerns and prioritized technical debt.',
    load: () => import('../../../../../docs/architecture/review-v0.5.1.md?raw'),
  },
  {
    path: 'architecture/ai-context',
    file: 'architecture/ai-context-interfaces.md',
    label: 'AI context interfaces',
    title: 'AI context interfaces (v0.6 preparation)',
    description: 'Read-only, tenant-scoped snapshots and the rules a future AI subsystem must follow.',
    load: () => import('../../../../../docs/architecture/ai-context-interfaces.md?raw'),
  },
];

function routes(docs: MarkdownHelpDoc[], prefix = ''): Record<string, string> {
  return Object.fromEntries(docs.map((d) => [`${prefix}${d.file}`, `/docs/${d.path}`]));
}

/** Links inside docs/work/*.md (same directory, plus the sibling integration and QA guides). */
export const TASK_DOC_LINKS: Record<string, string> = {
  ...routes(PLATFORM_DOCS, '../'),
  ...routes(TASK_DOCS),
  ...routes(ORCHESTRATOR_DOCS, '../orchestrator/'),
  ...routes(INTEGRATION_DOCS, '../integrations/'),
  ...routes(QA_DOCS, '../qa-manager/'),
};

/** Links inside docs/integrations/*.md. */
export const INTEGRATION_DOC_LINKS: Record<string, string> = {
  ...routes(PLATFORM_DOCS, '../'),
  ...routes(INTEGRATION_DOCS),
  ...routes(TASK_DOCS, '../work/'),
  ...routes(QA_DOCS, '../qa-manager/'),
  '../github/github-app-setup.md': '/docs/github-integration',
};

/** Links inside docs/orchestrator/*.md (same directory, plus the task, integration and QA guides). */
export const ORCHESTRATOR_DOC_LINKS: Record<string, string> = {
  ...routes(PLATFORM_DOCS, '../'),
  ...routes(ORCHESTRATOR_DOCS),
  ...routes(TASK_DOCS, '../work/'),
  ...routes(INTEGRATION_DOCS, '../integrations/'),
  ...routes(QA_DOCS, '../qa-manager/'),
};

/** Same-directory links between the architecture pages (docs/architecture/*.md). */
const ARCHITECTURE_DOC_LINKS: Record<string, string> = Object.fromEntries(
  PLATFORM_DOCS.filter((d) => d.file.startsWith('architecture/')).map((d) => [
    d.file.slice('architecture/'.length),
    `/docs/${d.path}`,
  ]),
);

/** Links inside the v0.5.1 operations and architecture pages (one or two directory levels below docs/). */
export const PLATFORM_DOC_LINKS: Record<string, string> = {
  ...ARCHITECTURE_DOC_LINKS,
  ...Object.fromEntries(
    ['../', '../../'].flatMap((up) =>
      Object.entries({
        ...routes(PLATFORM_DOCS, up),
        ...routes(ORCHESTRATOR_DOCS, `${up}orchestrator/`),
        ...routes(TASK_DOCS, `${up}work/`),
        ...routes(INTEGRATION_DOCS, `${up}integrations/`),
        ...routes(QA_DOCS, `${up}qa-manager/`),
      }),
    ),
  ),
};
