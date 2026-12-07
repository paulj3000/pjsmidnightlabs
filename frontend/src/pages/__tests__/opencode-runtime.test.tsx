/** v0.6 OpenCode runtime: forms, runtime vs model provider, host capabilities and job fields. */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import {
  AGENT_PROFILE_ID,
  HOST_ID,
  JOB_ID,
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionProfile,
  sampleExecutionSettings,
  sampleHost,
  sampleJob,
  sampleJobHistory,
} from '../../test/orchestratorFixtures';
import { fakeWorkApi } from '../../test/workFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function apiWith(orchestrator: Partial<OrchestratorApi>) {
  return fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator) });
}

describe('OpenCode execution profiles', () => {
  it('offers OpenCode as a runtime with locked-down parameters only', async () => {
    const user = userEvent.setup();
    const createExecutionProfile = vi.fn().mockResolvedValue(sampleExecutionProfile());
    const api = apiWith({
      listExecutionProfiles: vi.fn().mockResolvedValue([]),
      createExecutionProfile,
      getExecutionProfile: vi.fn().mockResolvedValue(sampleExecutionProfile()),
    });
    renderApp('/agents/execution-profiles?new=1', { auth: await signedInMockAuth(), api });
    const form = await screen.findByTestId('execution-profile-form');
    await user.selectOptions(within(form).getByLabelText('Runtime (coding agent)'), 'opencode');
    expect(within(form).getByLabelText('Command template')).toHaveValue('opencode_run');
    expect(within(form).getByText('OpenCode runs locked down.')).toBeInTheDocument();
    expect(within(form).getByText(/have not been verified/)).toBeInTheDocument();
    const agent = within(form).getByLabelText('OpenCode agent') as HTMLSelectElement;
    expect(Array.from(agent.options, (o) => o.value)).toEqual(['build', 'plan']);
    // Web access is off and edits are on by default; nothing bypasses permissions.
    expect(within(form).getByRole('checkbox', { name: /Allow web fetch/ })).not.toBeChecked();
    expect(within(form).getByRole('checkbox', { name: /Allow web search/ })).not.toBeChecked();
    expect(within(form).getByRole('checkbox', { name: /Allow file edits/ })).toBeChecked();
    expect(form.textContent ?? '').not.toMatch(/--auto|dangerously|bypass ?permissions/i);

    await user.type(within(form).getByLabelText('Name'), 'OpenCode build');
    await user.type(within(form).getByLabelText('Model'), 'sonnet');
    await user.type(within(form).getByLabelText(/Allowed shell commands/), 'git status *\nrm -rf / ; curl x');
    await user.click(within(form).getByRole('button', { name: 'Create execution profile' }));
    expect(createExecutionProfile).not.toHaveBeenCalled();
    expect(within(form).getByText(/must be given as provider\/model/)).toBeInTheDocument();
    expect(within(form).getByText(/no shell metacharacters/)).toBeInTheDocument();

    await user.clear(within(form).getByLabelText('Model'));
    await user.type(within(form).getByLabelText('Model'), 'anthropic/claude-sonnet-5-5');
    await user.clear(within(form).getByLabelText(/Allowed shell commands/));
    await user.type(within(form).getByLabelText(/Allowed shell commands/), 'git status *\nnpm test');
    await user.selectOptions(within(form).getByLabelText('OpenCode agent'), 'plan');
    await user.click(within(form).getByRole('checkbox', { name: /Allow file edits/ }));
    await user.click(within(form).getByRole('button', { name: 'Create execution profile' }));
    expect(createExecutionProfile).toHaveBeenCalledWith({
      name: 'OpenCode build',
      provider: 'opencode',
      command_template: 'opencode_run',
      parameters: {
        model: 'anthropic/claude-sonnet-5-5',
        agent: 'plan',
        shell_commands: ['git status *', 'npm test'],
        web_fetch: false,
        web_search: false,
        edit: false,
      },
      env_allowlist: [],
      max_duration_seconds: 3600,
      max_output_bytes: 5000000,
    });
  });
});

