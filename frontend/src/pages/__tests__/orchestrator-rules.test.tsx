import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import {
  RECOMMENDATION_ID,
  RULE_ID,
  fakeOrchestratorApi,
  sampleRecommendation,
  sampleRule,
  sampleRuleCatalogue,
} from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const page = <T,>(items: T[]) => ({ data: { items }, pagination: { limit: 25, next_cursor: null } });

function rulesApi(overrides: Partial<OrchestratorApi> = {}) {
  return fakeApi({
    orchestrator: fakeOrchestratorApi({
      listRules: vi.fn().mockResolvedValue([sampleRule()]),
      getRuleCatalogue: vi.fn().mockResolvedValue(sampleRuleCatalogue()),
      getRule: vi.fn().mockResolvedValue(sampleRule()),
      listRuleExecutions: vi.fn().mockResolvedValue(
        page([
          {
            execution_id: 'rux_1',
            rule_id: RULE_ID,
            event_id: 'evt_1',
            at: '2026-12-05T10:00:00.000Z',
            outcome: 'recommended',
            details: 'Recommended a transition',
          },
        ]),
      ),
      ...overrides,
    }),
  });
}

describe('Rules', () => {
  it('only allows automatic mode for notify, reevaluate_blocked and flag_jobs', async () => {
    const createRule = vi.fn().mockResolvedValue(sampleRule());
    const api = rulesApi({ createRule });
    const user = userEvent.setup();
    renderApp('/orchestrator/rules', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('rule-row')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'New rule' }));
    const form = screen.getByRole('form', { name: 'New rule' });
    await user.type(within(form).getByLabelText('Name'), 'Review PRs');
    await user.selectOptions(within(form).getByLabelText('When (trigger)'), 'github.pr_opened');
    const actionSelect = within(form).getByLabelText('Then (action)');
    // Actions are filtered by the trigger.
    expect(
      within(actionSelect).queryByRole('option', { name: 'Flag active jobs for investigation' }),
    ).toBeNull();
    await user.selectOptions(actionSelect, 'recommend_transition');
    const automatic = within(form).getByRole('radio', { name: /Automatic/ });
    expect(automatic).toBeDisabled();
    expect(form).toHaveTextContent(/Automatic mode is only available for low-risk actions/);
    expect(form).toHaveTextContent(/can only recommend/);
    await user.selectOptions(within(form).getByLabelText('To status'), 'code_review');
    await user.type(within(form).getByLabelText('Repository'), 'acme/app');

    await user.selectOptions(actionSelect, 'notify');
    expect(automatic).toBeEnabled();
    await user.click(automatic);
    await user.selectOptions(actionSelect, 'recommend_external_update');
    expect(automatic).toBeDisabled();
    expect(within(form).getByRole('radio', { name: /Recommend/ })).toBeChecked();

    await user.selectOptions(actionSelect, 'notify');
    await user.click(automatic);
    await user.click(within(form).getByRole('button', { name: 'Create rule' }));
    expect(createRule).toHaveBeenCalledWith({
      name: 'Review PRs',
      project_id: null,
      trigger: 'github.pr_opened',
      conditions: { repository: 'acme/app' },
      action: 'notify',
      parameters: { severity: 'warning' },
      mode: 'automatic',
      enabled: true,
    });
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/orchestrator/rules/${RULE_ID}`),
    );
  });

  it('builds the editor from the API catalogue', async () => {
    const catalogue = sampleRuleCatalogue();
    catalogue.triggers = catalogue.triggers.map((t) =>
      t.trigger === 'job.failed' ? { ...t, label: 'A job run fails (from the API)' } : t,
    );
    const getRuleCatalogue = vi.fn().mockResolvedValue(catalogue);
    const api = rulesApi({ getRuleCatalogue });
    const user = userEvent.setup();
    renderApp('/orchestrator/rules', { auth: await signedInMockAuth(), api });
    const row = (await screen.findAllByTestId('rule-row'))[0];
    await waitFor(() => expect(row).toHaveTextContent('A job run fails (from the API)'));
    expect(getRuleCatalogue).toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'New rule' }));
    const form = screen.getByRole('form', { name: 'New rule' });
    expect(
      within(within(form).getByLabelText('When (trigger)')).getByRole('option', {
        name: 'A job run fails (from the API)',
      }),
    ).toBeInTheDocument();
    expect(form).not.toHaveTextContent(/could not be loaded/);
  });

  it('falls back to the built-in catalogue when the catalogue request fails', async () => {
    const getRuleCatalogue = vi.fn().mockRejectedValue(new Error('offline'));
    const api = rulesApi({ getRuleCatalogue });
    const user = userEvent.setup();
    renderApp('/orchestrator/rules', { auth: await signedInMockAuth(), api });
    const row = (await screen.findAllByTestId('rule-row'))[0];
    await waitFor(() => expect(row).toHaveTextContent('A job fails'));
    await user.click(screen.getByRole('button', { name: 'New rule' }));
    const form = screen.getByRole('form', { name: 'New rule' });
    expect(form).toHaveTextContent(/rule catalogue could not be loaded/);
    await user.selectOptions(within(form).getByLabelText('When (trigger)'), 'host.offline');
    await user.selectOptions(within(form).getByLabelText('Then (action)'), 'flag_jobs');
    expect(within(form).getByRole('radio', { name: /Automatic/ })).toBeEnabled();
  });

  it('disables a rule, keeps automatic mode unavailable for recommend-only actions and shows executions', async () => {
    const updateRule = vi.fn().mockResolvedValue(sampleRule({ enabled: false, version: 2 }));
    const api = rulesApi({
      getRule: vi
        .fn()
        .mockResolvedValue(
          sampleRule({ action: 'recommend_transition', parameters: { to_status: 'code_review' } }),
        ),
      updateRule,
    });
    const user = userEvent.setup();
    renderApp(`/orchestrator/rules/${RULE_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('radio', { name: /Automatic/ })).toBeDisabled();
    expect(await screen.findAllByTestId('rule-execution')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Disable rule' }));
    expect(updateRule).toHaveBeenCalledWith(RULE_ID, { enabled: false, expected_version: 1 });
    expect(await screen.findByRole('button', { name: 'Enable rule' })).toBeInTheDocument();
  });

  it('dry-runs a sample event and validates the JSON first', async () => {
    const dryRunRule = vi
      .fn()
      .mockResolvedValue({ would: ['Send a warning notification: <b>job failed</b>'] });
    const api = rulesApi({ dryRunRule });
    const user = userEvent.setup();
    renderApp(`/orchestrator/rules/${RULE_ID}`, { auth: await signedInMockAuth(), api });
    const input = await screen.findByLabelText('Sample event (JSON)');
    await user.clear(input);
    await user.type(input, 'not json');
    await user.click(screen.getByRole('button', { name: 'Run dry run' }));
    expect(screen.getByText('The sample event is not valid JSON.')).toBeInTheDocument();
    expect(dryRunRule).not.toHaveBeenCalled();
    await user.clear(input);
    await user.type(input, '{{"type": "job.failed"}');
    await user.click(screen.getByRole('button', { name: 'Run dry run' }));
    expect(dryRunRule).toHaveBeenCalledWith(RULE_ID, { event: { type: 'job.failed' } });
    const result = await screen.findByTestId('dry-run-result');
    expect(result).toHaveTextContent('<b>job failed</b>');
    expect(result.querySelector('b')).toBeNull();
  });
});

