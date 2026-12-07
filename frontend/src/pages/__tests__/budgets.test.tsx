import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { BudgetsApi } from '../../services/budgetsApi';
import {
  fakeBudgetsApi,
  sampleAgentBudgetLimits,
  sampleBucket,
  sampleBudgetSettings,
  sampleBudgetStatus,
  sampleJobBudget,
  sampleProjectBudgetPolicy,
} from '../../test/budgetsFixtures';
import {
  JOB_ID,
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionSettings,
  sampleJob,
  sampleJobHistory,
} from '../../test/orchestratorFixtures';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeWorkApi } from '../../test/workFixtures';
import { ApiError } from '../../services/apiClient';
import {
  costKindLabel,
  formatCost,
  formatEstimatedUsd,
  formatUsd,
  parseMoney,
  parseThresholds,
} from '../../utils/budgets';

function budgetsPageApi(budgets: Partial<BudgetsApi> = {}) {
  return fakeApi({
    budgets: fakeBudgetsApi({
      getStatus: vi.fn().mockResolvedValue(sampleBudgetStatus()),
      getProjectPolicy: vi.fn().mockResolvedValue(sampleProjectBudgetPolicy({ project_id: PROJECT_ID })),
      getAgentLimits: vi.fn().mockResolvedValue(sampleAgentBudgetLimits()),
      listEvents: vi.fn().mockResolvedValue({
        data: {
          items: [
            {
              event_id: 'bev_1',
              type: 'settled',
              at: '2026-12-07T10:00:00.000Z',
              job_id: JOB_ID,
              cost_kind: 'estimated',
              estimated_usd: 1,
              message: 'Settled $1.00 (Estimated).',
            },
          ],
        },
        pagination: { limit: 50, next_cursor: null },
      }),
      ...budgets,
    }),
    orchestrator: fakeOrchestratorApi({
      listAgentProfiles: vi.fn().mockResolvedValue([sampleAgentProfile()]),
    }),
  });
}

beforeEach(() => window.localStorage.clear());

describe('budget helpers', () => {
  it('never formats an estimate like an exact amount', () => {
    expect(formatUsd(1.5)).toBe('$1.50');
    expect(formatEstimatedUsd(1.5)).toBe('≈ $1.50 (estimated)');
    expect(formatCost(2, 'provider_reported')).toBe('$2.00');
    expect(formatCost(2, 'estimated')).toBe('≈ $2.00 (estimated)');
    expect(formatCost(2, 'unknown')).toBe('≈ $2.00 (estimated)');
    expect(formatCost(0, 'subscription')).toBe('Included in subscription');
    expect(formatUsd(null)).toBe('—');
    expect(costKindLabel('subscription')).toBe('Subscription (no per-job cost)');
  });

  it('parses money and thresholds', () => {
    expect(parseMoney('', 'Daily')).toBeNull();
    expect(parseMoney('12.5', 'Daily')).toBe(12.5);
    expect(parseMoney('-1', 'Daily')).toMatch(/non-negative/);
    expect(parseMoney('abc', 'Daily')).toMatch(/Daily/);
    expect(parseThresholds('80, 50 100')).toEqual([50, 80, 100]);
    expect(parseThresholds('0, 50')).toMatch(/between 1 and 100/);
    expect(parseThresholds('')).toMatch(/1 to 5/);
  });
});

