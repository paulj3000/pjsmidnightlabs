import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { QaApi } from '../../services/qaApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import {
  CASE_ID,
  COMMIT_SHA,
  DEFECT_ID,
  PLAN_ID,
  RUN_ID,
  fakeQaApi,
  qaPage,
  sampleDefect,
  sampleExecution,
  sampleExecutionSummary,
  sampleRun,
  sampleRunDetail,
  sampleTestPlan,
  sampleTestPlanDetail,
} from '../../test/qaFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function apiWith(qa: Partial<QaApi>) {
  return fakeApi({ qa: fakeQaApi(qa) });
}

const EXEC_PATH = `/qa/runs/${RUN_ID}/execute/${CASE_ID}?project=${PROJECT_ID}`;

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe('Test runs', () => {
  it('opens the new-run form from ?new=1&plan_id and creates a run for a commit', async () => {
    const user = userEvent.setup();
    const createRun = vi.fn().mockResolvedValue(sampleRunDetail());
    const api = apiWith({
      listRuns: vi.fn().mockResolvedValue(qaPage([sampleRun()])),
      listPlans: vi.fn().mockResolvedValue(qaPage([sampleTestPlan()])),
      getPlan: vi.fn().mockResolvedValue(sampleTestPlanDetail()),
      createRun,
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
    });
    renderApp(`/qa/runs?project=${PROJECT_ID}&new=1&plan_id=${PLAN_ID}`, {
      auth: await signedInMockAuth(),
      api,
    });
    expect(await screen.findByRole('heading', { name: 'New run' })).toBeInTheDocument();
    expect(screen.getAllByText(/Results apply only to the recorded commit/).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getByLabelText('Test plan')).toHaveValue(PLAN_ID));
    // Environment is prefilled from the plan; commit is validated.
    await waitFor(() => expect(screen.getByLabelText('Environment')).toHaveValue('staging'));
    await user.type(screen.getByLabelText('Commit SHA'), 'xyz');
    expect(screen.getByRole('button', { name: 'Start run' })).toBeDisabled();
    await user.clear(screen.getByLabelText('Commit SHA'));
    await user.type(screen.getByLabelText('Commit SHA'), COMMIT_SHA);
    await user.type(screen.getByLabelText('Tester'), 'qa@example.com');
    await user.click(screen.getByRole('button', { name: 'Start run' }));
    expect(createRun).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({
        plan_id: PLAN_ID,
        environment: 'staging',
        commit_sha: COMMIT_SHA,
        tester: 'qa@example.com',
      }),
    );
    expect(createRun.mock.calls[0][1]).not.toHaveProperty('case_ids');
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/qa/runs/${RUN_ID}?project=${PROJECT_ID}`),
    );
  });

  it('completes a run only after warning that unfinished cases are not run', async () => {
    const user = userEvent.setup();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const completeRun = vi.fn().mockResolvedValue(sampleRunDetail({ status: 'completed' }));
    const api = apiWith({ getRun: vi.fn().mockResolvedValue(sampleRunDetail()), completeRun });
    renderApp(`/qa/runs/${RUN_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const row = await screen.findByTestId('execution-row');
    expect(within(row).getByRole('link', { name: /Execute User can sign in/ })).toHaveAttribute(
      'href',
      `/qa/runs/${RUN_ID}/execute/${CASE_ID}?project=${PROJECT_ID}`,
    );
    await user.click(screen.getByRole('button', { name: 'Complete run' }));
    expect(confirm.mock.calls[0][0]).toMatch(
      /1 of 1 cases have not been finalized.*never counted as passed/s,
    );
    expect(completeRun).toHaveBeenCalledWith(PROJECT_ID, RUN_ID);
  });
});

