import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import {
  AGENT_PROFILE_ID,
  EXEC_PROFILE_ID,
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionProfile,
  sampleHost,
} from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const XSS = '<img src=x onerror="window.__pwned=1">';

function apiWith(orchestrator: Partial<OrchestratorApi>) {
  return fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator) });
}

const refs = () => ({
  listHosts: vi.fn().mockResolvedValue([sampleHost()]),
  listExecutionProfiles: vi.fn().mockResolvedValue([sampleExecutionProfile()]),
});

describe('Agents page links', () => {
  it('links to agent and execution profiles from the Agents header', async () => {
    renderApp('/agents', { auth: await signedInMockAuth(), api: fakeApi() });
    const nav = await screen.findByRole('navigation', { name: 'Agent configuration' });
    expect(within(nav).getByRole('link', { name: 'Agent profiles' })).toHaveAttribute(
      'href',
      '/agents/profiles',
    );
    expect(within(nav).getByRole('link', { name: 'Execution profiles' })).toHaveAttribute(
      'href',
      '/agents/execution-profiles',
    );
  });
});

describe('Agent profiles', () => {
  it('lists profiles with text-only rendering', async () => {
    const api = apiWith({
      ...refs(),
      listAgentProfiles: vi.fn().mockResolvedValue([sampleAgentProfile({ name: XSS, description: XSS })]),
    });
    const { container } = renderApp('/agents/profiles', { auth: await signedInMockAuth(), api });
    const row = await screen.findByTestId('agent-profile-row');
    expect(within(row).getByRole('link', { name: XSS })).toHaveAttribute(
      'href',
      `/agents/profiles/${AGENT_PROFILE_ID}`,
    );
    expect(within(row).getByText('Backend developer')).toBeInTheDocument();
    expect(within(row).getByText('Simulated (testing only)')).toBeInTheDocument();
    expect(container.querySelector('main img')).toBeNull();
  });

  it('validates environment variable names before creating a profile', async () => {
    const user = userEvent.setup();
    const createAgentProfile = vi.fn().mockResolvedValue(sampleAgentProfile());
    const api = apiWith({
      ...refs(),
      listAgentProfiles: vi.fn().mockResolvedValue([]),
      createAgentProfile,
      getAgentProfile: vi.fn().mockResolvedValue(sampleAgentProfile()),
    });
    renderApp('/agents/profiles', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'New agent profile' }));
    const form = screen.getByTestId('agent-profile-form');
    await user.type(within(form).getByLabelText('Name'), 'Frontend helper');
    await user.selectOptions(within(form).getByLabelText('Role'), 'frontend_developer');
    // Role select offers every role.
    expect(within(form).getByLabelText('Role').querySelectorAll('option')).toHaveLength(15);
    await waitFor(() =>
      expect(within(form).getByLabelText('Execution profile').querySelectorAll('option').length).toBe(2),
    );
    await user.selectOptions(within(form).getByLabelText('Execution profile'), EXEC_PROFILE_ID);
    await user.selectOptions(within(form).getByLabelText('Host'), sampleHost().host_id);
    await user.type(
      within(form).getByLabelText(/Environment variable names/),
      'github_token\nAWS_SECRET_ACCESS_KEY',
    );
    await user.click(within(form).getByRole('button', { name: 'Create agent profile' }));
    expect(screen.getByText(/“github_token” is not a valid variable name/)).toBeInTheDocument();
    expect(screen.getByText(/“AWS_SECRET_ACCESS_KEY” can never be passed/)).toBeInTheDocument();
    expect(createAgentProfile).not.toHaveBeenCalled();

    await user.clear(within(form).getByLabelText(/Environment variable names/));
    await user.type(within(form).getByLabelText(/Environment variable names/), 'GITHUB_TOKEN\nNPM_TOKEN');
    await user.type(within(form).getByLabelText(/Repositories/), 'acme/web');
    await user.type(within(form).getByLabelText('Languages'), 'TypeScript, CSS');
    await user.click(within(form).getByRole('button', { name: 'Create agent profile' }));
    expect(createAgentProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        name: 'Frontend helper',
        role: 'frontend_developer',
        provider: 'simulated',
        execution_profile_id: EXEC_PROFILE_ID,
        host_id: sampleHost().host_id,
        env_refs: ['GITHUB_TOKEN', 'NPM_TOKEN'],
        repositories: ['acme/web'],
        languages: ['TypeScript', 'CSS'],
        enabled: true,
      }),
    );
    expect(createAgentProfile.mock.calls[0][0]).not.toHaveProperty('expected_version');
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/agents/profiles/${AGENT_PROFILE_ID}`),
    );
  });

  it('edits a profile with the expected version and explains a 409 conflict', async () => {
    const user = userEvent.setup();
    const updateAgentProfile = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(409, 'version_conflict', 'Version conflict'))
      .mockResolvedValueOnce(sampleAgentProfile({ enabled: false, version: 4 }));
    const getAgentProfile = vi
      .fn()
      .mockResolvedValueOnce(sampleAgentProfile())
      .mockResolvedValueOnce(sampleAgentProfile({ version: 3 }));
    const api = apiWith({ ...refs(), getAgentProfile, updateAgentProfile });
    renderApp(`/agents/profiles/${AGENT_PROFILE_ID}`, { auth: await signedInMockAuth(), api });
    const form = await screen.findByTestId('agent-profile-form');
    expect(within(form).getByLabelText('Name')).toHaveValue('Backend builder');
    expect(within(form).getByLabelText(/Environment variable names/)).toHaveValue('GITHUB_TOKEN');
    await user.click(within(form).getByRole('checkbox', { name: 'Enabled' }));
    await user.click(within(form).getByRole('button', { name: 'Save changes' }));
    expect(updateAgentProfile).toHaveBeenCalledWith(
      AGENT_PROFILE_ID,
      expect.objectContaining({ enabled: false, expected_version: 2 }),
    );
    expect(await screen.findByText(/Someone else changed this/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reload latest' }));
    await waitFor(() => expect(getAgentProfile).toHaveBeenCalledTimes(2));
    const reloaded = await screen.findByTestId('agent-profile-form');
    await user.click(within(reloaded).getByRole('checkbox', { name: 'Enabled' }));
    await user.click(within(reloaded).getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(updateAgentProfile).toHaveBeenLastCalledWith(
        AGENT_PROFILE_ID,
        expect.objectContaining({ enabled: false, expected_version: 3 }),
      ),
    );
    expect(await screen.findByText('Agent profile saved.')).toBeInTheDocument();
  });
});

describe('Execution profiles', () => {
  it('shows template-specific parameters and never offers bypass options', async () => {
    const user = userEvent.setup();
    const createExecutionProfile = vi.fn().mockResolvedValue(sampleExecutionProfile());
    const api = apiWith({
      listExecutionProfiles: vi.fn().mockResolvedValue([]),
      createExecutionProfile,
      getExecutionProfile: vi.fn().mockResolvedValue(sampleExecutionProfile()),
    });
    renderApp('/agents/execution-profiles?new=1', { auth: await signedInMockAuth(), api });
    const form = await screen.findByTestId('execution-profile-form');
    expect(within(form).getByText(/not available by design/)).toBeInTheDocument();
    // Simulated is the default and clearly labelled.
    expect(within(form).getByLabelText('Runtime (coding agent)')).toHaveValue('simulated');
    expect(within(form).getByText('Simulated (testing only).')).toBeInTheDocument();
    expect(within(form).queryByRole('group', { name: 'Template parameters' })).not.toBeInTheDocument();
    const templates = Array.from(
      (within(form).getByLabelText('Command template') as HTMLSelectElement).options,
      (o) => o.value,
    );
    expect(templates).toEqual([
      'simulated_success',
      'simulated_failure',
      'simulated_slow',
      'simulated_crash',
    ]);

    await user.selectOptions(within(form).getByLabelText('Runtime (coding agent)'), 'codex');
    expect(within(form).getByLabelText('Command template')).toHaveValue('codex_exec');
    const sandbox = within(form).getByLabelText('Sandbox') as HTMLSelectElement;
    expect(Array.from(sandbox.options, (o) => o.value)).toEqual(['read-only', 'workspace-write']);
    expect(within(form).queryByLabelText(/Allowed tools/)).not.toBeInTheDocument();

    await user.selectOptions(within(form).getByLabelText('Runtime (coding agent)'), 'claude_code');
    expect(within(form).queryByLabelText('Sandbox')).not.toBeInTheDocument();
    await user.type(within(form).getByLabelText('Name'), 'Claude print');
    await user.type(within(form).getByLabelText('Maximum turns'), '25');
    await user.type(within(form).getByLabelText(/Allowed tools/), 'Read\nBash(git:*)');
    await user.type(within(form).getByLabelText(/Environment allowlist/), 'GITHUB_TOKEN');
    expect(form.textContent ?? '').not.toMatch(/dangerously|bypass ?permissions|danger-full-access/i);
    await user.click(within(form).getByRole('button', { name: 'Create execution profile' }));
    expect(createExecutionProfile).toHaveBeenCalledWith({
      name: 'Claude print',
      provider: 'claude_code',
      command_template: 'claude_code_print',
      parameters: { max_turns: 25, allowed_tools: ['Read', 'Bash(git:*)'] },
      env_allowlist: ['GITHUB_TOKEN'],
      max_duration_seconds: 3600,
      max_output_bytes: 5000000,
    });
  });

  it('requires acknowledging that Copilot CLI is unverified', async () => {
    const user = userEvent.setup();
    const createExecutionProfile = vi
      .fn()
      .mockResolvedValue(
        sampleExecutionProfile({ provider: 'copilot_cli', command_template: 'copilot_prompt' }),
      );
    const api = apiWith({
      listExecutionProfiles: vi.fn().mockResolvedValue([]),
      createExecutionProfile,
      getExecutionProfile: vi.fn().mockResolvedValue(sampleExecutionProfile()),
    });
    renderApp('/agents/execution-profiles?new=1', { auth: await signedInMockAuth(), api });
    const form = await screen.findByTestId('execution-profile-form');
    await user.type(within(form).getByLabelText('Name'), 'Copilot');
    await user.selectOptions(within(form).getByLabelText('Runtime (coding agent)'), 'copilot_cli');
    expect(within(form).getByText('Unverified provider.')).toBeInTheDocument();
    const submit = within(form).getByRole('button', { name: 'Create execution profile' });
    expect(submit).toBeDisabled();
    await user.click(
      within(form).getByRole('checkbox', { name: 'I understand this provider is unverified' }),
    );
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(createExecutionProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: 'copilot_cli',
        command_template: 'copilot_prompt',
        acknowledge_unverified: true,
        parameters: {},
      }),
    );
  });

  it('edits an execution profile and reports version conflicts', async () => {
    const user = userEvent.setup();
    const updateExecutionProfile = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'Version conflict'));
    const api = apiWith({
      getExecutionProfile: vi.fn().mockResolvedValue(
        sampleExecutionProfile({
          provider: 'codex',
          command_template: 'codex_exec',
          parameters: { model: 'some-model', sandbox: 'workspace-write' },
          version: 5,
        }),
      ),
      updateExecutionProfile,
    });
    renderApp(`/agents/execution-profiles/${EXEC_PROFILE_ID}`, { auth: await signedInMockAuth(), api });
    const form = await screen.findByTestId('execution-profile-form');
    expect(within(form).getByLabelText('Sandbox')).toHaveValue('workspace-write');
    expect(within(form).getByLabelText('Model')).toHaveValue('some-model');
    await user.selectOptions(within(form).getByLabelText('Sandbox'), 'read-only');
    await user.click(within(form).getByRole('button', { name: 'Save changes' }));
    expect(updateExecutionProfile).toHaveBeenCalledWith(
      EXEC_PROFILE_ID,
      expect.objectContaining({
        parameters: { model: 'some-model', sandbox: 'read-only' },
        expected_version: 5,
      }),
    );
    expect(await screen.findByText(/Someone else changed this/)).toBeInTheDocument();
  });
});
