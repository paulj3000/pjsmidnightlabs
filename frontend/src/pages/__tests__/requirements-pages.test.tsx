import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeWorkApi, reqFx } from '../../test/workFixtures';

const XSS = '<img src=x onerror="alert(1)">';
const DETAIL = `/requirements/${reqFx.REQ_ID}?project=${PROJECT_ID}`;

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

function detailWork(overrides = {}) {
  return fakeWorkApi({
    getRequirement: vi.fn().mockResolvedValue(reqFx.detail()),
    getRequirementTrace: vi.fn().mockResolvedValue(reqFx.trace()),
    listRequirementVersions: vi
      .fn()
      .mockResolvedValue([
        reqFx.version({ version: 1 }),
        reqFx.version({ version: 2, title: 'Players can save' }),
      ]),
    ...overrides,
  });
}

describe('Requirements list', () => {
  it('lists requirements and passes filters to the API', async () => {
    const user = userEvent.setup();
    const listRequirements = vi.fn().mockResolvedValue(reqFx.page([reqFx.requirement()]));
    renderApp(`/requirements?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work: fakeWorkApi({ listRequirements }) }),
    });
    expect(await screen.findAllByTestId('requirement-row')).toHaveLength(1);
    expect(screen.getByText('REQ-3')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Filter by status'), 'approved');
    await user.selectOptions(screen.getByLabelText('Filter by type'), 'security');
    await user.selectOptions(screen.getByLabelText('Filter by priority'), 'critical');
    await waitFor(() =>
      expect(listRequirements).toHaveBeenLastCalledWith(
        PROJECT_ID,
        expect.objectContaining({ status: 'approved', type: 'security', priority: 'critical' }),
        expect.anything(),
      ),
    );
  });

  it('renders requirement text as plain text', async () => {
    renderApp(`/requirements?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          listRequirements: vi.fn().mockResolvedValue(reqFx.page([reqFx.requirement({ title: XSS })])),
        }),
      }),
    });
    expect(await screen.findByText(XSS)).toBeInTheDocument();
    expect(document.querySelector('img[src="x"]')).toBeNull();
  });
});

