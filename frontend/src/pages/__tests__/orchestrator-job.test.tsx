import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import { ApiError } from '../../services/apiClient';
import type { ExecutionJob, JobStatus } from '../../types/orchestrator';
import {
  HOST_ID,
  JOB_ID,
  fakeOrchestratorApi,
  sampleExecutionSettings,
  sampleJob,
  sampleJobHistory,
} from '../../test/orchestratorFixtures';
import { fakeWorkApi } from '../../test/workFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const PATH = `/orchestrator/jobs/${JOB_ID}`;

function jobApi(job: ExecutionJob, overrides: Partial<OrchestratorApi> = {}) {
  return fakeApi({
    work: fakeWorkApi({
      getTask: vi.fn().mockRejectedValue(new ApiError(503, 'unavailable', 'later')),
      getTaskGitHub: vi.fn().mockResolvedValue({
        linked: { pull_requests: [], commits: [], issues: [] },
        detected: {
          pull_requests: [{ repository: 'acme/app', number: 12, title: 'Add jump', state: 'open' }],
          commits: [],
          branches: [],
        },
        repositories_synced: true,
      }),
    }),
    orchestrator: fakeOrchestratorApi({
      getJob: vi.fn().mockResolvedValue(job),
      getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true })),
      getJobHistory: vi.fn().mockResolvedValue(sampleJobHistory()),
      listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      ...overrides,
    }),
  });
}

async function openJob(job: ExecutionJob, overrides: Partial<OrchestratorApi> = {}) {
  const api = jobApi(job, overrides);
  renderApp(PATH, { auth: await signedInMockAuth(), api });
  await screen.findByRole('heading', { level: 1, name: /TASK-7/ });
  return api;
}

