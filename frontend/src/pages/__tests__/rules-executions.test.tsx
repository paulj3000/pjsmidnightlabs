import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { RuleExecution } from '../../types/orchestrator';
import {
  RULE_ID,
  fakeOrchestratorApi,
  sampleRule,
  sampleRuleCatalogue,
} from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const execution = (overrides: Partial<RuleExecution> = {}): RuleExecution => ({
  execution_id: 'rux_01jabcdefghjkmnpqrstvwxyz0',
  rule_id: RULE_ID,
  rule_name: 'Notify on job failure',
  event_id: '01JABCDEFGHJKMNPQRSTVWXYZ0',
  event_type: 'job.failed',
  at: '2026-12-07T10:00:00.000Z',
  state: 'dead_letter',
  outcome: 'failed',
  attempts: 5,
  max_attempts: 5,
  retryable: true,
  last_error: 'error: RuntimeError',
  ...overrides,
});

const page = (items: RuleExecution[], counts: Record<string, number> = {}) => ({
  data: { items, counts },
  pagination: { limit: 25, next_cursor: null },
});

describe('Rule execution states', () => {
  it('shows states on the rule page and retries a dead-lettered execution', async () => {
    const listRuleExecutions = vi
      .fn()
      .mockResolvedValueOnce(page([execution()]))
      .mockResolvedValue(page([execution({ state: 'completed', outcome: 'applied', retryable: false })]));
    const retryRuleExecution = vi
      .fn()
      .mockResolvedValue(execution({ state: 'completed', outcome: 'applied', retryable: false }));
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({
        getRule: vi.fn().mockResolvedValue(sampleRule()),
        getRuleCatalogue: vi.fn().mockResolvedValue(sampleRuleCatalogue()),
        listRuleExecutions,
        retryRuleExecution,
      }),
    });
    const user = userEvent.setup();
    renderApp(`/orchestrator/rules/${RULE_ID}`, { auth: await signedInMockAuth(), api });
    const row = await screen.findByTestId('rule-execution');
    expect(row).toHaveTextContent('Dead-lettered');
    expect(row).toHaveTextContent('5 / 5');
    expect(row).toHaveTextContent('error: RuntimeError');
    await user.click(within(row).getByRole('button', { name: /Retry execution/ }));
    expect(retryRuleExecution).toHaveBeenCalledWith(RULE_ID, 'rux_01jabcdefghjkmnpqrstvwxyz0');
    await waitFor(() => expect(screen.getByTestId('rule-execution')).toHaveTextContent('Completed'));
    expect(within(screen.getByTestId('rule-execution')).queryByRole('button', { name: /Retry/ })).toBeNull();
  });

  it('lists failed executions across rules with counts and a state filter', async () => {
    const listAllRuleExecutions = vi
      .fn()
      .mockResolvedValue(page([execution({ state: 'failed', attempts: 2 })], { completed: 3, failed: 1 }));
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({
        listRules: vi.fn().mockResolvedValue([sampleRule()]),
        getRuleCatalogue: vi.fn().mockResolvedValue(sampleRuleCatalogue()),
        listAllRuleExecutions,
      }),
    });
    const user = userEvent.setup();
    renderApp('/orchestrator/rules', { auth: await signedInMockAuth(), api });
    expect(await screen.findByTestId('execution-counts')).toHaveTextContent(
      'Completed: 3 · Failed (will retry): 1',
    );
    const row = await screen.findByTestId('rule-execution');
    expect(row).toHaveTextContent('Notify on job failure');
    expect(row).toHaveTextContent('Failed (will retry)');
    await user.selectOptions(screen.getByLabelText('Filter by execution state'), 'dead_letter');
    await waitFor(() =>
      expect(listAllRuleExecutions).toHaveBeenLastCalledWith(
        { limit: 25, state: 'dead_letter' },
        expect.anything(),
      ),
    );
  });
});
