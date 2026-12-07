import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AiApi } from '../../services/aiApi';
import {
  CONV_ID,
  HASH,
  REC_ID,
  fakeAiApi,
  sampleConversation,
  sampleRecommendation,
  sampleRecommendationDetail,
  sampleRun,
} from '../../test/aiFixtures';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const XSS = '<img src=x onerror="alert(1)"><script>alert(2)</script>**bold**';

function withAi(overrides: Partial<AiApi> = {}) {
  return fakeApi({ ai: fakeAiApi(overrides) });
}

describe('AI navigation and not-configured states', () => {
  it('shows the AI group with a Project Manager entry and a not-configured state without an AI API URL', async () => {
    renderApp('/ai', { auth: await signedInMockAuth(), api: fakeApi() });
    expect(await screen.findByText('AI API not configured.')).toBeInTheDocument();
    const sidebar = screen.getByRole('navigation', { name: 'Dashboard' });
    expect(within(sidebar).getByRole('link', { name: /Command Center/ })).toHaveAttribute('href', '/ai');
    expect(within(sidebar).getByRole('link', { name: /Project Manager/ })).toHaveAttribute('href', '/ai/pm');
    expect(within(sidebar).getByRole('link', { name: /Recommendations/ })).toHaveAttribute(
      'href',
      '/ai/recommendations',
    );
    expect(within(sidebar).getByRole('link', { name: /AI usage/ })).toHaveAttribute('href', '/ai/usage');
    expect(within(sidebar).getByRole('link', { name: /AI settings/ })).toHaveAttribute(
      'href',
      '/ai/settings',
    );
    expect(await screen.findByText('AI API not configured.')).toBeInTheDocument();
  });

  it.each(['/ai/recommendations', `/ai/recommendations/${REC_ID}`, '/ai/usage', '/ai/settings'])(
    '%s shows the not-configured state',
    async (path) => {
      renderApp(path, { auth: await signedInMockAuth(), api: fakeApi() });
      expect(await screen.findByText('AI API not configured.')).toBeInTheDocument();
    },
  );
});

describe('AI Command Center', () => {
  it('sends a request with the selected project and shows the run, Simulated label and proposed actions', async () => {
    const api = withAi({
      sendCommand: vi.fn().mockResolvedValue({
        conversation_id: CONV_ID,
        classification: {
          intent: 'execution',
          label: 'Execution monitoring',
          feature: 'coord.execution_monitor',
          operation: 'read_only_analysis',
        },
        run: sampleRun(),
        error: null,
        reply: sampleConversation().messages![1],
        executes_actions: false,
      }),
    });
    const user = userEvent.setup();
    renderApp(`/ai?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByTestId('ai-mode')).toHaveTextContent('Assisted');
    await user.type(screen.getByLabelText('Ask the AI'), 'Which jobs are stuck?');
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    expect(api.ai!.sendCommand).toHaveBeenCalledWith({
      message: 'Which jobs are stuck?',
      project_id: PROJECT_ID,
    });
    expect(await screen.findByTestId('ai-run')).toHaveTextContent('Simulated');
    expect(screen.getByTestId('ai-run')).toHaveTextContent('Read-only analysis');
    const action = await screen.findByTestId('ai-proposed-action');
    expect(within(action).getByRole('link')).toHaveAttribute('href', `/ai/recommendations/${REC_ID}`);
    expect(action).toHaveTextContent('Draft recommendation');
    expect(screen.getByText('Proposed actions (not executed)')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(`c=${CONV_ID}`);
  });

  it('offers suggested questions and renders refusals and AI text as plain text', async () => {
    const conv = sampleConversation({
      messages: [
        { message_id: 'm1', role: 'user', text: XSS, created_at: '2026-12-07T21:05:38.200Z' },
        {
          message_id: 'm2',
          role: 'assistant',
          text: 'refused',
          refusal: `The Command Center does not execute actions. ${XSS}`,
          suggestions: ['Which agents are idle?'],
          created_at: '2026-12-07T21:05:38.300Z',
        },
      ],
    });
    const api = withAi({ getConversation: vi.fn().mockResolvedValue(conv) });
    const { container } = renderApp(`/ai?c=${CONV_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(XSS)).toBeInTheDocument();
    expect(screen.getByText(/does not execute actions/)).toHaveTextContent(XSS);
    expect(container.querySelector('img[src="x"]')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('strong')?.textContent).not.toBe('bold');
    expect(screen.getByRole('list', { name: 'Suggested follow-up questions' })).toBeInTheDocument();
  });

  it('shows suggested questions for a new conversation and deletes a conversation', async () => {
    const api = withAi({
      listConversations: vi.fn().mockResolvedValue({
        data: { items: [sampleConversation({ messages: undefined })] },
        pagination: { limit: 25, next_cursor: null },
      }),
    });
    const user = userEvent.setup();
    renderApp('/ai', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('list', { name: 'Suggested questions' })).toBeInTheDocument();
    await user.click(
      await screen.findByRole('button', { name: 'Delete conversation: Which jobs are stuck?' }),
    );
    expect(api.ai!.deleteConversation).toHaveBeenCalledWith(CONV_ID);
  });

  it('warns when AI is off for the account', async () => {
    const api = withAi({
      getAiStatus: vi
        .fn()
        .mockResolvedValue({ ...(await fakeAiApi().getAiStatus()), account_enabled: false }),
    });
    renderApp('/ai', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/AI is off for your account/)).toBeInTheDocument();
  });
});