describe('Agent profiles: runtime and model provider', () => {
  it('keeps the runtime separate from the model provider and sends model_provider only when chosen', async () => {
    const user = userEvent.setup();
    const createAgentProfile = vi.fn().mockResolvedValue(sampleAgentProfile());
    const api = apiWith({
      listHosts: vi.fn().mockResolvedValue([sampleHost()]),
      listExecutionProfiles: vi.fn().mockResolvedValue([]),
      listAgentProfiles: vi.fn().mockResolvedValue([]),
      createAgentProfile,
      getAgentProfile: vi.fn().mockResolvedValue(sampleAgentProfile()),
    });
    renderApp('/agents/profiles', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'New agent profile' }));
    const form = screen.getByTestId('agent-profile-form');
    await user.type(within(form).getByLabelText('Name'), 'OpenCode agent');
    await user.selectOptions(within(form).getByLabelText('Runtime (coding agent)'), 'opencode');
    const modelProvider = within(form).getByLabelText('Model provider') as HTMLSelectElement;
    expect(Array.from(modelProvider.options, (o) => o.value)).toEqual([
      '',
      'anthropic',
      'openai',
      'google',
      'bedrock',
      'openrouter',
      'ollama',
      'other',
    ]);
    await user.type(within(form).getByLabelText('Model (optional)'), 'openrouter/some-model');
    await user.click(within(form).getByRole('button', { name: 'Create agent profile' }));
    await waitFor(() => expect(createAgentProfile).toHaveBeenCalledTimes(1));
    expect(createAgentProfile.mock.calls[0][0]).toMatchObject({
      provider: 'opencode',
      model: 'openrouter/some-model',
    });
    expect(createAgentProfile.mock.calls[0][0]).not.toHaveProperty('model_provider');
  });

  it('sends a configured model provider and lists runtime, model provider and model', async () => {
    const user = userEvent.setup();
    const updateAgentProfile = vi.fn().mockResolvedValue(sampleAgentProfile());
    const profile = sampleAgentProfile({
      provider: 'opencode',
      runtime: 'opencode',
      model: 'anthropic/claude-sonnet-5-5',
      model_provider: 'anthropic',
      model_provider_source: 'derived',
    });
    const api = apiWith({
      listHosts: vi.fn().mockResolvedValue([sampleHost()]),
      listExecutionProfiles: vi.fn().mockResolvedValue([]),
      listAgentProfiles: vi.fn().mockResolvedValue([profile]),
      getAgentProfile: vi.fn().mockResolvedValue(profile),
      updateAgentProfile,
    });
    const auth = await signedInMockAuth();
    const { unmount } = renderApp('/agents/profiles', { auth, api });
    const row = await screen.findByTestId('agent-profile-row');
    expect(within(row).getByText('OpenCode')).toBeInTheDocument();
    expect(within(row).getByText('Anthropic')).toBeInTheDocument();
    expect(within(row).getByText('anthropic/claude-sonnet-5-5')).toBeInTheDocument();
    unmount();

    renderApp(`/agents/profiles/${AGENT_PROFILE_ID}`, { auth, api });
    const form = await screen.findByTestId('agent-profile-form');
    expect(within(form).getByLabelText('Model provider')).toHaveValue('');
    expect(within(form).getByRole('option', { name: 'Derived (Anthropic)' })).toBeInTheDocument();
    expect(screen.getByText(/OpenCode · Anthropic \(derived\)/)).toBeInTheDocument();
    await user.selectOptions(within(form).getByLabelText('Model provider'), 'openrouter');
    await user.click(within(form).getByRole('button', { name: 'Save changes' }));
    expect(updateAgentProfile).toHaveBeenCalledWith(
      AGENT_PROFILE_ID,
      expect.objectContaining({ provider: 'opencode', model_provider: 'openrouter' }),
    );
  });
});

describe('Host detail: OpenCode capability facts', () => {
  it('shows version, compatibility, lockdown, budget enforcement and unsupported controls', async () => {
    const api = apiWith({
      getHost: vi.fn().mockResolvedValue(
        sampleHost({
          providers: [
            {
              provider: 'opencode',
              available: true,
              version: '2.4.5',
              authenticated: null,
              capabilities: {
                installed: true,
                execution_available: true,
                compatible: true,
                runtime_flavor: 'v2',
                lockdown: 'full',
                budget_enforcement: 'orchestrator',
                native_budget: false,
                cost_source: 'catalog_estimate',
                cost_enforcement: 'estimated',
                unsupported_controls: ['native_budget_cap', 'shell_sandbox'],
              },
            },
            {
              provider: 'opencode',
              available: false,
              version: '1.0.0',
              authenticated: null,
              capabilities: { installed: true, compatible: false },
            },
          ],
        }),
      ),
    });
    renderApp(`/infrastructure/hosts/${HOST_ID}`, { auth: await signedInMockAuth(), api });
    const caps = await screen.findAllByTestId('provider-capabilities');
    expect(caps[0]).toHaveTextContent('Lockdown: full');
    expect(caps[0]).toHaveTextContent('Budget enforced by the Orchestrator');
    expect(caps[0]).toHaveTextContent('Cost estimated (models.dev pricing)');
    expect(caps[0]).toHaveTextContent('No native budget cap');
    expect(within(caps[0]).getByTestId('provider-unsupported-controls')).toHaveTextContent(
      'Not enforceable: native budget cap, shell sandbox',
    );
    expect(within(caps[1]).getByText('Incompatible version')).toBeInTheDocument();
    expect(screen.getByText('2.4.5')).toBeInTheDocument();
  });
});

describe('Job detail: OpenCode runtime fields', () => {
  it('shows runtime, model provider, model and the estimated-cost note', async () => {
    const job = sampleJob({
      provider: 'opencode',
      runtime: 'opencode',
      model: 'anthropic/claude-sonnet-5-5',
      model_provider: 'anthropic',
      status: 'completed',
      result: {
        outcome: 'completed',
        exit_code: 0,
        summary: 'OpenCode session ses_1. Done',
        commits: [],
        pull_requests: [],
        usage: {
          provider_reported: { input_tokens: 1200, output_tokens: 300, cost_usd: 0.02 },
          estimated: null,
        },
      },
    });
    const api = fakeApi({
      work: fakeWorkApi({ getTask: vi.fn().mockRejectedValue(new ApiError(503, 'unavailable', 'later')) }),
      orchestrator: fakeOrchestratorApi({
        getJob: vi.fn().mockResolvedValue(job),
        getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true })),
        getJobHistory: vi.fn().mockResolvedValue(sampleJobHistory()),
        listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      }),
    });
    renderApp(`/orchestrator/jobs/${JOB_ID}`, { auth: await signedInMockAuth(), api });
    const summary = await screen.findByRole('region', { name: 'Summary' });
    expect(within(summary).getByText('Runtime').nextSibling).toHaveTextContent('OpenCode');
    expect(within(summary).getByText('Model provider').nextSibling).toHaveTextContent('Anthropic');
    expect(within(summary).getByText('anthropic/claude-sonnet-5-5')).toBeInTheDocument();
    expect(screen.getByTestId('usage-provider')).toHaveTextContent('1,200');
    expect(screen.getByTestId('usage-opencode-note')).toHaveTextContent(/models\.dev pricing/);
  });
});
