import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, planOutput, sampleRun } from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { renderPm } from './helpers';

describe('AI PM: development planner', () => {
  it('requests a plan with the chosen scope and lists the proposed tasks', async () => {
    const run = sampleRun('pm.development_plan', planOutput());
    const ai = fakeAiApi({ startRun: vi.fn().mockResolvedValue(run) });
    const user = userEvent.setup();
    await renderPm(`/ai/pm/planning?project=${PROJECT_ID}`, ai);
    await user.selectOptions(await screen.findByLabelText('Scope'), 'major_release');
    await user.click(screen.getByRole('button', { name: 'Create development plan' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith(
      'pm.development_plan',
      { scope: 'major_release' },
      PROJECT_ID,
    );
    const view = await screen.findByTestId('plan');
    const rows = within(view).getAllByTestId('plan-task');
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent('T1');
    expect(rows[0]).toHaveTextContent('4–12');
    expect(within(view).getByText(/Planned tasks are proposed, not created/)).toBeInTheDocument();
  });
});
