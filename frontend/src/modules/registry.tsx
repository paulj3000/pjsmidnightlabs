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
  /** Primary modules form the main navigation; secondary ones are grouped under "Tools". */
  group: 'primary' | 'secondary';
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
    id: 'agents',
    label: 'Agents',
    to: '/agents',
    icon: '◉',
    group: 'primary',
    routes: [
      { path: 'agents', element: page(() => import('../pages/app/Agents')) },
      { path: 'agents/:agentId', element: page(() => import('../pages/app/AgentDetail')) },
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
    label: 'Integration',
    to: '/integration',
    icon: '⇄',
    group: 'secondary',
    routes: [{ path: 'integration', element: page(() => import('../pages/app/Integration')) }],
  },
];