describe('Manual execution', () => {
  it('saves progress with the expected version and resumes from the saved state', async () => {
    const user = userEvent.setup();
    const saved = sampleExecution({
      version: 2,
      result: 'not_run',
      updated_at: new Date().toISOString(),
      steps: [
        { index: 1, result: 'passed', actual_result: 'Form shown', evidence_ids: [] },
        { index: 2, result: 'not_run', evidence_ids: [] },
      ],
    });
    const saveExecution = vi.fn().mockResolvedValue(saved);
    const api = apiWith({
      getExecution: vi.fn().mockResolvedValue(sampleExecution()),
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
      saveExecution,
    });
    const auth = await signedInMockAuth();
    const { unmount } = renderApp(EXEC_PATH, { auth, api });
    expect(await screen.findByTestId('case-version')).toHaveTextContent('Executing version 2');
    expect(screen.getByText('An account exists.')).toBeInTheDocument();
    expect(screen.getAllByTestId('step-card')).toHaveLength(2);

    const step1 = screen.getByRole('group', { name: 'Result for step 1' });
    await user.click(within(step1).getByRole('radio', { name: 'Passed' }));
    await user.type(screen.getByLabelText('Actual result for step 1'), 'Form shown');
    await user.click(screen.getByRole('button', { name: 'Save progress' }));
    expect(saveExecution).toHaveBeenCalledWith(
      PROJECT_ID,
      RUN_ID,
      CASE_ID,
      expect.objectContaining({
        expected_version: 1,
        steps: expect.arrayContaining([
          expect.objectContaining({ index: 1, result: 'passed', actual_result: 'Form shown' }),
          expect.objectContaining({ index: 2, result: 'not_run' }),
        ]),
      }),
    );
    expect(await screen.findByText(/Progress saved at/)).toBeInTheDocument();
    unmount();

    // Reload: the saved state is loaded back.
    const resumed = apiWith({
      getExecution: vi.fn().mockResolvedValue(saved),
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
    });
    renderApp(EXEC_PATH, { auth, api: resumed });
    const again = await screen.findByRole('group', { name: 'Result for step 1' });
    expect(within(again).getByRole('radio', { name: 'Passed' })).toBeChecked();
    expect(screen.getByLabelText('Actual result for step 1')).toHaveValue('Form shown');
  });

  it('finalizes with the chosen overall result (default derived from the steps)', async () => {
    const user = userEvent.setup();
    const finalizeExecution = vi
      .fn()
      .mockResolvedValue(sampleExecution({ finalized: true, result: 'failed', version: 2 }));
    const api = apiWith({
      getExecution: vi.fn().mockResolvedValue(sampleExecution()),
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
      finalizeExecution,
    });
    renderApp(EXEC_PATH, { auth: await signedInMockAuth(), api });
    await user.click(
      within(await screen.findByRole('group', { name: 'Result for step 1' })).getByRole('radio', {
        name: 'Passed',
      }),
    );
    await user.click(
      within(screen.getByRole('group', { name: 'Result for step 2' })).getByRole('radio', { name: 'Failed' }),
    );
    await user.click(screen.getByRole('button', { name: 'Finalize…' }));
    // Derived default: a failed step makes the case failed.
    const overall = screen.getByRole('group', { name: 'Overall result' });
    expect(within(overall).getByRole('radio', { name: 'Failed' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Finalize as Failed' }));
    expect(finalizeExecution).toHaveBeenCalledWith(
      PROJECT_ID,
      RUN_ID,
      CASE_ID,
      expect.objectContaining({ result: 'failed', expected_version: 1 }),
    );
    expect(await screen.findByTestId('overall-result')).toHaveTextContent('Failed');
    expect(screen.getByRole('button', { name: 'Correct result' })).toBeInTheDocument();
  });

  it('never derives passed while steps are skipped or not run', async () => {
    const user = userEvent.setup();
    const api = apiWith({
      getExecution: vi.fn().mockResolvedValue(sampleExecution()),
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
    });
    renderApp(EXEC_PATH, { auth: await signedInMockAuth(), api });
    await user.click(
      within(await screen.findByRole('group', { name: 'Result for step 1' })).getByRole('radio', {
        name: 'Passed',
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Finalize…' }));
    expect(screen.getByRole('button', { name: 'Finalize as Not run' })).toBeInTheDocument();
  });

  it('explains a version conflict and reloads the latest execution', async () => {
    const user = userEvent.setup();
    const getExecution = vi.fn().mockResolvedValue(sampleExecution());
    const api = apiWith({
      getExecution,
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
      saveExecution: vi
        .fn()
        .mockRejectedValue(
          new ApiError(409, 'version_conflict', 'The execution was changed by someone else.'),
        ),
    });
    renderApp(EXEC_PATH, { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('step-card');
    await user.click(screen.getByRole('button', { name: 'Save progress' }));
    expect(await screen.findByText(/Someone else changed this while you were editing/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reload latest' }));
    await waitFor(() => expect(getExecution).toHaveBeenCalledTimes(2));
  });

  it('requires a reason to correct a finalized result', async () => {
    const user = userEvent.setup();
    const correctExecution = vi.fn().mockResolvedValue(
      sampleExecution({
        finalized: true,
        result: 'passed',
        version: 3,
        corrections: [
          {
            correction_id: 'cor_1',
            from_result: 'failed',
            to_result: 'passed',
            reason: 'Wrong build was tested',
            actor: 'owner@example.com',
            at: new Date().toISOString(),
          },
        ],
      }),
    );
    const api = apiWith({
      getExecution: vi
        .fn()
        .mockResolvedValue(sampleExecution({ finalized: true, result: 'failed', version: 2 })),
      getRun: vi.fn().mockResolvedValue(sampleRunDetail()),
      correctExecution,
    });
    renderApp(EXEC_PATH, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Correct result' }));
    await user.click(screen.getByRole('button', { name: 'Save correction' }));
    expect(
      await screen.findByText('A reason is required to correct a finalized result.'),
    ).toBeInTheDocument();
    expect(correctExecution).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText('Reason for correction'), 'Wrong build was tested');
    await user.click(screen.getByRole('button', { name: 'Save correction' }));
    expect(correctExecution).toHaveBeenCalledWith(PROJECT_ID, RUN_ID, CASE_ID, {
      result: 'passed',
      reason: 'Wrong build was tested',
    });
    const history = await screen.findByRole('list', { name: 'Correction history' });
    expect(within(history).getByText('Wrong build was tested')).toBeInTheDocument();
  });

  it('creates a defect from a failed execution and opens it', async () => {
    const user = userEvent.setup();
    const createDefect = vi.fn().mockResolvedValue(sampleDefect());
    const api = apiWith({
      getExecution: vi
        .fn()
        .mockResolvedValue(sampleExecution({ finalized: true, result: 'failed', version: 2 })),
      getRun: vi
        .fn()
        .mockResolvedValue(
          sampleRunDetail({ executions: [sampleExecutionSummary({ finalized: true, result: 'failed' })] }),
        ),
      createDefect,
      getDefect: vi.fn().mockReturnValue(new Promise(() => undefined)),
    });
    renderApp(EXEC_PATH, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Create defect' }));
    expect(screen.getByLabelText('Defect title')).toHaveValue('Failed: User can sign in');
    await user.selectOptions(screen.getByLabelText('Severity'), 'critical');
    await user.click(screen.getByRole('button', { name: 'Create defect' }));
    expect(createDefect).toHaveBeenCalledWith(PROJECT_ID, {
      run_id: RUN_ID,
      case_id: CASE_ID,
      severity: 'critical',
      title: 'Failed: User can sign in',
    });
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(
        `/qa/defects/${DEFECT_ID}?project=${PROJECT_ID}`,
      ),
    );
  });
});