describe('Budgets page', () => {
  it('shows usage split into provider-reported, estimated and reserved amounts with UTC periods', async () => {
    const api = budgetsPageApi();
    renderApp('/infrastructure/budgets', { auth: await signedInMockAuth(), api });
    const today = await screen.findByTestId('bucket-day');
    expect(today).toHaveTextContent('UTC 2026-12-07');
    expect(within(today).getByTestId('reported')).toHaveTextContent('$4.25');
    expect(within(today).getByTestId('reported')).not.toHaveTextContent('estimated');
    expect(within(today).getByTestId('estimated')).toHaveTextContent('≈ $2.25 (estimated)');
    expect(within(today).getByTestId('committed')).toHaveTextContent('≈ $8.50 (estimated)');
    expect(within(today).getByText('85% committed')).toBeInTheDocument();
    const providers = screen.getByTestId('provider-capabilities');
    expect(within(providers).getByText('Not enforceable')).toBeInTheDocument();
    expect(within(providers).getByText('Subscription (no per-job cost)')).toBeInTheDocument();
    expect(await screen.findByTestId('budget-events')).toHaveTextContent('Settled $1.00 (Estimated).');
  });

  it('marks an exhausted budget', async () => {
    const status = sampleBudgetStatus();
    status.account.day = sampleBucket({
      exhausted: true,
      percent_used: 100,
      committed_usd: 10,
      remaining_usd: 0,
    });
    const api = budgetsPageApi({ getStatus: vi.fn().mockResolvedValue(status) });
    renderApp('/infrastructure/budgets', { auth: await signedInMockAuth(), api });
    const today = await screen.findByTestId('bucket-day');
    expect(within(today).getByText('Exhausted')).toBeInTheDocument();
  });

  it('saves account settings with the expected version and validates input first', async () => {
    const user = userEvent.setup();
    const updateSettings = vi.fn().mockResolvedValue(sampleBudgetSettings({ version: 2 }));
    const api = budgetsPageApi({ updateSettings });
    renderApp('/infrastructure/budgets', { auth: await signedInMockAuth(), api });
    const form = (await screen.findByRole('heading', { name: 'Account budget settings' })).closest(
      'section',
    )!;
    const thresholds = within(form).getByLabelText('Warning thresholds (%)');
    await user.clear(thresholds);
    await user.type(thresholds, '0, 50');
    await user.click(within(form).getByRole('button', { name: 'Save budget settings' }));
    expect(await within(form).findByText(/between 1 and 100/)).toBeInTheDocument();
    expect(updateSettings).not.toHaveBeenCalled();

    await user.clear(thresholds);
    await user.type(thresholds, '75, 100');
    const daily = within(form).getByLabelText('Daily limit (USD, UTC day)');
    await user.clear(daily);
    await user.type(daily, '25');
    await user.click(within(form).getByLabelText(/Require a hard cost limit for every job/));
    await user.click(within(form).getByRole('button', { name: 'Save budget settings' }));
    await waitFor(() => expect(updateSettings).toHaveBeenCalledTimes(1));
    expect(updateSettings).toHaveBeenCalledWith({
      daily_limit_usd: 25,
      monthly_limit_usd: 100,
      default_job_estimate_usd: 1,
      warning_thresholds: [75, 100],
      max_job_duration_seconds: null,
      max_offline_seconds: 300,
      require_hard_cost_limit: true,
      expected_version: 1,
    });
  });

  it('requires a reason for a project policy exception', async () => {
    const user = userEvent.setup();
    const updateProjectPolicy = vi
      .fn()
      .mockResolvedValue(
        sampleProjectBudgetPolicy({ project_id: PROJECT_ID, cost_limit_exception: true, version: 2 }),
      );
    const api = budgetsPageApi({ updateProjectPolicy });
    renderApp('/infrastructure/budgets', { auth: await signedInMockAuth(), api });
    const form = await screen.findByRole('form', { name: 'Project budget policy' });
    await user.click(within(form).getByLabelText(/audited policy exception/));
    await user.click(within(form).getByRole('button', { name: 'Save project policy' }));
    expect(await within(form).findByText(/needs a reason/)).toBeInTheDocument();
    expect(updateProjectPolicy).not.toHaveBeenCalled();
    await user.type(within(form).getByLabelText(/Exception reason/), 'Codex pilot, estimated spend accepted');
    await user.click(within(form).getByRole('button', { name: 'Save project policy' }));
    await waitFor(() =>
      expect(updateProjectPolicy).toHaveBeenCalledWith(PROJECT_ID, {
        daily_limit_usd: null,
        monthly_limit_usd: null,
        max_job_duration_seconds: null,
        require_hard_cost_limit: false,
        cost_limit_exception: true,
        cost_limit_exception_reason: 'Codex pilot, estimated spend accepted',
        expected_version: 1,
      }),
    );
  });

  it('saves agent profile limits', async () => {
    const user = userEvent.setup();
    const updateAgentLimits = vi
      .fn()
      .mockResolvedValue(sampleAgentBudgetLimits({ daily_limit_usd: 3, version: 2 }));
    const api = budgetsPageApi({ updateAgentLimits });
    renderApp('/infrastructure/budgets', { auth: await signedInMockAuth(), api });
    const form = await screen.findByRole('form', { name: 'Agent profile spending limits' });
    await user.type(within(form).getByLabelText('Agent daily limit (USD)'), '3');
    await user.click(within(form).getByRole('button', { name: 'Save agent limits' }));
    await waitFor(() =>
      expect(updateAgentLimits).toHaveBeenCalledWith(sampleAgentProfile().agent_profile_id, {
        daily_limit_usd: 3,
        monthly_limit_usd: null,
        expected_version: 1,
      }),
    );
  });
});

