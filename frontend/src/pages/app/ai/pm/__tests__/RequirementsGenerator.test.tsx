import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApi, requirementsOutput, sampleRun } from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { expectNoInjectedMarkup, renderPm } from './helpers';

describe('AI PM: requirements generator', () => {
  it('needs a description and shows drafts as proposals in plain text', async () => {
    const run = sampleRun('pm.requirements', requirementsOutput());
    const ai = fakeAiApi({ startRun: vi.fn().mockResolvedValue(run) });
    const user = userEvent.setup();
    await renderPm(`/ai/pm/requirements?project=${PROJECT_ID}`, ai);
    const submit = await screen.findByRole('button', { name: 'Generate requirements' });
    expect(submit).toBeDisabled();
    await user.type(screen.getByLabelText('Feature description'), 'Customers can save a card.');
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(ai.pm.startRun).toHaveBeenCalledWith(
      'pm.requirements',
      { description: 'Customers can save a card.' },
      PROJECT_ID,
    );
    const view = await screen.findByTestId('generated-requirements');
    expect(within(view).getAllByTestId('generated-requirement')).toHaveLength(1);
    expect(within(view).getByText(/These are proposals, not approved requirements/)).toBeInTheDocument();
    expectNoInjectedMarkup();
  });
});
