import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { QaApi } from '../../services/qaApi';
import { AGENT_ID, PROJECT_ID, sampleProject } from '../../test/platformFixtures';
import {
  CASE_ID,
  PLAN_ID,
  emptyCounts,
  emptyQaOverview,
  fakeQaApi,
  qaPage,
  sampleAgentQaSummary,
  sampleProjectQaSummary,
  sampleQaOverview,
  sampleQaSettings,
  sampleRun,
  sampleTestCase,
  sampleTestCaseVersion,
  sampleTestPlan,
  sampleTestPlanDetail,
} from '../../test/qaFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const OTHER_PROJECT = 'prj_ffffffffffffffffffffffffffffffff';

function apiWith(qa: Partial<QaApi>, extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({ qa: fakeQaApi(qa), ...extra });
}

const twoProjects = () =>
  vi.fn().mockResolvedValue({
    data: {
      items: [sampleProject(), sampleProject({ project_id: OTHER_PROJECT, name: 'Second project' })],
      statuses: [],
    },
    pagination: { limit: 100, next_cursor: null },
  });

beforeEach(() => window.localStorage.clear());

describe('QA navigation and project picker', () => {
  it('adds a QA entry to the main navigation that opens the overview', async () => {
    const user = userEvent.setup();
    const api = apiWith({ getOverview: vi.fn().mockResolvedValue(sampleQaOverview()) });
    renderApp('/dashboard', { auth: await signedInMockAuth(), api });
    const nav = await screen.findByRole('navigation', { name: 'Dashboard' });
    await user.click(within(nav).getByRole('link', { name: /^\W*QA$/ }));
    expect(await screen.findByRole('heading', { level: 1, name: 'QA Overview' })).toBeInTheDocument();
    const sections = screen.getByRole('navigation', { name: 'QA sections' });
    for (const label of [
      'Overview',
      'Test Plans',
      'Test Cases',
      'Test Runs',
      'Automated Tests',
      'Defects',
      'Regression',
      'Release Readiness',
      'Settings',
    ]) {
      expect(within(sections).getByRole('link', { name: label })).toBeInTheDocument();
    }
  });

  it('keeps the selected project in ?project= across QA sections', async () => {
    const user = userEvent.setup();
    const listPlans = vi.fn().mockResolvedValue(qaPage([]));
    const api = apiWith(
      { getOverview: vi.fn().mockResolvedValue(sampleQaOverview()), listPlans },
      { listProjects: twoProjects() },
    );
    renderApp('/qa', { auth: await signedInMockAuth(), api });
    const picker = await screen.findByRole('combobox', { name: 'Project' });
    await user.selectOptions(picker, OTHER_PROJECT);
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`project=${OTHER_PROJECT}`));
    await waitFor(() =>
      expect(api.qa.getOverview).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_id: OTHER_PROJECT }),
        expect.anything(),
      ),
    );
    const sections = screen.getByRole('navigation', { name: 'QA sections' });
    await user.click(within(sections).getByRole('link', { name: 'Test Plans' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Test Plans' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(`/qa/plans?project=${OTHER_PROJECT}`);
    await waitFor(() =>
      expect(listPlans).toHaveBeenCalledWith(OTHER_PROJECT, expect.anything(), expect.anything()),
    );
  });

  it('shows an empty state linking to Projects when the account has no projects', async () => {
    const api = apiWith(
      {},
      {
        listProjects: vi.fn().mockResolvedValue({
          data: { items: [], statuses: [] },
          pagination: { limit: 100, next_cursor: null },
        }),
      },
    );
    renderApp('/qa/plans', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('No projects yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Create a project' })).toHaveAttribute('href', '/projects');
  });
});

