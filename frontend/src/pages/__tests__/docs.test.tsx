import { gitHubAppValues } from '../../utils/githubAppValues';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { createMockAuth } from '../../auth/mockAuth';
import { Markdown } from '../../components/Markdown';
import { gravatarUrl } from '../../utils/gravatar';
import { parseBlocks, slugify } from '../../utils/markdown';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { QA_DOCS } from '../public/docs/qaDocs';
import {
  AI_DOCS,
  AI_DOC_LINKS,
  INTEGRATION_DOCS,
  INTEGRATION_DOC_LINKS,
  ORCHESTRATOR_DOCS,
  ORCHESTRATOR_DOC_LINKS,
  PLATFORM_DOCS,
  PLATFORM_DOC_LINKS,
  TASK_DOCS,
  TASK_DOC_LINKS,
} from '../public/docs/workDocs';

describe('Documentation', () => {
  it('has a docs home linking to the guides, reachable from the footer', async () => {
    const user = userEvent.setup();
    renderApp('/', { auth: createMockAuth() });
    const footer = await screen.findByRole('contentinfo', { name: 'Site' });
    await user.click(within(footer).getByRole('link', { name: 'Docs' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Documentation' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs$/);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'GitHub integration' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'GitHub integration' })).toBeInTheDocument();
  });

  it('shows copyable GitHub App URLs computed for this deployment', async () => {
    renderApp('/docs/github-integration', { auth: createMockAuth() });
    const panel = await screen.findByRole('region', { name: 'Values for this deployment' });
    const origin = window.location.origin;
    expect(within(panel).getByText(origin, { selector: 'code' })).toBeInTheDocument();
    expect(within(panel).getByText(`${origin}/github/callback`)).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Copy Callback URL' })).toBeInTheDocument();
    // The test build has no API URL, so the webhook value explains why it is missing instead of guessing.
    expect(within(panel).getByText(/no API URL configured/)).toBeInTheDocument();
  });

  it('builds the webhook URL from the deployment API URL', () => {
    const values = gitHubAppValues('https://api.example.com', 'https://pjsmidnightlabs.com');
    expect(Object.fromEntries(values.map((v) => [v.field, v.value]))).toEqual({
      'Homepage URL': 'https://pjsmidnightlabs.com',
      'Callback URL': 'https://pjsmidnightlabs.com/github/callback',
      'Webhook URL': 'https://api.example.com/v1/github/webhook',
      'Setup URL': '',
    });
  });

  it('renders the GitHub App setup guide as a help page', async () => {
    renderApp('/docs/github-integration', { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: 'GitHub integration' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: '1. Register the App' })).toHaveAttribute(
      'id',
      '1-register-the-app',
    );
    expect(screen.getByRole('heading', { level: 3, name: /Repository permissions/ })).toBeInTheDocument();
    const toc = screen.getByRole('navigation', { name: 'On this page' });
    expect(within(toc).getByRole('link', { name: 'Rotation' })).toHaveAttribute('href', '#rotation');
    expect(screen.getAllByRole('table').length).toBeGreaterThan(3);
    expect(
      screen.getByText(/aws secretsmanager get-secret-value --secret-id "\$SECRET_ID" \\/),
    ).toBeInTheDocument();
  });

  it('is linked from the signed-in footer as well', async () => {
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const footer = await screen.findByRole('contentinfo', { name: 'Site' });
    expect(within(footer).getByRole('link', { name: 'Docs' })).toHaveAttribute('href', '/docs');
  });
});

describe('Markdown renderer', () => {
  it('renders structure and never injects HTML', () => {
    const { container } = render(
      <MemoryRouter>
        <Markdown
          source={[
            '# Title',
            '',
            'Text with `code`, **bold**, *em*, [ext](https://example.com), [js](javascript:alert(1)) and [doc](other.md).',
            '',
            '<img src=x onerror=alert(1)>',
            '',
            '| A | B |',
            '| --- | --- |',
            '| `x\\|y` | 2 |',
            '',
            '1. First',
            '',
            '   ```json',
            '   { "a": 1 }',
            '   ```',
            '2. Second',
            '',
            '* bullet',
          ].join('\n')}
          linkMap={{ 'other.md': '/docs/other' }}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Title' })).toHaveAttribute('id', 'title');
    expect(screen.getByRole('link', { name: 'ext' })).toHaveAttribute('href', 'https://example.com');
    expect(screen.queryByRole('link', { name: 'js' })).toBeNull();
    expect(screen.getByRole('link', { name: 'doc' })).toHaveAttribute('href', '/docs/other');
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(screen.getByText('x|y')).toBeInTheDocument();
    expect(container.querySelectorAll('ol > li')).toHaveLength(2);
    expect(container.querySelector('ol pre')).toHaveTextContent('{ "a": 1 }');
  });

  it('slugifies like GitHub', () => {
    expect(slugify('0. Deploy first')).toBe('0-deploy-first');
    expect(slugify('Dev vs prod apps')).toBe('dev-vs-prod-apps');
    expect(parseBlocks('a\nb')).toEqual([{ kind: 'paragraph', text: 'a b' }]);
  });
});

describe('User menu', () => {
  it('opens from the avatar and signs out from the bottom item', async () => {
    const user = userEvent.setup();
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const button = await screen.findByRole('button', { name: 'Open user menu' });
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(button);
    const menu = screen.getByRole('menu', { name: 'User menu' });
    expect(within(menu).getByText('owner@example.com')).toBeInTheDocument();
    const items = within(menu).getAllByRole('menuitem');
    expect(items.at(-1)).toHaveTextContent('Sign out');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(button);
    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/signin'));
  });

  it('builds a Gravatar URL from the normalized e-mail', async () => {
    const url = await gravatarUrl('  Owner@Example.com ');
    expect(url).toBe(await gravatarUrl('owner@example.com'));
    expect(url).toMatch(/^https:\/\/gravatar\.com\/avatar\/[0-9a-f]{64}\?s=80&d=404$/);
  });
});

describe('Quality Assurance documentation', () => {
  it.each(QA_DOCS.map((d) => [`/docs/${d.path}`, d.title]))('renders %s', async (path, title) => {
    renderApp(path, { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    // The repository document's own title is replaced by the page heading, and its sections are rendered.
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
  });

  it('lists the QA guides on the docs home and in the side navigation', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const section = await screen.findByRole('region', { name: 'Quality Assurance' });
    expect(within(section).getAllByRole('link')).toHaveLength(QA_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'Release readiness' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Release readiness' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/qa\/readiness$/);
    expect(screen.getByRole('heading', { level: 3, name: /owner_approval/ })).toBeInTheDocument();
  });

  it('links between QA documents inside the help pages', async () => {
    renderApp('/docs/qa', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'QA Manager' });
    const table = screen.getAllByRole('table')[0];
    expect(within(table).getByRole('link', { name: 'Defects' })).toHaveAttribute('href', '/docs/qa/defects');
  });

  it('keeps the automated reporting guide link from the QA pages working', async () => {
    renderApp('/docs/qa-automated', { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: 'Automated results' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/qa\/automated$/);
  });
});

describe('Task Manager and Integrations documentation', () => {
  it.each([...TASK_DOCS, ...INTEGRATION_DOCS].map((d) => [`/docs/${d.path}`, d.title]))(
    'renders %s',
    async (path, title) => {
      renderApp(path, { auth: createMockAuth() });
      expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
      expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
      expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
    },
  );

  it('lists the task and integration guides on the docs home and in the side navigation', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const tasks = await screen.findByRole('region', { name: 'Tasks and requirements' });
    expect(within(tasks).getAllByRole('link')).toHaveLength(TASK_DOCS.length);
    const integrations = screen.getByRole('region', { name: 'Integrations' });
    expect(within(integrations).getAllByRole('link')).toHaveLength(INTEGRATION_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'Trello' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Trello integration' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/integrations\/trello$/);
    expect(screen.getByRole('heading', { level: 2, name: /Webhooks/ })).toBeInTheDocument();
    await user.click(within(nav).getByRole('link', { name: 'Kanban board' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Kanban board, lists and saved views' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/tasks\/kanban$/);
  });

  it('links between task, integration and QA documents inside the help pages', async () => {
    renderApp('/docs/tasks', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'Task Manager' });
    const table = screen.getAllByRole('table')[0];
    expect(within(table).getByRole('link', { name: 'Kanban board' })).toHaveAttribute(
      'href',
      '/docs/tasks/kanban',
    );
    expect(within(table).getByRole('link', { name: 'Integrations overview' })).toHaveAttribute(
      'href',
      '/docs/integrations',
    );
  });

  it('maps every relative document link to a help route', () => {
    expect(TASK_DOC_LINKS['dependencies.md']).toBe('/docs/tasks/dependencies');
    expect(TASK_DOC_LINKS['../integrations/trello.md']).toBe('/docs/integrations/trello');
    expect(TASK_DOC_LINKS['../qa-manager/release-readiness.md']).toBe('/docs/qa/readiness');
    expect(INTEGRATION_DOC_LINKS['synchronization-policies.md']).toBe('/docs/integrations/synchronization');
    expect(INTEGRATION_DOC_LINKS['../work/owner-qa-checklist.md']).toBe('/docs/tasks/owner-qa');
    const paths = [...TASK_DOCS, ...INTEGRATION_DOCS].map((d) => d.path);
    expect(new Set(paths).size).toBe(paths.length);
    const labels = [...QA_DOCS, ...TASK_DOCS, ...INTEGRATION_DOCS].map((d) => d.label);
    expect(new Set(labels).size).toBe(labels.length);
  });
});

describe('Remote orchestration documentation', () => {
  it.each(ORCHESTRATOR_DOCS.map((d) => [`/docs/${d.path}`, d.title]))('renders %s', async (path, title) => {
    renderApp(path, { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
  });

  it('lists the orchestration guides on the docs home and in the side navigation', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const section = await screen.findByRole('region', { name: 'Remote orchestration' });
    expect(within(section).getAllByRole('link')).toHaveLength(ORCHESTRATOR_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    expect(within(nav).getByText('Remote orchestration')).toBeInTheDocument();
    await user.click(within(nav).getByRole('link', { name: 'Emergency shutdown' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Emergency shutdown' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/orchestrator\/emergency-shutdown$/);
    expect(
      screen.getByRole('heading', { level: 2, name: 'What happens to running jobs' }),
    ).toBeInTheDocument();
    await user.click(within(nav).getByRole('link', { name: 'Orchestration overview' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Remote orchestration overview' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/orchestrator$/);
  });

  it('links between orchestration documents inside the help pages', async () => {
    renderApp('/docs/orchestrator', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'Remote orchestration overview' });
    const table = screen.getAllByRole('table')[0];
    expect(within(table).getByRole('link', { name: 'Installation' })).toHaveAttribute(
      'href',
      '/docs/orchestrator/installation',
    );
    expect(within(table).getByRole('link', { name: 'Threat model' })).toHaveAttribute(
      'href',
      '/docs/orchestrator/threat-model',
    );
  });

  it('shows the installation commands without ever putting a token on the command line', async () => {
    renderApp('/docs/orchestrator/installation', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'Installing and registering the Orchestrator' });
    expect(screen.getAllByText(/pml-orchestrator register --token-stdin/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/register --token pmle_/)).toBeNull();
  });

  it('registers the OpenCode runtime guide with its lockdown table and verification status', async () => {
    renderApp('/docs/orchestrator/opencode', { auth: createMockAuth() });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'OpenCode runtime (v0.6)' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { level: 2, name: 'Security restrictions (lockdown)' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', {
        level: 3,
        name: 'Not supported by OpenCode (reported, never silently ignored)',
      }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByText(/No real OpenCode run against a real model was performed/).length,
    ).toBeGreaterThan(0);
    expect(ORCHESTRATOR_DOC_LINKS['opencode.md']).toBe('/docs/orchestrator/opencode');
  });

  it('maps orchestration document links to help routes with unique paths and labels', () => {
    expect(ORCHESTRATOR_DOC_LINKS['jobs-and-approvals.md']).toBe('/docs/orchestrator/jobs');
    expect(ORCHESTRATOR_DOC_LINKS['../work/owner-qa-plans.md']).toBe('/docs/tasks/owner-qa-plans');
    expect(ORCHESTRATOR_DOC_LINKS['../qa-manager/regression.md']).toBe('/docs/qa/regression');
    expect(TASK_DOC_LINKS['../orchestrator/overview.md']).toBe('/docs/orchestrator');
    const docs = [...QA_DOCS, ...TASK_DOCS, ...INTEGRATION_DOCS, ...ORCHESTRATOR_DOCS, ...PLATFORM_DOCS];
    const paths = docs.map((d) => d.path);
    expect(new Set(paths).size).toBe(paths.length);
    const labels = docs.map((d) => d.label);
    expect(new Set(labels).size).toBe(labels.length);
  });
});

describe('Operations and releases documentation (v0.5.1)', () => {
  it.each(PLATFORM_DOCS.map((d) => [`/docs/${d.path}`, d.title]))('renders %s', async (path, title) => {
    renderApp(path, { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
  });

  it('lists the operations guides on the docs home and in the side navigation', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const section = await screen.findByRole('region', { name: 'Operations and releases' });
    expect(within(section).getAllByRole('link')).toHaveLength(PLATFORM_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'Owner QA (v0.1–v0.5.1)' }));
    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Consolidated owner QA checklist — v0.1 to v0.5.1',
      }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/operations\/owner-qa-v0\.5\.1$/);
    expect(screen.getByRole('heading', { level: 2, name: 'QA-12 Execution security' })).toBeInTheDocument();
  });

  it('registers the v0.5.1 pilots in their sections', async () => {
    renderApp('/docs/orchestrator/pilot', { auth: createMockAuth() });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Real-world Orchestrator pilot (v0.5.1)' }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Learning Adventure Island/).length).toBeGreaterThan(0);
    expect(
      screen.getByRole('heading', { level: 2, name: 'Rollback and emergency shutdown' }),
    ).toBeInTheDocument();
  });

  it('maps links between the v0.5.1 pages and the other guides', () => {
    expect(PLATFORM_DOC_LINKS['../qa/v0.5.1-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.5.1');
    expect(PLATFORM_DOC_LINKS['../../orchestrator/pilot-v0.5.1.md']).toBe('/docs/orchestrator/pilot');
    expect(PLATFORM_DOC_LINKS['../integrations/trello-pilot-v0.5.1.md']).toBe(
      '/docs/integrations/trello-pilot',
    );
    expect(PLATFORM_DOC_LINKS['ai-context-interfaces.md']).toBe('/docs/architecture/ai-context');
    expect(PLATFORM_DOC_LINKS['adr/0029-v051-owner-decisions.md']).toBe('/docs/architecture/owner-decisions');
    expect(ORCHESTRATOR_DOC_LINKS['../qa/v0.5.1-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.5.1');
    expect(INTEGRATION_DOC_LINKS['../architecture/adr/0029-v051-owner-decisions.md']).toBe(
      '/docs/architecture/owner-decisions',
    );
    expect(TASK_DOC_LINKS['../notifications/email.md']).toBe('/docs/operations/email');
  });
});

describe('Modular infrastructure documentation (v0.5.2)', () => {
  it('registers the v0.5.2 architecture, ADR, operations and owner QA pages', () => {
    const paths = PLATFORM_DOCS.map((d) => d.path);
    for (const path of [
      'architecture/modular-infrastructure',
      'architecture/infrastructure-inventory',
      'architecture/v0.6-v0.7-infrastructure',
      'architecture/adr-0030',
      'architecture/adr-0031',
      'architecture/adr-0032',
      'architecture/adr-0033',
      'architecture/adr-0034',
      'architecture/adr-0035',
      'architecture/adr-0036',
      'operations/csp-enforcement',
      'operations/owner-qa-v0.5.2',
    ]) {
      expect(paths).toContain(path);
    }
  });

  it('renders the owner QA checklist with every item not run', async () => {
    renderApp('/docs/operations/owner-qa-v0.5.2', { auth: createMockAuth() });
    expect(
      await screen.findByRole('heading', {
        level: 2,
        name: 'QA-V052-02 No replacement or deletion in the pml stack',
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Status: Passed/)).toBeNull();
    expect(screen.getAllByText(/Not run/).length).toBeGreaterThan(10);
  });

  it('states plainly that the report-only CSP blocks nothing', async () => {
    renderApp('/docs/operations/csp-enforcement', { auth: createMockAuth() });
    await screen.findByRole('heading', {
      level: 1,
      name: 'Content Security Policy: from report-only to enforcement',
    });
    expect(screen.getAllByText(/Report-only blocks nothing/).length).toBeGreaterThan(0);
  });

  it('maps links between ADRs, architecture pages and the owner QA', () => {
    expect(PLATFORM_DOC_LINKS['0033-deployment-strategy.md']).toBe('/docs/architecture/adr-0033');
    expect(PLATFORM_DOC_LINKS['../infrastructure-inventory.md']).toBe(
      '/docs/architecture/infrastructure-inventory',
    );
    expect(PLATFORM_DOC_LINKS['adr/0036-ai-infrastructure-foundation.md']).toBe(
      '/docs/architecture/adr-0036',
    );
    expect(PLATFORM_DOC_LINKS['../../qa/v0.5.2-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.5.2');
    expect(PLATFORM_DOC_LINKS['../operations/csp-enforcement.md']).toBe('/docs/operations/csp-enforcement');
    expect(PLATFORM_DOC_LINKS['v0.5.1-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.5.1');
  });
});

describe('AI documentation (v0.6)', () => {
  it.each(AI_DOCS.map((d) => [`/docs/${d.path}`, d.title]))('renders %s', async (path, title) => {
    renderApp(path, { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
  });

  it('lists the AI guides on the docs home and in the side navigation, with unique paths and labels', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const section = await screen.findByRole('region', { name: 'AI' });
    expect(within(section).getAllByRole('link')).toHaveLength(AI_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'AI recommendations' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'AI Recommendation Center' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { level: 2, name: 'Executor support matrix (v0.6)' }),
    ).toBeInTheDocument();
    const docs = [
      ...QA_DOCS,
      ...TASK_DOCS,
      ...INTEGRATION_DOCS,
      ...ORCHESTRATOR_DOCS,
      ...PLATFORM_DOCS,
      ...AI_DOCS,
    ];
    expect(new Set(docs.map((d) => d.path)).size).toBe(docs.length);
    expect(new Set(docs.map((d) => d.label)).size).toBe(docs.length);
  });

  it('maps links between the AI guides', () => {
    expect(AI_DOC_LINKS['operating-modes.md']).toBe('/docs/ai/operating-modes');
    expect(AI_DOC_LINKS['recommendations.md']).toBe('/docs/ai/recommendations');
    expect(AI_DOC_LINKS['command-center.md']).toBe('/docs/ai/command-center');
    expect(AI_DOC_LINKS['../orchestrator/overview.md']).toBe('/docs/orchestrator');
  });

  it('registers every AI guide, the AI Engine contract, ADR-0037 and the v0.6 owner QA', () => {
    const aiFiles = AI_DOCS.map((d) => d.file);
    for (const file of [
      'ai/README.md',
      'ai/providers.md',
      'ai/credentials.md',
      'ai/routing.md',
      'ai/budgets.md',
      'ai/context-and-knowledge.md',
      'ai/security.md',
      'ai/evaluation.md',
      'ai/operations.md',
      'ai/command-center.md',
      'ai/recommendations.md',
      'ai/operating-modes.md',
      'ai/agent-coordination.md',
      'ai/project-manager.md',
      'ai/qa-manager.md',
      'ai/qa-test-generation.md',
      'ai/qa-visual.md',
      'ai/qa-analysis.md',
      'ai/code-review.md',
      'ai/code-review-findings.md',
      'ai/code-review-workflows.md',
      'ai/release-readiness.md',
      'ai/production-defaults.md',
      'ai/privacy.md',
      'ai/pilot.md',
    ]) {
      expect(aiFiles).toContain(file);
    }
    const paths = PLATFORM_DOCS.map((d) => d.path);
    for (const path of [
      'architecture/ai-engine-contract',
      'architecture/adr-0037',
      'operations/owner-qa-v0.6',
    ]) {
      expect(paths).toContain(path);
    }
    expect(AI_DOC_LINKS['README.md']).toBe('/docs/ai/overview');
    expect(AI_DOC_LINKS['../qa/v0.6-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.6');
    expect(AI_DOC_LINKS['../architecture/ai-engine-contract.md']).toBe(
      '/docs/architecture/ai-engine-contract',
    );
    expect(PLATFORM_DOC_LINKS['../ai/pilot.md']).toBe('/docs/ai/pilot');
    expect(PLATFORM_DOC_LINKS['../../ai/privacy.md']).toBe('/docs/ai/privacy');
    expect(PLATFORM_DOC_LINKS['0037-ai-engine-architecture-and-safety-model.md']).toBe(
      '/docs/architecture/adr-0037',
    );
    expect(ORCHESTRATOR_DOC_LINKS['../qa/v0.6-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.6');
  });

  it('renders the v0.6 owner QA with every item not run and the real-provider cases marked', async () => {
    renderApp('/docs/operations/owner-qa-v0.6', { auth: createMockAuth() });
    expect(
      await screen.findByRole('heading', { level: 2, name: 'QA-V06-13 Native OpenCode Runtime' }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Status: Passed/)).toBeNull();
    expect(screen.getAllByText(/Not run/).length).toBeGreaterThan(20);
    expect(screen.getAllByText(/Requires a real provider \(paid\)/).length).toBeGreaterThan(1);
  });

  it('registers the v0.7 owner QA and ADR-0038 and links them from the AI guides and readiness', () => {
    const paths = PLATFORM_DOCS.map((d) => d.path);
    expect(paths).toContain('operations/owner-qa-v0.7');
    expect(paths).toContain('architecture/adr-0038');
    expect(AI_DOC_LINKS['../qa/v0.7-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.7');
    expect(PLATFORM_DOC_LINKS['../qa/v0.7-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.7');
    expect(PLATFORM_DOC_LINKS['v0.6-owner-qa.md']).toBe('/docs/operations/owner-qa-v0.6');
    expect(PLATFORM_DOC_LINKS['0038-ai-qa-and-code-review-safety-model.md']).toBe(
      '/docs/architecture/adr-0038',
    );
  });

  it('renders the v0.7 owner QA with every item not run and only the paid case marked', async () => {
    renderApp('/docs/operations/owner-qa-v0.7', { auth: createMockAuth() });
    expect(
      await screen.findByRole('heading', { level: 2, name: 'QA-V07-12 AI Evaluation and Safety' }),
    ).toBeInTheDocument();
    for (let n = 1; n <= 12; n += 1) {
      const id = `QA-V07-${String(n).padStart(2, '0')}`;
      expect(screen.getByRole('heading', { level: 2, name: new RegExp(`^${id} `) })).toBeInTheDocument();
    }
    expect(screen.queryByText(/Status: Passed/)).toBeNull();
    expect(screen.getAllByText(/Not run/).length).toBeGreaterThan(20);
    expect(screen.getAllByText(/Requires a real provider \(paid\): owner authorization/)).toHaveLength(1);
  });

  it('states that no real provider request was made during development', async () => {
    renderApp('/docs/ai/pilot', { auth: createMockAuth() });
    await screen.findByRole('heading', {
      level: 1,
      name: 'Controlled real-world AI pilot (v0.6 and v0.7)',
    });
    expect(
      screen.getAllByText(/No real-provider request was made during development/).length,
    ).toBeGreaterThan(0);
  });

  it('states that AI never executes anything and that prompts are data', async () => {
    renderApp('/docs/ai/agent-coordination', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'AI agent coordination' });
    expect(screen.getAllByText(/never executed by the platform/).length).toBeGreaterThan(0);
  });
});
