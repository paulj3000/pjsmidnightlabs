import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PROJECT_ID } from '../../test/platformFixtures';
import {
  AGENT_PROFILE_ID,
  JOB_ID,
  TASK_ID,
  TEMPLATE_ID,
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionSettings,
  sampleJob,
  sampleJobHistory,
  samplePromptTemplate,
} from '../../test/orchestratorFixtures';
import { fakeWorkApi } from '../../test/workFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import type { OrchestratorApi } from '../../services/orchestratorApi';

const task = { task_id: TASK_ID, key: 'TASK-7', title: 'Add double jump', status: 'ready_for_development' };

function promptApi(overrides: Partial<OrchestratorApi> = {}) {
  return fakeApi({
    work: fakeWorkApi({
      listTasks: vi
        .fn()
        .mockResolvedValue({ data: { items: [task] }, pagination: { limit: 100, next_cursor: null } }),
      getTask: vi.fn().mockRejectedValue(new Error('nope')),
      getTaskGitHub: vi.fn().mockRejectedValue(new Error('nope')),
    }),
    orchestrator: fakeOrchestratorApi({
      getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings()),
      listAgentProfiles: vi.fn().mockResolvedValue([sampleAgentProfile()]),
      listPromptTemplates: vi.fn().mockResolvedValue([
        samplePromptTemplate(),
        samplePromptTemplate({
          template_id: 'ptm_builtin',
          name: 'Built-in bug fix',
          builtin: true,
          kind: 'bug_fix',
        }),
      ]),
      getJob: vi.fn().mockResolvedValue(sampleJob()),
      getJobHistory: vi.fn().mockResolvedValue(sampleJobHistory()),
      listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      ...overrides,
    }),
  });
}

