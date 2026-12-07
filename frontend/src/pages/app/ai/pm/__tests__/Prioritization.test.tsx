import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, prioritizationOutput, sampleRun } from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { renderPm } from './helpers';

describe('AI PM: prioritization', () => {
  it('shows the ranking and says changes are only proposed', async () => {
    const run = sampleRun('pm.prioritization', prioritizationOutput());
    const ai = fakeAiApi({ startRun: vi.fn().mockResolvedValue(run) });
    const user = userEvent.setup();
    await renderPm(`/ai/pm/prioritization?project=${PROJECT_ID}`, ai);
    await user.click(await screen.findByRole('button', { name: 'Prioritize backlog' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith('pm.prioritization', {}, PROJECT_ID);
    const view = await screen.findByTestId('ranked-backlog');
    expect(within(view).getAllByTestId('ranked-task')).toHaveLength(1);
    expect(
      within(view).getByText(/1 priority change\(s\) proposed for review. No priority was changed/),
    ).toBeInTheDocument();
    expect(
      within(view).getByRole('link', { name: 'review them in the Recommendation Center' }),
    ).toHaveAttribute('href', '/ai/recommendations');
    expect(within(view).getByText('Decide whether to defer reporting.')).toBeInTheDocument();
  });
});
