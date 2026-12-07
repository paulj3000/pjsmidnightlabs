/**
 * Application modules. Each module contributes navigation entries and routes; App.tsx and the sidebar
 * are generated from this list, so a future module (QA, deployments, AI recommendations, …) is added
 * by registering it here with its own pages. Only implemented modules are registered: there are no
 * placeholder screens.
 */
import { lazy, type ComponentType, type LazyExoticComponent } from 'react';

type Page = LazyExoticComponent<ComponentType>;

export interface ModuleRoute {
  /** Path relative to the app root, e.g. "projects/:projectId/*". */
  path: string;
  element: Page;
}

export interface AppModule {
  id: string;
  label: string;
  /** Navigation target. */
  to: string;
  icon: string;
  /**
   * Primary modules form the main navigation; "ai" ones are grouped under "AI" (v0.6, spec section 48); secondary
   * ones are grouped under "Tools".
   */
  group: 'primary' | 'ai' | 'secondary';
  /** Highlight the nav entry only on an exact match (for an entry whose path prefixes its siblings', e.g. /ai). */
  end?: boolean;
  routes: ModuleRoute[];
}

const page = (loader: () => Promise<{ default: ComponentType }>): Page => lazy(loader);

export const MODULES: AppModule[] = [
  {
    id: 'dashboard',
    label: 'Dashboard',
    to: '/dashboard',
    icon: '◧',
    group: 'primary',
    routes: [{ path: 'dashboard', element: page(() => import('../pages/app/Dashboard')) }],
  },
  // v0.6 AI group (spec section 48). The Project Manager pages (/ai/pm) are registered by the AI Project Manager
  // module; this entry only provides its navigation link.
  {
    id: 'ai-command-center',
    label: 'Command Center',
    to: '/ai',
    icon: '✦',
    group: 'ai',
    end: true,
    routes: [{ path: 'ai', element: page(() => import('../pages/app/ai/CommandCenter')) }],
  },
  {
    id: 'ai-recommendations',
    label: 'Recommendations',
    to: '/ai/recommendations',
    icon: '✧',
    group: 'ai',
    routes: [
      { path: 'ai/recommendations', element: page(() => import('../pages/app/ai/Recommendations')) },
      {
        path: 'ai/recommendations/:recommendationId',
        element: page(() => import('../pages/app/ai/RecommendationDetail')),
      },
    ],
  },
  {
    id: 'ai-project-manager',
    label: 'Project Manager',
    to: '/ai/pm',
    icon: '◈',
    group: 'ai',
    routes: [],
  },
  // v0.7 AI QA Manager (PML04): dashboard and analysis pages under /ai/qa.
  {
    id: 'ai-qa-manager',
    label: 'QA Manager',
    to: '/ai/qa',
    icon: '◇',
    group: 'ai',
    routes: [{ path: 'ai/qa/*', element: page(() => import('../pages/app/ai/qa/AiQa')) }],
  },
  {
    id: 'ai-code-review',
    label: 'Code review',
    to: '/ai/review',
    icon: '◎',
    group: 'ai',
    routes: [{ path: 'ai/review/*', element: page(() => import('../pages/app/ai/review/AiReview')) }],
  },
  {
    id: 'ai-usage',
    label: 'AI usage',
    to: '/ai/usage',
    icon: '◔',
    group: 'ai',
    routes: [{ path: 'ai/usage', element: page(() => import('../pages/app/ai/AiUsage')) }],
  },
  {
    id: 'ai-settings',
    label: 'AI settings',
    to: '/ai/settings',
    icon: '⚙',
    group: 'ai',
    routes: [{ path: 'ai/settings/*', element: page(() => import('../pages/app/ai/AiSettings')) }],
  },
  {
    id: 'projects',
    label: 'Projects',
    to: '/projects',
    icon: '▦',
    group: 'primary',
    routes: [
      { path: 'projects', element: page(() => import('../pages/app/Projects')) },
      { path: 'projects/:projectId/*', element: page(() => import('../pages/app/ProjectDetail')) },
    ],
  },
  {
    id: 'requirements',
    label: 'Requirements',
    to: '/requirements',
    icon: '❏',
    group: 'primary',
    routes: [
      { path: 'requirements', element: page(() => import('../pages/app/requirements/Requirements')) },
      { path: 'requirements/new', element: page(() => import('../pages/app/requirements/RequirementForm')) },
      {
        path: 'requirements/traceability',
        element: page(() => import('../pages/app/requirements/Traceability')),
      },
      {
        path: 'requirements/:requirementId',
        element: page(() => import('../pages/app/requirements/RequirementDetail')),
      },
      {
        path: 'requirements/:requirementId/edit',
        element: page(() => import('../pages/app/requirements/RequirementForm')),
      },
    ],
  },
  {
    id: 'tasks',
    label: 'Tasks',
    to: '/tasks',
    icon: '☑',
    group: 'primary',
    routes: [
      { path: 'tasks', element: page(() => import('../pages/app/tasks/TaskDashboard')) },
      { path: 'tasks/list', element: page(() => import('../pages/app/tasks/TaskList')) },
      { path: 'tasks/board', element: page(() => import('../pages/app/tasks/TaskBoard')) },
      { path: 'tasks/new', element: page(() => import('../pages/app/tasks/TaskForm')) },
      { path: 'tasks/dependencies', element: page(() => import('../pages/app/tasks/Dependencies')) },
      { path: 'tasks/milestones', element: page(() => import('../pages/app/tasks/Milestones')) },
      {
        path: 'tasks/milestones/:milestoneId',
        element: page(() => import('../pages/app/tasks/MilestoneDetail')),
      },
      { path: 'tasks/settings', element: page(() => import('../pages/app/tasks/WorkSettings')) },
      { path: 'tasks/:taskId', element: page(() => import('../pages/app/tasks/TaskDetail')) },
      { path: 'tasks/:taskId/edit', element: page(() => import('../pages/app/tasks/TaskForm')) },
    ],
  },
  {
    id: 'agents',
    label: 'Agents',
    to: '/agents',
    icon: '◉',
    group: 'primary',
    routes: [
      { path: 'agents', element: page(() => import('../pages/app/Agents')) },
      { path: 'agents/profiles', element: page(() => import('../pages/app/agents/AgentProfiles')) },
      {
        path: 'agents/profiles/:agentProfileId',
        element: page(() => import('../pages/app/agents/AgentProfileDetail')),
      },
      {
        path: 'agents/execution-profiles',
        element: page(() => import('../pages/app/agents/ExecutionProfiles')),
      },
      {
        path: 'agents/execution-profiles/:executionProfileId',
        element: page(() => import('../pages/app/agents/ExecutionProfileDetail')),
      },
      { path: 'agents/:agentId', element: page(() => import('../pages/app/AgentDetail')) },
    ],
  },
  {
    id: 'infrastructure',
    label: 'Infrastructure',
    to: '/infrastructure',
    icon: '▤',
    group: 'primary',
    routes: [
      {
        path: 'infrastructure',
        element: page(() => import('../pages/app/infrastructure/InfrastructureOverview')),
      },
      {
        path: 'infrastructure/enroll',
        element: page(() => import('../pages/app/infrastructure/EnrollHost')),
      },
      {
        path: 'infrastructure/settings',
        element: page(() => import('../pages/app/infrastructure/ExecutionSettings')),
      },
      {
        path: 'infrastructure/budgets',
        element: page(() => import('../pages/app/infrastructure/Budgets')),
      },
      {
        path: 'infrastructure/hosts/:hostId',
        element: page(() => import('../pages/app/infrastructure/HostDetail')),
      },
      // v0.5.1 production readiness (account-level).
      { path: 'readiness', element: page(() => import('../pages/app/infrastructure/Readiness')) },
    ],
  },
  {
    id: 'orchestrator',
    label: 'Orchestrator',
    to: '/orchestrator',
    icon: '⟳',
    group: 'primary',
    routes: [
      {
        path: 'orchestrator',
        element: page(() => import('../pages/app/orchestrator/OrchestratorDashboard')),
      },
      { path: 'orchestrator/jobs/new', element: page(() => import('../pages/app/orchestrator/NewJob')) },
      {
        path: 'orchestrator/jobs/:jobId',
        element: page(() => import('../pages/app/orchestrator/JobDetail')),
      },
      {
        path: 'orchestrator/prompts',
        element: page(() => import('../pages/app/orchestrator/PromptTemplates')),
      },
      {
        path: 'orchestrator/prompts/:templateId',
        element: page(() => import('../pages/app/orchestrator/PromptTemplateDetail')),
      },
      { path: 'orchestrator/rules', element: page(() => import('../pages/app/orchestrator/Rules')) },
      {
        path: 'orchestrator/rules/:ruleId',
        element: page(() => import('../pages/app/orchestrator/RuleDetail')),
      },
      {
        path: 'orchestrator/recommendations',
        element: page(() => import('../pages/app/orchestrator/Recommendations')),
      },
    ],
  },
  {
    id: 'github',
    label: 'GitHub',
    to: '/github',
    icon: '⑂',
    group: 'primary',
    routes: [
      { path: 'github', element: page(() => import('../pages/app/GitHub')) },
      { path: 'github/callback', element: page(() => import('../pages/app/GitHubCallback')) },
      {
        path: 'github/repositories/:repoId/pulls/:number',
        element: page(() => import('../pages/app/PullRequestDetail')),
      },
      { path: 'github/repositories/:repoId/*', element: page(() => import('../pages/app/RepositoryDetail')) },
    ],
  },
  {
    id: 'qa',
    label: 'QA',
    to: '/qa',
    icon: '✓',
    group: 'primary',
    routes: [
      { path: 'qa', element: page(() => import('../pages/app/qa/QaOverview')) },
      { path: 'qa/plans', element: page(() => import('../pages/app/qa/TestPlans')) },
      { path: 'qa/plans/:planId', element: page(() => import('../pages/app/qa/TestPlanDetail')) },
      { path: 'qa/cases', element: page(() => import('../pages/app/qa/TestCases')) },
      { path: 'qa/cases/:caseId', element: page(() => import('../pages/app/qa/TestCaseDetail')) },
      { path: 'qa/runs', element: page(() => import('../pages/app/qa/Runs')) },
      { path: 'qa/runs/:runId', element: page(() => import('../pages/app/qa/RunDetail')) },
      { path: 'qa/runs/:runId/execute/:caseId', element: page(() => import('../pages/app/qa/ExecuteRun')) },
      { path: 'qa/automated', element: page(() => import('../pages/app/qa/Automated')) },
      { path: 'qa/automated/:reportId', element: page(() => import('../pages/app/qa/AutomatedReport')) },
      { path: 'qa/defects', element: page(() => import('../pages/app/qa/Defects')) },
      { path: 'qa/defects/:defectId', element: page(() => import('../pages/app/qa/DefectDetail')) },
      { path: 'qa/regression', element: page(() => import('../pages/app/qa/Regression')) },
      { path: 'qa/readiness', element: page(() => import('../pages/app/qa/Readiness')) },
      { path: 'qa/readiness/:rcId', element: page(() => import('../pages/app/qa/ReleaseDetail')) },
      { path: 'qa/settings', element: page(() => import('../pages/app/qa/QaSettings')) },
    ],
  },
  {
    id: 'activity',
    label: 'Activity',
    to: '/activity',
    icon: '≋',
    group: 'primary',
    routes: [{ path: 'activity', element: page(() => import('../pages/app/Activity')) }],
  },
  {
    id: 'integrations',
    label: 'Integrations',
    to: '/integrations',
    icon: '⇆',
    group: 'primary',
    routes: [
      { path: 'integrations', element: page(() => import('../pages/app/integrations/Integrations')) },
      {
        path: 'integrations/trello/new',
        element: page(() => import('../pages/app/integrations/ConnectTrello')),
      },
      { path: 'integrations/conflicts', element: page(() => import('../pages/app/integrations/Conflicts')) },
      {
        path: 'integrations/github-issues',
        element: page(() => import('../pages/app/integrations/GitHubIssues')),
      },
      {
        path: 'integrations/:connectionId',
        element: page(() => import('../pages/app/integrations/ConnectionDetail')),
      },
      {
        path: 'integrations/:connectionId/bindings/:bindingId',
        element: page(() => import('../pages/app/integrations/BindingDetail')),
      },
    ],
  },
  {
    id: 'settings',
    label: 'Settings',
    to: '/settings',
    icon: '⚙',
    group: 'primary',
    routes: [{ path: 'settings', element: page(() => import('../pages/app/AccountSettings')) }],
  },
  {
    id: 'messages',
    label: 'Messages',
    to: '/messages',
    icon: '☰',
    group: 'secondary',
    routes: [{ path: 'messages', element: page(() => import('../pages/app/Messages')) }],
  },
  {
    id: 'api-keys',
    label: 'API Keys',
    to: '/api-keys',
    icon: '⚿',
    group: 'secondary',
    routes: [{ path: 'api-keys', element: page(() => import('../pages/app/ApiKeys')) }],
  },
  {
    id: 'integration',
    label: 'Reporting setup',
    to: '/integration',
    icon: '⇄',
    group: 'secondary',
    routes: [{ path: 'integration', element: page(() => import('../pages/app/Integration')) }],
  },
];