describe('Job detail', () => {
  it('shows the prompt as plain text with whitespace preserved and its hash', async () => {
    await openJob(sampleJob({ prompt: 'Line one\n\n  <b>indented</b>' }));
    const prompt = screen.getByTestId('prompt-text');
    expect(prompt.tagName).toBe('PRE');
    expect(prompt.textContent).toBe('Line one\n\n  <b>indented</b>');
    expect(prompt.querySelector('b')).toBeNull();
    expect(screen.getByTestId('prompt-hash')).toHaveTextContent('sha256:abc123');
    expect(screen.getByRole('link', { name: 'TASK-7' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/tasks\/tsk_.*\?project=prj_/),
    );
    expect(await screen.findByText(/Pull request acme\/app#12/)).toBeInTheDocument();
  });

  it('approves with the prompt hash that was reviewed', async () => {
    const approveJob = vi.fn().mockResolvedValue(sampleJob({ status: 'queued' }));
    const user = userEvent.setup();
    await openJob(sampleJob({ prompt_hash: 'sha256:reviewed' }), { approveJob });
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = screen.getByRole('dialog', { name: 'Approve job' });
    expect(dialog).toHaveTextContent('sha256:reviewed');
    await user.click(within(dialog).getByRole('button', { name: 'Approve' }));
    expect(approveJob).toHaveBeenCalledWith(JOB_ID, { prompt_hash: 'sha256:reviewed' });
    expect(await screen.findByText('Job approved.')).toBeInTheDocument();
  });

  it('keeps the approve dialog open with an error when the prompt changed', async () => {
    const approveJob = vi.fn().mockRejectedValue(new ApiError(409, 'prompt_changed', 'The prompt changed.'));
    const user = userEvent.setup();
    await openJob(sampleJob(), { approveJob });
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = screen.getByRole('dialog', { name: 'Approve job' });
    await user.click(within(dialog).getByRole('button', { name: 'Approve' }));
    expect(await within(dialog).findByText(/Someone else changed this/)).toBeInTheDocument();
  });

  it('requires a reason to reject', async () => {
    const rejectJob = vi.fn().mockResolvedValue(sampleJob({ status: 'draft' }));
    const user = userEvent.setup();
    await openJob(sampleJob(), { rejectJob });
    await user.click(screen.getByRole('button', { name: 'Reject' }));
    const dialog = screen.getByRole('dialog', { name: 'Reject job' });
    const confirm = within(dialog).getByRole('button', { name: 'Reject' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Reason'), 'Too broad');
    await user.click(confirm);
    expect(rejectJob).toHaveBeenCalledWith(JOB_ID, { reason: 'Too broad' });
  });

  it('requires a resolution and a note to reconcile and explains why there is no automatic restart', async () => {
    const reconcileJob = vi.fn().mockResolvedValue(sampleJob({ status: 'failed' }));
    const user = userEvent.setup();
    await openJob(sampleJob({ status: 'recovery_required', attempt: 2 }), { reconcileJob });
    expect(screen.getByText(/never restarted automatically/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reconcile' }));
    const dialog = screen.getByRole('dialog', { name: 'Reconcile job' });
    expect(dialog).toHaveTextContent(/not restarted automatically/);
    const confirm = within(dialog).getByRole('button', { name: 'Record resolution' });
    await user.selectOptions(within(dialog).getByLabelText('Resolution'), 'mark_failed');
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Note (required)'), '   ');
    expect(confirm).toBeDisabled();
    await user.type(
      within(dialog).getByLabelText('Note (required)'),
      'Branch had partial commits; reverted.',
    );
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(reconcileJob).toHaveBeenCalledWith(JOB_ID, {
      resolution: 'mark_failed',
      note: 'Branch had partial commits; reverted.',
    });
  });

  it.each<[JobStatus, boolean]>([
    ['failed', true],
    ['timed_out', true],
    ['interrupted', true],
    ['expired', true],
    ['completed', false],
    ['cancelled', false],
    ['recovery_required', false],
    ['running', false],
    ['awaiting_approval', false],
  ])('shows Retry for %s: %s', async (status, shown) => {
    await openJob(sampleJob({ status }));
    if (shown) expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    else expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  it('retries after confirmation', async () => {
    const retryJob = vi.fn().mockResolvedValue(sampleJob({ status: 'queued', attempt: 2 }));
    const user = userEvent.setup();
    await openJob(sampleJob({ status: 'failed' }), { retryJob });
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await user.click(
      within(screen.getByRole('dialog', { name: 'Retry job' })).getByRole('button', { name: 'Retry' }),
    );
    expect(retryJob).toHaveBeenCalledWith(JOB_ID);
  });

  it('previews dispatch with eligibility reasons and dispatches to a chosen host', async () => {
    const getDispatchPreview = vi.fn().mockResolvedValue([
      { host_id: HOST_ID, display_name: 'Studio workstation', eligible: true, reasons: [] },
      {
        host_id: 'host_offline',
        display_name: 'Old laptop',
        eligible: false,
        reasons: ['Host is offline', 'Execution is disabled on this host'],
      },
    ]);
    const dispatchJob = vi.fn().mockResolvedValue(sampleJob({ status: 'queued', host_id: HOST_ID }));
    const user = userEvent.setup();
    await openJob(sampleJob({ status: 'queued' }), { getDispatchPreview, dispatchJob });
    await user.click(screen.getByRole('button', { name: 'Dispatch' }));
    const dialog = screen.getByRole('dialog', { name: 'Dispatch job' });
    expect(await within(dialog).findByText('Host is offline')).toBeInTheDocument();
    expect(within(dialog).getByText('Execution is disabled on this host')).toBeInTheDocument();
    expect(within(dialog).getByRole('radio', { name: /Old laptop/ })).toBeDisabled();
    expect(within(dialog).getByRole('radio', { name: /Automatic/ })).toBeChecked();
    await user.click(within(dialog).getByRole('radio', { name: /Studio workstation/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Dispatch' }));
    expect(dispatchJob).toHaveBeenCalledWith(JOB_ID, { host_id: HOST_ID });
  });

  it('cannot dispatch when no host is eligible', async () => {
    const getDispatchPreview = vi
      .fn()
      .mockResolvedValue([
        { host_id: HOST_ID, display_name: 'Studio', eligible: false, reasons: ['Host is busy'] },
      ]);
    const user = userEvent.setup();
    await openJob(sampleJob({ status: 'queued' }), { getDispatchPreview });
    await user.click(screen.getByRole('button', { name: 'Dispatch' }));
    const dialog = screen.getByRole('dialog', { name: 'Dispatch job' });
    expect(await within(dialog).findByText('Host is busy')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Dispatch' })).toBeDisabled();
  });

  it('separates agent-reported results from verification and provider usage from estimates', async () => {
    await openJob(
      sampleJob({
        status: 'completed',
        result: {
          outcome: 'completed',
          exit_code: 0,
          summary: 'Implemented the jump',
          commits: [{ repository: 'acme/app', sha: 'abcdef1234567890' }],
          pull_requests: [{ repository: 'acme/app', number: 12 }],
          branch: 'task/TASK-7',
          usage: { provider_reported: { input_tokens: 1200 }, estimated: null },
        },
      }),
    );
    expect(screen.getByTestId('agent-result')).toHaveTextContent('Implemented the jump');
    expect(screen.getAllByText('Agent-reported').length).toBeGreaterThan(0);
    expect(screen.getByText(/A finished job does not complete or verify its task/)).toBeInTheDocument();
    expect(screen.getByTestId('usage-provider')).toHaveTextContent('1,200');
    expect(screen.getByTestId('usage-estimated')).toHaveTextContent('Not reported');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  it('reschedules with a date and cancels a queued job', async () => {
    const rescheduleJob = vi.fn().mockResolvedValue(sampleJob({ status: 'scheduled' }));
    const cancelJob = vi.fn().mockResolvedValue(sampleJob({ status: 'cancelled' }));
    const user = userEvent.setup();
    await openJob(sampleJob({ status: 'queued' }), { rescheduleJob, cancelJob });
    await user.click(screen.getByRole('button', { name: 'Reschedule' }));
    const dialog = screen.getByRole('dialog', { name: 'Reschedule job' });
    expect(within(dialog).getByRole('button', { name: 'Reschedule' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Run not before'), '2026-12-24T09:30');
    await user.click(within(dialog).getByRole('button', { name: 'Reschedule' }));
    expect(rescheduleJob).toHaveBeenCalledWith(JOB_ID, {
      scheduled_at: new Date('2026-12-24T09:30').toISOString(),
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Cancel job' }));
    await user.click(
      within(screen.getByRole('dialog', { name: 'Cancel job' })).getByRole('button', { name: 'Cancel job' }),
    );
    expect(cancelJob).toHaveBeenCalledWith(JOB_ID, {});
  });

  it('shows not found for an unknown job', async () => {
    const api = jobApi(sampleJob(), {
      getJob: vi.fn().mockRejectedValue(new ApiError(404, 'not_found', 'Job not found.')),
    });
    renderApp(PATH, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Job not found')).toBeInTheDocument();
  });
});