describe('Recommendations', () => {
  it('applies after confirmation and dismisses pending recommendations', async () => {
    const listRecommendations = vi
      .fn()
      .mockResolvedValue(
        page([
          sampleRecommendation(),
          sampleRecommendation({ recommendation_id: 'rec_2', title: 'Re-test defect DEF-3', target: null }),
        ]),
      );
    const applyRecommendation = vi.fn().mockResolvedValue(sampleRecommendation({ status: 'applied' }));
    const dismissRecommendation = vi.fn().mockResolvedValue(sampleRecommendation({ status: 'dismissed' }));
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({ listRecommendations, applyRecommendation, dismissRecommendation }),
    });
    const user = userEvent.setup();
    renderApp('/orchestrator/recommendations', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('recommendation')).toHaveLength(2);
    expect(listRecommendations).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'pending' }),
      expect.anything(),
    );
    expect(screen.getByRole('link', { name: 'Open task' })).toHaveAttribute(
      'href',
      expect.stringContaining(`?project=${PROJECT_ID}`),
    );

    await user.click(screen.getByRole('button', { name: 'Apply: Move TASK-7 to code review' }));
    const dialog = screen.getByRole('dialog', { name: 'Apply recommendation' });
    expect(applyRecommendation).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Apply' }));
    expect(applyRecommendation).toHaveBeenCalledWith(RECOMMENDATION_ID);
    await waitFor(() => expect(screen.getAllByTestId('recommendation')).toHaveLength(1));

    await user.click(screen.getByRole('button', { name: 'Dismiss: Re-test defect DEF-3' }));
    expect(dismissRecommendation).toHaveBeenCalledWith('rec_2');
    expect(await screen.findByText('No pending recommendations')).toBeInTheDocument();
  });

  it('filters by project', async () => {
    const listRecommendations = vi.fn().mockResolvedValue(page([]));
    const api = fakeApi({ orchestrator: fakeOrchestratorApi({ listRecommendations }) });
    const user = userEvent.setup();
    renderApp('/orchestrator/recommendations', { auth: await signedInMockAuth(), api });
    await screen.findByText('No pending recommendations');
    await screen.findByRole('option', { name: 'Learning Adventure Island' });
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by project' }), PROJECT_ID);
    await waitFor(() =>
      expect(listRecommendations).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_id: PROJECT_ID, status: 'pending' }),
        expect.anything(),
      ),
    );
  });
});
