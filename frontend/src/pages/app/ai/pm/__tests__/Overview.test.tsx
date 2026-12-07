import { screen, within } from '@testing-library/react';
import type { AiRunQuery } from '../../../../../services/aiPmApi';
import type { AiRun } from '../../../../../types/aiPm';
import {
  fakeAiApi,
  portfolioOutput,
  prioritizationOutput,
  risksOutput,
  runList,
  sampleRun,
  statusOutput,
} from '../../../../../test/aiPmFixtures';
import { renderPm } from './helpers';

const RUNS = {
  'pm.project_status': sampleRun('pm.project_status', statusOutput(), { run_id: 'airun_s' }),
  'pm.portfolio': sampleRun('pm.portfolio', portfolioOutput(), { run_id: 'airun_p', project_id: null }),
  'pm.prioritization': sampleRun('pm.prioritization', prioritizationOutput(), { run_id: 'airun_r' }),
  'pm.risks': sampleRun('pm.risks', risksOutput(), { run_id: 'airun_k' }),
} as const;

describe('AI PM: dashboard', () => {
  it('summarises the latest analyses with spending and active runs', async () => {
    const running = sampleRun('pm.report', null, { run_id: 'airun_live', status: 'running' });
    const ai = fakeAiApi({
      listRuns: vi.fn((q: AiRunQuery) => {
        if (!q.feature) return Promise.resolve(runList([running]));
        const run = RUNS[q.feature as keyof typeof RUNS];
        return Promise.resolve(runList(run ? [run] : []));
      }),
      getRun: vi.fn((id: string) =>
        Promise.resolve(Object.values(RUNS).find((r) => r.run_id === id) as AiRun),
      ),
    });
    await renderPm('/ai/pm', ai);
    expect(await screen.findByRole('heading', { level: 1, name: 'AI Project Manager' })).toBeInTheDocument();
    expect(await screen.findByText('Checkout needs attention')).toBeInTheDocument();
    expect(screen.queryByText('Docs are fine')).toBeNull();
    const stats = screen.getAllByTestId('stat');
    expect(stats[0]).toHaveTextContent(/At risk/i);
    expect(stats[2]).toHaveTextContent('1');
    expect(stats[3]).toHaveTextContent('$1.25');
    expect(stats[3]).toHaveTextContent('estimated');
    const decisions = screen.getByRole('region', { name: 'Decisions for you' });
    expect(within(decisions).getByText('Which task goes first?')).toBeInTheDocument();
    expect(screen.getAllByTestId('dashboard-risk')).toHaveLength(2);
    expect(screen.getAllByTestId('simulated').length).toBeGreaterThan(0);
  });

  it('shows an empty state before any analysis', async () => {
    await renderPm('/ai/pm', fakeAiApi());
    expect(await screen.findByText('No analyses yet')).toBeInTheDocument();
  });

  it('shows a not-configured state without an AI API', async () => {
    await renderPm('/ai/pm', undefined);
    expect(await screen.findByText('AI is not configured for this site')).toBeInTheDocument();
  });

  it('explains when AI is disabled for the platform', async () => {
    await renderPm('/ai/pm', fakeAiApi({}, { ai_enabled: false }));
    expect(await screen.findByText(/AI is disabled for this platform/)).toBeInTheDocument();
  });
});