describe('QA overview', () => {
  it('shows "—" and "No executions yet" instead of 0% when nothing ran', async () => {
    const api = apiWith({ getOverview: vi.fn().mockResolvedValue(emptyQaOverview()) });
    renderApp(`/qa?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const latest = await screen.findByRole('region', { name: 'Latest applicable results' });
    expect(within(latest).getByTestId('pass-rate')).toHaveTextContent('—');
    expect(within(latest).getByText('No executions yet')).toBeInTheDocument();
    const historical = screen.getByRole('region', { name: 'Historical results (window)' });
    expect(within(historical).getByTestId('pass-rate')).toHaveTextContent('—');
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  it('separates latest and historical results and keeps filters in the URL', async () => {
    const user = userEvent.setup();
    const getOverview = vi.fn().mockResolvedValue(sampleQaOverview());
    renderApp(`/qa?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: apiWith({ getOverview }) });
    const latest = await screen.findByRole('region', { name: 'Latest applicable results' });
    expect(within(latest).getByTestId('pass-rate')).toHaveTextContent('72.7%');
    const historical = screen.getByRole('region', { name: 'Historical results (window)' });
    expect(within(historical).getByTestId('pass-rate')).toHaveTextContent('80%');

    await user.selectOptions(screen.getByRole('combobox', { name: 'Environment' }), 'staging');
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('environment=staging'));
    await waitFor(() =>
      expect(getOverview).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_id: PROJECT_ID, environment: 'staging' }),
        expect.anything(),
      ),
    );
    await user.click(screen.getByRole('button', { name: 'All projects' }));
    await waitFor(() =>
      expect(getOverview).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_id: undefined, environment: 'staging' }),
        expect.anything(),
      ),
    );
    expect(screen.getByTestId('location')).toHaveTextContent('scope=all');
  });
});