describe('AI Recommendation Center', () => {
  it('lists recommendations with labels and filters by status', async () => {
    const api = withAi();
    const user = userEvent.setup();
    renderApp('/ai/recommendations', { auth: await signedInMockAuth(), api });
    const item = await screen.findByTestId('ai-recommendation');
    expect(item).toHaveTextContent('Proposed');
    expect(item).toHaveTextContent('Draft recommendation');
    expect(item).toHaveTextContent('Low impact');
    expect(item).toHaveTextContent('Simulated');
    expect(api.ai!.listRecommendations).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'draft,proposed,awaiting_approval,approved' }),
      expect.anything(),
    );
    await user.selectOptions(screen.getByLabelText('Filter by status'), 'executed');
    await waitFor(() =>
      expect(api.ai!.listRecommendations).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: 'executed' }),
        expect.anything(),
      ),
    );
  });

  it('previews and approves with the approval hash, then applies', async () => {
    const getRecommendation = vi
      .fn()
      .mockResolvedValueOnce(sampleRecommendationDetail())
      .mockResolvedValueOnce(sampleRecommendationDetail({ status: 'approved' }))
      .mockResolvedValue(
        sampleRecommendationDetail({
          status: 'executed',
          operation: 'authorized_platform_change',
          result: { created: [{ type: 'task', id: 'tsk_2', key: 'TASK-2', status: 'backlog' }] },
        }),
      );
    const api = withAi({ getRecommendation });
    const user = userEvent.setup();
    renderApp(`/ai/recommendations/${REC_ID}`, { auth: await signedInMockAuth(), api });
    const preview = await screen.findByRole('region', { name: 'Preview' });
    for (const heading of [
      'What will change',
      'Affected resources',
      'Supporting evidence',
      'Required permissions',
      'Potential cost',
      'Risks',
      'Expected outcome',
    ]) {
      expect(within(preview).getByText(heading)).toBeInTheDocument();
    }
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve' }));
    expect(api.ai!.approveRecommendation).toHaveBeenCalledWith(REC_ID, { approval_hash: HASH });
    expect(await screen.findByText(/Nothing has changed yet/)).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Apply' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Apply' }));
    expect(api.ai!.applyRecommendation).toHaveBeenCalledWith(REC_ID, HASH);
    const created = await screen.findByTestId('ai-created');
    expect(within(created).getByRole('link', { name: /TASK-2/ })).toHaveAttribute(
      'href',
      `/tasks/tsk_2?project=${PROJECT_ID}`,
    );
  });

  it('requires the typed confirmation for high-impact actions', async () => {
    const detail = sampleRecommendationDetail({
      kind: 'execution_job',
      impact: 'high',
      requires_confirmation: true,
      action: { type: 'create_job', params: { prompt: 'Implement login. <b>not html</b>' } },
    });
    const api = withAi({ getRecommendation: vi.fn().mockResolvedValue(detail) });
    const user = userEvent.setup();
    renderApp(`/ai/recommendations/${REC_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Implement login. <b>not html</b>')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = screen.getByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Approve' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Confirmation phrase'), 'APPROVE HIGH-IMPACT ACTION');
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(api.ai!.approveRecommendation).toHaveBeenCalledWith(REC_ID, {
      approval_hash: HASH,
      confirmation: 'APPROVE HIGH-IMPACT ACTION',
    });
  });

  it('advisory mode offers no approve or apply, only reject and dismiss', async () => {
    const caps = {
      mode: 'advisory' as const,
      can_approve: false,
      can_apply: false,
      reason: 'Advisory mode: recommendations are informational.',
    };
    const api = withAi({
      getRecommendation: vi
        .fn()
        .mockResolvedValue(sampleRecommendationDetail({ capabilities: caps }, { capabilities: caps })),
    });
    const user = userEvent.setup();
    renderApp(`/ai/recommendations/${REC_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/Advisory mode: recommendations are informational/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Reject' }));
    await user.type(within(screen.getByRole('dialog')).getByLabelText('Reason'), 'Not now');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Reject' }));
    expect(api.ai!.rejectRecommendation).toHaveBeenCalledWith(REC_ID, 'Not now');
  });

  it('explains unsupported executors and shows apply errors', async () => {
    const api = withAi({
      getRecommendation: vi
        .fn()
        .mockResolvedValue(
          sampleRecommendationDetail(
            { kind: 'external_sync', status: 'approved' },
            { executor: { supported: false, reason: 'External writes are disabled for this account.' } },
          ),
        ),
      applyRecommendation: vi
        .fn()
        .mockRejectedValue(new Error('External writes are disabled for this account.')),
    });
    const user = userEvent.setup();
    renderApp(`/ai/recommendations/${REC_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Cannot be applied in this release.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Apply' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Apply' }));
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('External writes');
  });

  it('renders recommendation text as plain text', async () => {
    const api = withAi({
      listRecommendations: vi.fn().mockResolvedValue({
        data: { items: [sampleRecommendation({ title: XSS, summary: XSS })], mode: 'assisted' },
        pagination: { limit: 25, next_cursor: null },
      }),
    });
    const { container } = renderApp('/ai/recommendations', { auth: await signedInMockAuth(), api });
    expect((await screen.findAllByText(XSS)).length).toBeGreaterThan(0);
    expect(container.querySelector('img[src="x"]')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
  });
});