describe('Job budget panel', () => {
  async function openJob(jobBudget = sampleJobBudget()) {
    const api = fakeApi({
      work: fakeWorkApi({ getTask: vi.fn().mockRejectedValue(new ApiError(503, 'unavailable', 'later')) }),
      orchestrator: fakeOrchestratorApi({
        getJob: vi.fn().mockResolvedValue(sampleJob()),
        getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true })),
        getJobHistory: vi.fn().mockResolvedValue(sampleJobHistory()),
        listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      }),
      budgets: fakeBudgetsApi({ getJobBudget: vi.fn().mockResolvedValue(jobBudget) }),
    });
    renderApp(`/orchestrator/jobs/${JOB_ID}`, { auth: await signedInMockAuth(), api });
    return screen.findByTestId('job-budget');
  }

  it('shows the cost kind, limits and reported vs estimated amounts separately', async () => {
    const panel = await openJob(
      sampleJobBudget({
        reservations: [
          {
            reservation_id: 'bres_01_0001',
            attempt: 1,
            status: 'settled',
            cost_kind: 'provider_reported',
            reserved_estimate_usd: 2.5,
            counted_usd: 2.7,
            provider_reported_usd: 2.7,
            estimated_usd: null,
            settled_kind: 'provider_reported',
            reserved_at: '2026-12-07T10:00:00.000Z',
            settled_at: '2026-12-07T10:05:00.000Z',
            running_usage: null,
            final_usage: null,
            policy_exception: false,
            policy_exception_reason: null,
            overshoot: true,
          },
        ],
      }),
    );
    expect(await within(panel).findByTestId('cost-kind')).toHaveTextContent('Cost: Provider reported');
    expect(within(panel).getByText('Simulated (synthetic numbers)')).toBeInTheDocument();
    expect(within(panel).getByText('$2.50')).toBeInTheDocument(); // max cost limit
    const table = within(panel).getByTestId('reservations');
    expect(table).toHaveTextContent('≈ $2.50 (estimated)');
    expect(table).toHaveTextContent('$2.70');
    expect(table).toHaveTextContent('Over job limit');
  });

  it('shows an audited policy exception and estimated-only cost kind', async () => {
    const panel = await openJob(
      sampleJobBudget({
        provider: 'codex',
        simulated: false,
        cost_kind: 'estimated',
        cost_kind_label: 'Estimated',
        hard_cost_enforcement: false,
        policy: {
          hard_limit_required: true,
          satisfied: false,
          problems: ['The provider codex cannot report cost (cost kind: estimated).'],
          policy_exception: true,
          policy_exception_reason: 'Codex pilot',
        },
      }),
    );
    expect(await within(panel).findByTestId('cost-kind')).toHaveTextContent('Cost: Estimated');
    expect(within(panel).getByText('Monetary limit not enforceable')).toBeInTheDocument();
    expect(within(panel).getByTestId('policy-exception')).toBeInTheDocument();
    expect(within(panel).getByText('Exception reason: Codex pilot')).toBeInTheDocument();
  });
});
