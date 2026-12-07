import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, risksOutput, sampleRun } from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { renderPm } from './helpers';

describe('AI PM: risks', () => {
  it('filters risks by severity and shows decisions', async () => {
    const run = sampleRun('pm.risks', risksOutput());
    const user = userEvent.setup();
    await renderPm(
      `/ai/pm/risks?project=${PROJECT_ID}&run=airun_01`,
      fakeAiApi({ getRun: vi.fn().mockResolvedValue(run) }),
    );
    const view = await screen.findByTestId('risks');
    expect(within(view).getAllByTestId('risk')).toHaveLength(2);
    await user.selectOptions(within(view).getByLabelText('Filter by severity'), 'critical');
    expect(within(view).getAllByTestId('risk')).toHaveLength(1);
    expect(within(view).getByText('Which task goes first?')).toBeInTheDocument();
    expect(within(view).getByText(/not measured probabilities/)).toBeInTheDocument();
  });
});