describe('New job', () => {
  it('renders a prompt, warns about missing variables, creates a draft and submits it', async () => {
    const renderPrompt = vi.fn().mockResolvedValue({
      prompt: 'Work on TASK-7: Add double jump\n\n<untrusted>…</untrusted>',
      variables: { task_key: 'TASK-7' },
      missing: ['defects', 'test_cases'],
    });
    const createJob = vi.fn().mockResolvedValue(sampleJob({ status: 'draft' }));
    const submitJob = vi.fn().mockResolvedValue(sampleJob());
    const api = promptApi({ renderPrompt, createJob, submitJob });
    const user = userEvent.setup();
    renderApp(`/orchestrator/jobs/new?project=${PROJECT_ID}&task=${TASK_ID}`, {
      auth: await signedInMockAuth(),
      api,
    });
    await waitFor(() => expect(screen.getByLabelText('Task')).toHaveValue(TASK_ID));
    expect(screen.getByLabelText('Project')).toHaveValue(PROJECT_ID);
    await screen.findByRole('option', { name: /Backend builder/ });
    await screen.findByRole('option', { name: 'Feature' });
    await user.selectOptions(screen.getByLabelText('Agent profile'), AGENT_PROFILE_ID);
    await user.selectOptions(screen.getByLabelText('Prompt template'), TEMPLATE_ID);
    await user.click(screen.getByRole('button', { name: 'Render prompt' }));
    expect(renderPrompt).toHaveBeenCalledWith(TEMPLATE_ID, {
      project_id: PROJECT_ID,
      task_id: TASK_ID,
      agent_profile_id: AGENT_PROFILE_ID,
      constraints: undefined,
    });
    expect(await screen.findByTestId('missing-variables')).toHaveTextContent('{{defects}}, {{test_cases}}');
    const prompt = screen.getByLabelText(/^Prompt \(plain text/);
    expect(prompt).toHaveValue('Work on TASK-7: Add double jump\n\n<untrusted>…</untrusted>');
    await user.type(prompt, ' Extra.');
    await user.click(screen.getByRole('button', { name: 'Create draft' }));
    expect(createJob).toHaveBeenCalledWith(
      PROJECT_ID,
      TASK_ID,
      expect.objectContaining({
        agent_profile_id: AGENT_PROFILE_ID,
        template_id: TEMPLATE_ID,
        prompt: 'Work on TASK-7: Add double jump\n\n<untrusted>…</untrusted> Extra.',
      }),
    );
    expect(await screen.findByTestId('draft-created')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Submit for approval' }));
    expect(submitJob).toHaveBeenCalledWith(JOB_ID);
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/orchestrator/jobs/${JOB_ID}`),
    );
  });

  it('cannot create a draft without an agent profile and a prompt', async () => {
    renderApp(`/orchestrator/jobs/new?project=${PROJECT_ID}&task=${TASK_ID}`, {
      auth: await signedInMockAuth(),
      api: promptApi(),
    });
    expect(await screen.findByRole('button', { name: 'Create draft' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Render prompt' })).toBeDisabled();
  });
});

describe('Prompt templates', () => {
  it('marks built-in templates read-only and copies them to a new template', async () => {
    const createPromptTemplate = vi
      .fn()
      .mockResolvedValue(samplePromptTemplate({ template_id: 'ptm_copy', name: 'Built-in bug fix (copy)' }));
    const api = promptApi({
      createPromptTemplate,
      getPromptTemplate: vi.fn().mockResolvedValue(samplePromptTemplate({ template_id: 'ptm_copy' })),
      listPromptVersions: vi.fn().mockResolvedValue([]),
    });
    const user = userEvent.setup();
    renderApp('/orchestrator/prompts', { auth: await signedInMockAuth(), api });
    const rows = await screen.findAllByTestId('template-row');
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).queryByRole('button', { name: /Copy/ })).not.toBeInTheDocument();
    expect(within(rows[1]).getByText(/Built-in · read-only/)).toBeInTheDocument();
    await user.click(
      within(rows[1]).getByRole('button', { name: 'Copy Built-in bug fix to a new template' }),
    );
    expect(createPromptTemplate).toHaveBeenCalledWith({
      name: 'Built-in bug fix (copy)',
      kind: 'bug_fix',
      body: 'Work on {{task_key}}: {{task_title}}',
    });
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/orchestrator/prompts/ptm_copy'),
    );
  });

  it('creates a template using the variable palette', async () => {
    const createPromptTemplate = vi.fn().mockResolvedValue(samplePromptTemplate());
    const api = promptApi({
      createPromptTemplate,
      getPromptTemplate: vi.fn().mockResolvedValue(samplePromptTemplate()),
      listPromptVersions: vi.fn().mockResolvedValue([]),
    });
    const user = userEvent.setup();
    renderApp('/orchestrator/prompts', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'New template' }));
    await user.type(screen.getByLabelText('Name'), 'Review');
    await user.selectOptions(screen.getByLabelText('Kind'), 'code_review');
    await user.type(screen.getByLabelText('Template body'), 'Review ');
    await user.click(screen.getByRole('button', { name: 'Insert {{task_key}}' }));
    expect(screen.getByLabelText('Template body')).toHaveValue('Review {{task_key}}');
    await user.click(screen.getByRole('button', { name: 'Create template' }));
    expect(createPromptTemplate).toHaveBeenCalledWith({
      name: 'Review',
      kind: 'code_review',
      body: 'Review {{task_key}}',
    });
  });

  it('edits a template with the expected version, lists versions and renders a preview', async () => {
    const updatePromptTemplate = vi
      .fn()
      .mockResolvedValue(samplePromptTemplate({ version: 3, body: 'New body' }));
    const renderPrompt = vi.fn().mockResolvedValue({
      prompt: 'Work on TASK-7: <b>Add</b>',
      variables: {},
      missing: ['repository'],
    });
    const api = promptApi({
      getPromptTemplate: vi.fn().mockResolvedValue(samplePromptTemplate()),
      listPromptVersions: vi
        .fn()
        .mockResolvedValue([samplePromptTemplate(), samplePromptTemplate({ version: 1, body: 'Old body' })]),
      updatePromptTemplate,
      renderPrompt,
    });
    const user = userEvent.setup();
    renderApp(`/orchestrator/prompts/${TEMPLATE_ID}`, { auth: await signedInMockAuth(), api });
    const body = await screen.findByLabelText('Template body');
    expect(await screen.findAllByTestId('template-version')).toHaveLength(2);
    await user.clear(body);
    await user.type(body, 'New body');
    await user.click(screen.getByRole('button', { name: 'Save new version' }));
    expect(updatePromptTemplate).toHaveBeenCalledWith(TEMPLATE_ID, {
      name: 'Feature',
      body: 'New body',
      expected_version: 2,
    });

    await user.selectOptions(await screen.findByLabelText('Project'), PROJECT_ID);
    await waitFor(() => expect(within(screen.getByLabelText('Task')).getAllByRole('option')).toHaveLength(2));
    await user.selectOptions(screen.getByLabelText('Task'), TASK_ID);
    await user.click(screen.getByRole('button', { name: 'Render preview' }));
    expect(renderPrompt).toHaveBeenCalledWith(TEMPLATE_ID, { project_id: PROJECT_ID, task_id: TASK_ID });
    expect(await screen.findByTestId('missing-variables')).toHaveTextContent('{{repository}}');
    const rendered = screen.getByTestId('rendered-prompt');
    expect(rendered).toHaveTextContent('Work on TASK-7: <b>Add</b>');
    expect(rendered.querySelector('b')).toBeNull();
  });

  it('shows a built-in template read-only', async () => {
    const api = promptApi({
      getPromptTemplate: vi.fn().mockResolvedValue(samplePromptTemplate({ builtin: true })),
      listPromptVersions: vi.fn().mockResolvedValue([]),
    });
    renderApp(`/orchestrator/prompts/${TEMPLATE_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('button', { name: 'Copy to new' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Template body')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save new version' })).not.toBeInTheDocument();
  });
});