describe('Test plans', () => {
  it('creates a plan with all fields and opens it', async () => {
    const user = userEvent.setup();
    const createPlan = vi.fn().mockResolvedValue(sampleTestPlan());
    const api = apiWith({
      listPlans: vi
        .fn()
        .mockResolvedValue(qaPage([sampleTestPlan({ progress: { ...emptyCounts(3), run_count: 0 } })])),
      createPlan,
      getPlan: vi.fn().mockResolvedValue(sampleTestPlanDetail()),
      listRuns: vi.fn().mockResolvedValue(qaPage([])),
    });
    renderApp(`/qa/plans?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const row = await screen.findByTestId('plan-row');
    expect(within(row).getByText(/Pass rate —/)).toBeInTheDocument();
    expect(within(row).getByText(/no executions yet/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'New test plan' }));
    const form = screen.getByRole('form', { name: 'Create plan' });
    await user.type(within(form).getByLabelText('Name'), 'Checkout regression');
    await user.selectOptions(within(form).getByLabelText('Priority'), 'critical');
    await user.type(within(form).getByLabelText('Assigned testers'), `qa@example.com, ${AGENT_ID}`);
    await user.selectOptions(within(form).getByLabelText('Environment'), 'staging');
    await user.type(within(form).getByLabelText('Repository'), 'acme/app');
    await user.type(within(form).getByLabelText('Metadata'), 'team=web');
    await user.click(within(form).getByRole('button', { name: 'Create plan' }));
    await waitFor(() =>
      expect(createPlan).toHaveBeenCalledWith(
        PROJECT_ID,
        expect.objectContaining({
          name: 'Checkout regression',
          priority: 'critical',
          assigned_testers: ['qa@example.com', AGENT_ID],
          environment: 'staging',
          repository: 'acme/app',
          metadata: { team: 'web' },
          status: 'draft',
        }),
      ),
    );
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/qa/plans/${PLAN_ID}`));
  });

  it('edits a plan and explains a version conflict', async () => {
    const user = userEvent.setup();
    const updatePlan = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'The plan was changed by someone else.'));
    const api = apiWith({
      getPlan: vi.fn().mockResolvedValue(sampleTestPlanDetail()),
      listRuns: vi.fn().mockResolvedValue(qaPage([sampleRun()])),
      updatePlan,
    });
    renderApp(`/qa/plans/${PLAN_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { level: 1, name: 'Release 1.4 smoke' })).toBeInTheDocument();
    expect(await screen.findByText('Staging pass 1')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit plan' }));
    const form = screen.getByRole('form', { name: 'Save plan' });
    const name = within(form).getByLabelText('Name');
    await user.clear(name);
    await user.type(name, 'Renamed');
    await user.click(within(form).getByRole('button', { name: 'Save plan' }));
    await waitFor(() =>
      expect(updatePlan).toHaveBeenCalledWith(
        PROJECT_ID,
        PLAN_ID,
        expect.objectContaining({ name: 'Renamed', expected_version: 3 }),
      ),
    );
    expect(await screen.findByText(/changed by someone else since you loaded it/)).toBeInTheDocument();
  });

  it('duplicates a plan and navigates to the copy; start-run links to the runs page', async () => {
    const user = userEvent.setup();
    const copyId = 'pln_ffffffffffffffffffffffffffffffff';
    const duplicatePlan = vi.fn().mockResolvedValue(sampleTestPlan({ plan_id: copyId, name: 'Copy' }));
    const getPlan = vi
      .fn()
      .mockImplementation((_p: string, id: string) =>
        Promise.resolve(sampleTestPlanDetail(id === copyId ? { plan_id: copyId, name: 'Copy' } : {})),
      );
    const api = apiWith({ getPlan, duplicatePlan, listRuns: vi.fn().mockResolvedValue(qaPage([])) });
    renderApp(`/qa/plans/${PLAN_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const start = await screen.findByRole('link', { name: 'Start a test run' });
    expect(start).toHaveAttribute('href', `/qa/runs?project=${PROJECT_ID}&new=1&plan_id=${PLAN_ID}`);
    await user.click(screen.getByRole('button', { name: 'Duplicate' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/qa/plans/${copyId}`));
    expect(await screen.findByRole('heading', { level: 1, name: 'Copy' })).toBeInTheDocument();
  });

  it('adds, reorders, pins and removes plan cases', async () => {
    const user = userEvent.setup();
    const second = sampleTestCase({
      case_id: 'cas_ffffffffffffffffffffffffffffffff',
      title: 'User can sign out',
    });
    const setPlanCases = vi.fn().mockResolvedValue(sampleTestPlanDetail());
    const api = apiWith({
      getPlan: vi.fn().mockResolvedValue(sampleTestPlanDetail()),
      listRuns: vi.fn().mockResolvedValue(qaPage([])),
      listCases: vi.fn().mockResolvedValue(qaPage([second])),
      setPlanCases,
    });
    renderApp(`/qa/plans/${PLAN_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Manage cases' }));
    await user.type(screen.getByRole('searchbox', { name: 'Search test cases to add' }), 'sign out');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await user.click(await screen.findByRole('button', { name: 'Add User can sign out' }));
    await user.click(screen.getByRole('button', { name: 'Move User can sign out up' }));
    await user.type(screen.getByRole('spinbutton', { name: 'Pinned version for User can sign in' }), '1');
    await user.click(screen.getByRole('button', { name: 'Save cases' }));
    await waitFor(() =>
      expect(setPlanCases).toHaveBeenCalledWith(PROJECT_ID, PLAN_ID, {
        case_ids: [second.case_id, CASE_ID],
        pinned_versions: { [CASE_ID]: 1 },
        expected_version: 3,
      }),
    );
  });
});

describe('Test cases', () => {
  it('creates a case with ordered steps', async () => {
    const user = userEvent.setup();
    const createCase = vi.fn().mockResolvedValue(sampleTestCase());
    const api = apiWith({
      listCases: vi.fn().mockResolvedValue(qaPage([])),
      createCase,
      getCase: vi.fn().mockResolvedValue(sampleTestCase()),
      listCaseVersions: vi.fn().mockResolvedValue([sampleTestCaseVersion()]),
    });
    renderApp(`/qa/cases?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('No test cases yet')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'New test case' }));
    const form = screen.getByRole('form', { name: 'Create test case' });
    await user.type(within(form).getByLabelText('Title'), 'Checkout works');
    await user.selectOptions(within(form).getByLabelText('Test type'), 'end_to_end');
    await user.type(within(form).getByLabelText('Step 1 instruction'), 'Add to cart');
    await user.type(within(form).getByLabelText('Step 1 expected result'), 'Cart shows 1');
    await user.click(within(form).getByRole('button', { name: 'Add step' }));
    await user.type(within(form).getByLabelText('Step 2 instruction'), 'Pay');
    await user.click(within(form).getByRole('button', { name: 'Add step' }));
    await user.type(within(form).getByLabelText('Step 3 instruction'), 'Open orders');
    await user.click(within(form).getByRole('button', { name: 'Move step 3 up' }));
    await user.click(within(form).getByRole('button', { name: 'Remove step 1' }));
    await user.type(within(form).getByLabelText('Tags'), 'checkout, smoke');
    await user.click(within(form).getByRole('button', { name: 'Create test case' }));
    await waitFor(() =>
      expect(createCase).toHaveBeenCalledWith(
        PROJECT_ID,
        expect.objectContaining({
          title: 'Checkout works',
          test_type: 'end_to_end',
          steps: [{ instruction: 'Open orders' }, { instruction: 'Pay' }],
          tags: ['checkout', 'smoke'],
        }),
      ),
    );
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/qa/cases/${CASE_ID}`));
  });

  it('shows per-row import errors', async () => {
    const user = userEvent.setup();
    const importCases = vi.fn().mockResolvedValue({
      created: 1,
      updated: 0,
      skipped: 1,
      errors: [{ row: 2, field: 'priority', issue: 'must be one of: critical, high, medium, low' }],
      case_ids: [CASE_ID],
    });
    const api = apiWith({ listCases: vi.fn().mockResolvedValue(qaPage([sampleTestCase()])), importCases });
    renderApp(`/qa/cases?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await screen.findAllByText('User can sign in');
    await user.click(screen.getByRole('button', { name: 'Import' }));
    await user.selectOptions(screen.getByLabelText('Format'), 'csv');
    await user.type(screen.getByLabelText('Or paste content'), 'title,priority\nA,high\nB,urgent');
    await user.click(screen.getAllByRole('button', { name: 'Import' }).at(-1)!);
    await waitFor(() =>
      expect(importCases).toHaveBeenCalledWith(PROJECT_ID, {
        format: 'csv',
        content: 'title,priority\nA,high\nB,urgent',
      }),
    );
    const result = await screen.findByTestId('import-result');
    expect(within(result).getByText(/1 created, 0 updated, 1 skipped, 1 error/)).toBeInTheDocument();
    const table = within(result).getByRole('table', { name: 'Import errors' });
    expect(within(table).getByText('priority')).toBeInTheDocument();
    expect(within(table).getByText('must be one of: critical, high, medium, low')).toBeInTheDocument();
  });

  it('exports cases as a downloaded file named by the API', async () => {
    const user = userEvent.setup();
    const exportCases = vi
      .fn()
      .mockResolvedValue({ format: 'csv', filename: 'cases-2026.csv', content: 'title\nA', count: 1 });
    const createObjectURL = vi.fn().mockReturnValue('blob:cases');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    let downloaded = '';
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloaded = this.download;
    });
    const api = apiWith({ listCases: vi.fn().mockResolvedValue(qaPage([])), exportCases });
    renderApp(`/qa/cases?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Export CSV' }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(exportCases).toHaveBeenCalledWith(PROJECT_ID, 'csv');
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(downloaded).toBe('cases-2026.csv');
    click.mockRestore();
  });

  it('edits a case with a change note and shows the version history', async () => {
    const user = userEvent.setup();
    const updateCase = vi.fn().mockResolvedValue(sampleTestCase({ current_version: 3, version: 3 }));
    const getCaseVersion = vi
      .fn()
      .mockResolvedValue(sampleTestCaseVersion({ version: 1, title: 'Old title' }));
    const api = apiWith({
      getCase: vi.fn().mockResolvedValue(sampleTestCase()),
      listCaseVersions: vi
        .fn()
        .mockResolvedValue([
          sampleTestCaseVersion({ version: 1, change_note: undefined }),
          sampleTestCaseVersion(),
        ]),
      getCaseVersion,
      updateCase,
    });
    renderApp(`/qa/cases/${CASE_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { level: 1, name: 'User can sign in' })).toBeInTheDocument();
    expect(screen.getByText('Open the login page')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'View version 1' }));
    expect(await screen.findByTestId('version-view')).toHaveTextContent('v1: Old title');

    await user.click(screen.getByRole('button', { name: 'Edit test case' }));
    const form = screen.getByRole('form', { name: 'Save new version' });
    await user.type(within(form).getByLabelText('Change note'), 'Clarify');
    await user.click(within(form).getByRole('button', { name: 'Save new version' }));
    await waitFor(() =>
      expect(updateCase).toHaveBeenCalledWith(
        PROJECT_ID,
        CASE_ID,
        expect.objectContaining({ change_note: 'Clarify', expected_version: 2 }),
      ),
    );
    expect(await screen.findByText('Saved. Current version is v3.')).toBeInTheDocument();
  });

  it('renders submitted text as text, never as HTML', async () => {
    const api = apiWith({
      getCase: vi.fn().mockResolvedValue(sampleTestCase({ description: '<img src=x onerror=alert(1)>' })),
      listCaseVersions: vi.fn().mockResolvedValue([]),
    });
    const { container } = renderApp(`/qa/cases/${CASE_ID}?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api,
    });
    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(container.querySelector('img[src="x"]')).toBeNull();
  });
});

describe('QA settings', () => {
  it('saves policy, retention and gates with the expected version', async () => {
    const user = userEvent.setup();
    const updateSettings = vi.fn().mockResolvedValue(sampleQaSettings({ version: 3 }));
    const api = apiWith({ getSettings: vi.fn().mockResolvedValue(sampleQaSettings()), updateSettings });
    renderApp(`/qa/settings?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const toggle = await screen.findByRole('checkbox', { name: /Require verification before closing/ });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    const retention = screen.getByLabelText('Evidence retention (days)');
    await user.clear(retention);
    await user.type(retention, '30');
    await user.click(screen.getByRole('button', { name: 'Add gate' }));
    await user.selectOptions(screen.getByLabelText('Gate 2 type'), 'defect_threshold');
    await user.type(screen.getByLabelText('Max open critical defects'), '0');
    await user.type(screen.getByLabelText('Max open high defects'), '2');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() =>
      expect(updateSettings).toHaveBeenCalledWith(PROJECT_ID, {
        require_verification_to_close: false,
        evidence_retention_days: 30,
        default_gates: [
          {
            gate_id: 'gat_manual',
            type: 'manual_plans',
            label: 'Manual plans pass',
            required: true,
            config: { plan_ids: [PLAN_ID] },
          },
          {
            gate_id: '',
            type: 'defect_threshold',
            label: 'Defect threshold',
            required: true,
            config: { max_critical: 0, max_high: 2 },
          },
        ],
        expected_version: 2,
      }),
    );
    expect(await screen.findByText('QA settings saved.')).toBeInTheDocument();
  });

  it('explains a conflict and offers to reload', async () => {
    const user = userEvent.setup();
    const getSettings = vi.fn().mockResolvedValue(sampleQaSettings());
    const api = apiWith({
      getSettings,
      updateSettings: vi.fn().mockRejectedValue(new ApiError(409, 'version_conflict', 'changed')),
    });
    renderApp(`/qa/settings?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Save settings' }));
    expect(await screen.findByText(/changed by someone else/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reload latest' }));
    await waitFor(() => expect(getSettings).toHaveBeenCalledTimes(2));
  });
});

describe('Project QA tab and agent QA section', () => {
  it('shows the project QA summary with links into the QA Manager', async () => {
    const api = apiWith({ getProjectSummary: vi.fn().mockResolvedValue(sampleProjectQaSummary()) });
    renderApp(`/projects/${PROJECT_ID}/qa`, { auth: await signedInMockAuth(), api });
    const plans = await screen.findByRole('region', { name: 'Test plans' });
    expect(within(plans).getByRole('link', { name: 'Release 1.4 smoke' })).toHaveAttribute(
      'href',
      `/qa/plans/${PLAN_ID}?project=${PROJECT_ID}`,
    );
    expect(screen.getByRole('region', { name: 'Open defects' })).toHaveTextContent(
      'DEF-1 Login button does nothing',
    );
    expect(screen.getByRole('region', { name: 'Latest automated results' })).toHaveTextContent(
      'backend-unit',
    );
    expect(screen.getByRole('region', { name: 'Release readiness' })).toHaveTextContent('Release 1.4');
    expect(
      within(screen.getByRole('navigation', { name: 'Project sections' })).getByRole('link', { name: 'QA' }),
    ).toHaveAttribute('href', `/projects/${PROJECT_ID}/qa`);
  });

  it('shows QA assignments on the agent page with the informational note', async () => {
    const api = apiWith({ getAgentSummary: vi.fn().mockResolvedValue(sampleAgentQaSummary()) });
    renderApp(`/agents/${AGENT_ID}`, { auth: await signedInMockAuth(), api });
    const section = await screen.findByTestId('agent-qa');
    expect(within(section).getByText(/nothing is dispatched to the agent/)).toBeInTheDocument();
    expect(
      await within(section).findByRole('link', { name: 'DEF-1 Login button does nothing' }),
    ).toBeInTheDocument();
    expect(within(section).getByRole('link', { name: 'Release 1.4 smoke' })).toBeInTheDocument();
  });

  it('keeps the agent page working when QA data fails to load', async () => {
    renderApp(`/agents/${AGENT_ID}`, { auth: await signedInMockAuth(), api: fakeApi() });
    const section = await screen.findByTestId('agent-qa');
    expect(await within(section).findByText(/QA information could not be loaded/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  });
});