describe('Requirement form', () => {
  it('creates a requirement with acceptance criteria', async () => {
    const user = userEvent.setup();
    const createRequirement = vi.fn().mockResolvedValue(reqFx.requirement());
    renderApp(`/requirements/new?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          createRequirement,
          getRequirement: vi.fn().mockResolvedValue(reqFx.detail()),
          getRequirementTrace: vi.fn().mockResolvedValue(reqFx.trace()),
          listRequirementVersions: vi.fn().mockResolvedValue([]),
        }),
      }),
    });
    await user.type(await screen.findByLabelText('Title'), 'Accessible menus');
    await user.selectOptions(screen.getByLabelText('Type'), 'accessibility');
    await user.click(screen.getByRole('button', { name: 'Add acceptance criterion' }));
    await user.type(screen.getByLabelText('Acceptance criterion 1'), 'Keyboard reachable');
    await user.click(screen.getByRole('button', { name: 'Create requirement' }));
    await waitFor(() =>
      expect(createRequirement).toHaveBeenCalledWith(
        PROJECT_ID,
        expect.objectContaining({
          title: 'Accessible menus',
          type: 'accessibility',
          acceptance_criteria: [{ text: 'Keyboard reachable' }],
        }),
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/requirements/${reqFx.REQ_ID}`),
    );
  });

  it('sends expected_version on edit and explains a 409 version conflict', async () => {
    const user = userEvent.setup();
    const updateRequirement = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'Version conflict'));
    renderApp(`/requirements/${reqFx.REQ_ID}/edit?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({ getRequirement: vi.fn().mockResolvedValue(reqFx.detail()), updateRequirement }),
      }),
    });
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, 'Players can save and resume');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(updateRequirement).toHaveBeenCalledWith(
        PROJECT_ID,
        reqFx.REQ_ID,
        expect.objectContaining({
          title: 'Players can save and resume',
          expected_version: 2,
          acceptance_criteria: [{ id: 'ac1', text: 'Progress survives a reload' }],
        }),
      ),
    );
    expect(await screen.findByText(/Someone else changed this/)).toBeInTheDocument();
  });
});

describe('Requirement detail', () => {
  it('shows fields as text, linked tasks and unavailable transitions with reasons', async () => {
    renderApp(DETAIL, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: detailWork({ getRequirement: vi.fn().mockResolvedValue(reqFx.detail({ description: XSS })) }),
      }),
    });
    expect(await screen.findByRole('heading', { name: 'Players can save progress' })).toBeInTheDocument();
    expect(screen.getByText(XSS)).toBeInTheDocument();
    expect(document.querySelector('img[src="x"]')).toBeNull();
    const tasks = screen.getByRole('list', { name: 'Linked tasks' });
    expect(within(tasks).getByRole('link', { name: /TASK-12/ })).toHaveAttribute(
      'href',
      `/tasks/${reqFx.TASK_ID}?project=${PROJECT_ID}`,
    );
    expect(screen.getByRole('list', { name: 'Unavailable transitions' })).toHaveTextContent(
      'Linked tasks are not verified yet',
    );
  });

  it('requires a reason to reject and sends it with the transition', async () => {
    const user = userEvent.setup();
    const transitionRequirement = vi
      .fn()
      .mockResolvedValue(reqFx.detail({ status: 'rejected', allowed_transitions: [] }));
    renderApp(DETAIL, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work: detailWork({ transitionRequirement }) }),
    });
    await user.selectOptions(await screen.findByLabelText('New status'), 'rejected');
    await user.click(screen.getByRole('button', { name: 'Change status' }));
    expect(await screen.findByText('Please give a reason for this status change.')).toBeInTheDocument();
    expect(transitionRequirement).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText('Reason (required)'), 'Out of scope');
    await user.click(screen.getByRole('button', { name: 'Change status' }));
    await waitFor(() =>
      expect(transitionRequirement).toHaveBeenCalledWith(PROJECT_ID, reqFx.REQ_ID, {
        to: 'rejected',
        reason: 'Out of scope',
        expected_version: 2,
      }),
    );
  });

  it('views a version and diffs two versions field by field', async () => {
    const user = userEvent.setup();
    const v1 = reqFx.version({ version: 1, title: 'Save progress', priority: 'medium' });
    const v2 = reqFx.version({
      version: 2,
      title: 'Players can save progress',
      priority: 'high',
      acceptance_criteria: [
        { id: 'ac1', text: 'Progress survives a reload' },
        { id: 'ac2', text: XSS },
      ],
    });
    const getRequirementVersion = vi
      .fn()
      .mockImplementation((_p: string, _r: string, n: number) => Promise.resolve(n === 1 ? v1 : v2));
    renderApp(DETAIL, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: detailWork({
          listRequirementVersions: vi.fn().mockResolvedValue([v1, v2]),
          getRequirementVersion,
        }),
      }),
    });
    await user.click(await screen.findByRole('button', { name: 'View version 1' }));
    expect(await screen.findByTestId('version-view')).toHaveTextContent('Save progress');

    await user.click(screen.getByRole('button', { name: 'Compare' }));
    const table = await screen.findByRole('table', { name: 'Changes from version 1 to 2' });
    const rows = within(table).getAllByTestId('diff-row');
    const changed = rows
      .filter((r) => r.dataset.changed === 'true')
      .map((r) => r.querySelector('th')?.textContent);
    expect(changed).toEqual([
      expect.stringContaining('Title'),
      expect.stringContaining('Priority'),
      expect.stringContaining('Acceptance criteria'),
    ]);
    expect(within(table).getByText(/2\. <img src=x/)).toBeInTheDocument();
    expect(document.querySelector('img[src="x"]')).toBeNull();
  });

  it('renders the traceability chain with verdict and explanation', async () => {
    renderApp(DETAIL, { auth: await signedInMockAuth(), api: fakeApi({ work: detailWork() }) });
    const chain = await screen.findByRole('list', { name: 'Chain for TASK-12' });
    expect(chain).toHaveTextContent('acme/game#4 (merged)');
    expect(chain).toHaveTextContent('10 passed, 0 failed');
    expect(chain).toHaveTextContent('0 passed, 0 failed, 2 not run');
    expect(chain).toHaveTextContent('Not verified');
    expect(screen.getByTitle('Traceability verdict')).toHaveTextContent('In progress');
    expect(screen.getByRole('list', { name: 'How the verdict was determined' })).toHaveTextContent(
      'a merged pull request alone does not verify',
    );
  });
});

describe('Traceability matrix', () => {
  it('renders one row per requirement with its verdict', async () => {
    const getTraceability = vi.fn().mockResolvedValue([
      reqFx.trace(),
      reqFx.trace({
        requirement: {
          ...reqFx.trace().requirement,
          requirement_id: 'req_2',
          key: 'REQ-4',
          title: 'Fast loads',
        },
        tasks: [],
        verdict: 'not_started',
        explanation: ['No linked tasks.'],
      }),
      reqFx.trace({
        requirement: { ...reqFx.trace().requirement, requirement_id: 'req_3', key: 'REQ-5', title: XSS },
        verdict: 'failing',
        explanation: ['Latest QA result of a linked test case failed.'],
      }),
    ]);
    renderApp(`/requirements/traceability?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work: fakeWorkApi({ getTraceability }) }),
    });
    const rows = await screen.findAllByTestId('trace-row');
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByTitle('Traceability verdict')).toHaveTextContent('In progress');
    expect(rows[0]).toHaveTextContent('1/1 merged');
    expect(within(rows[1]).getByTitle('Traceability verdict')).toHaveTextContent('Not started');
    expect(within(rows[2]).getByTitle('Traceability verdict')).toHaveTextContent('Failing');
    expect(within(rows[2]).getByText(XSS)).toBeInTheDocument();
    expect(document.querySelector('img[src="x"]')).toBeNull();
  });
});
