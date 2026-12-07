import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, runList, sampleRun, statusOutput } from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { expectNoInjectedMarkup, renderPm } from './helpers';

const PATH = `/ai/pm/status?project=${PROJECT_ID}`;

describe('AI PM: project status', () => {
  it('requests an analysis for the chosen project and renders it as plain text with labels', async () => {
    const run = sampleRun('pm.project_status', statusOutput());
    const ai = fakeAiApi({
      startRun: vi.fn().mockResolvedValue(run),
      listRuns: vi.fn().mockResolvedValue(runList([])),
    });
    const user = userEvent.setup();
    await renderPm(PATH, ai);
    await user.type(await screen.findByLabelText('Focus (optional)'), 'release');
    await user.click(screen.getByRole('button', { name: 'Analyse project status' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith('pm.project_status', { focus: 'release' }, PROJECT_ID);
    const view = await screen.findByTestId('run-view');
    expect(within(view).getByTestId('simulated')).toHaveTextContent('Simulated');
    expect(within(view).getByTestId('run-cost')).toHaveTextContent('Simulated — no cost');
    expect(within(view).getByText(/Health: At risk/i)).toBeInTheDocument();
    expect(within(view).getByText('Card payments blocked')).toBeInTheDocument();
    expect(within(view).getAllByTestId('next-action')).toHaveLength(1);
    expectNoInjectedMarkup();
  });

  it('labels the cost of a real run as an estimate', async () => {
    const run = sampleRun('pm.project_status', statusOutput(), {
      simulated: false,
      label: null,
      cost: { amount_usd: 0.0123, kind: 'estimated', label: null },
    });
    const ai = fakeAiApi({ getRun: vi.fn().mockResolvedValue(run) }, { simulated_only: false });
    await renderPm(`${PATH}&run=airun_01`, ai);
    const view = await screen.findByTestId('run-view');
    expect(within(view).getByTestId('run-cost')).toHaveTextContent('Estimated cost $0.0123');
    expect(within(view).queryByTestId('simulated')).toBeNull();
  });

  it('asks for a project before an analysis can be requested', async () => {
    await renderPm('/ai/pm/status', fakeAiApi());
    expect(await screen.findByText('Choose a project to analyse.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Analyse project status' })).toBeDisabled();
  });

  it('disables requests when AI is off for the account', async () => {
    await renderPm(PATH, fakeAiApi({}, { account_enabled: false }));
    expect(await screen.findByText(/AI is disabled for your account/)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Analyse project status' })).toBeDisabled(),
    );
  });

  it('shows a failed run with its error code', async () => {
    const run = sampleRun('pm.project_status', null, {
      status: 'failed',
      error: { code: 'ai_budget_exhausted', message: 'The AI budget is exhausted.' },
    });
    await renderPm(`${PATH}&run=airun_01`, fakeAiApi({ getRun: vi.fn().mockResolvedValue(run) }));
    expect(
      await screen.findByText(/The AI budget is exhausted. \(ai_budget_exhausted\)/),
    ).toBeInTheDocument();
  });
});
