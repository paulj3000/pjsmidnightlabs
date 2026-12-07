import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AiApi } from '../../services/aiApi';
import { fakeAiApi, sampleAiSettings, samplePolicy } from '../../test/aiFixtures';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function withAi(overrides: Partial<AiApi> = {}) {
  return fakeApi({ ai: fakeAiApi(overrides) });
}

describe('AI usage dashboard', () => {
  it('shows requests, tokens, Estimated and Simulated labels, budgets and unavailable metrics', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/usage', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('AI requests')).toBeInTheDocument();
    expect(screen.getAllByText('Estimated').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Simulated').length).toBeGreaterThan(0);
    expect(screen.getByText(/1 of 1 request\(s\) used the simulated provider/)).toBeInTheDocument();
    expect(screen.getAllByTestId('ai-budget')).toHaveLength(2);
    const byFeature = screen.getByRole('region', { name: 'Usage by feature' });
    expect(within(byFeature).getByText(/coord\.execution_monitor/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Usage by project' })).toHaveTextContent(
      'Learning Adventure Island',
    );
    expect(screen.getByRole('region', { name: 'Unavailable metrics' })).toHaveTextContent(
      'provider-reported money',
    );
    await user.selectOptions(screen.getByLabelText('Period'), '7');
    await waitFor(() =>
      expect(api.ai!.getUsage).toHaveBeenLastCalledWith({ days: 7, limit: 200 }, expect.anything()),
    );
  });
});

describe('AI settings', () => {
  it('is off and advisory by default and turns on with the simulated provider', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/settings', { auth: await signedInMockAuth(), api });
    expect(await screen.findByTestId('ai-enabled')).toHaveTextContent('Off');
    expect(screen.getByRole('radio', { name: /Advisory/ })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Turn on with the simulated provider' }));
    expect(api.ai!.updateSettings).toHaveBeenCalledWith({
      enabled: true,
      allowed_providers: ['simulated'],
      default_provider: 'simulated',
      version: 0,
    });
    expect(await screen.findByTestId('ai-enabled')).toHaveTextContent('On');
  });

  it('changes the operating mode and the auto-apply policy', async () => {
    const api = withAi({
      getSettings: vi.fn().mockResolvedValue(sampleAiSettings({ enabled: true, version: 3 })),
      getPolicy: vi.fn().mockResolvedValue(samplePolicy({ version: 2 })),
    });
    const user = userEvent.setup();
    renderApp('/ai/settings', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('radio', { name: /Assisted/ }));
    expect(api.ai!.updateSettings).toHaveBeenCalledWith({ mode: 'assisted', version: 3 });
    await user.click(await screen.findByRole('checkbox', { name: /Draft task/ }));
    expect(api.ai!.updatePolicy).toHaveBeenCalledWith({ auto_apply: ['draft_task'], version: 2 });
  });

  it('stores provider credentials write-only and shows only a masked status', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/settings/providers', { auth: await signedInMockAuth(), api });
    const input = await screen.findByLabelText('OpenAI API key');
    expect(input).toHaveAttribute('type', 'password');
    await user.type(input, 'sk-test-0123456789');
    await user.click(screen.getByRole('button', { name: 'Save key' }));
    expect(api.ai!.putCredential).toHaveBeenCalledWith('openai', 'sk-test-0123456789');
    expect(input).toHaveValue('');
    expect(await screen.findByText('Credential saved.')).toBeInTheDocument();
    const simulated = screen.getByRole('region', { name: 'Provider Simulated' });
    expect(within(simulated).queryByRole('textbox')).toBeNull();
    expect(within(simulated).getAllByText('Simulated').length).toBeGreaterThan(0);
  });

  it('shows routing and saves budgets', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/settings/routing', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Fast, economical model for short summaries.')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Budgets' }));
    const daily = await screen.findByLabelText('Daily limit (USD)');
    await user.clear(daily);
    await user.type(daily, '5');
    await user.click(screen.getByRole('button', { name: 'Save budgets' }));
    expect(api.ai!.updateBudgets).toHaveBeenCalledWith({
      daily_limit_usd: 5,
      monthly_limit_usd: 100,
      version: 1,
    });
  });

  it('adds knowledge base documents per project', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/settings/knowledge', { auth: await signedInMockAuth(), api });
    await user.type(await screen.findByLabelText('Document title'), 'Architecture');
    await user.selectOptions(screen.getByLabelText('Document kind'), 'architecture');
    await user.type(screen.getByLabelText('Document content'), 'We use a single table.');
    await user.click(screen.getByRole('button', { name: 'Add document' }));
    expect(api.ai!.createKnowledge).toHaveBeenCalledWith(PROJECT_ID, {
      title: 'Architecture',
      kind: 'architecture',
      content: 'We use a single table.',
    });
  });
});
