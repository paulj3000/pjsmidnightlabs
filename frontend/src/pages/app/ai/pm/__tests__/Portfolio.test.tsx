import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, portfolioOutput, sampleRun } from '../../../../../test/aiPmFixtures';
import { renderPm } from './helpers';

describe('AI PM: portfolio', () => {
  it('reviews all projects without a project selection', async () => {
    const run = sampleRun('pm.portfolio', portfolioOutput(), { project_id: null });
    const ai = fakeAiApi({ startRun: vi.fn().mockResolvedValue(run) });
    const user = userEvent.setup();
    await renderPm('/ai/pm/portfolio', ai);
    expect(screen.queryByLabelText('Project')).toBeNull();
    await user.type(await screen.findByLabelText(/Objectives/), 'Ship checkout');
    await user.click(screen.getByRole('button', { name: 'Review portfolio' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith(
      'pm.portfolio',
      { mode: 'portfolio', objectives: 'Ship checkout' },
      null,
    );
    const view = await screen.findByTestId('portfolio');
    expect(within(view).getAllByTestId('portfolio-project')).toHaveLength(2);
    expect(within(view).getByText('Conflicts with your stated priorities')).toBeInTheDocument();
  });
});
