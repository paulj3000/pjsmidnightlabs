import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeQaAiApi, sampleQaSettings } from '../../../../../test/aiQaFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { renderPm } from '../../pm/__tests__/helpers';

describe('AI QA: visual QA settings', () => {
  it('is off by default and enables visual QA for the chosen project only', async () => {
    const user = userEvent.setup();
    const ai = fakeQaAiApi();
    await renderPm(`/ai/qa/visual?project=${PROJECT_ID}`, ai);
    expect(await screen.findByTestId('visual-status')).toHaveTextContent('off for this project');
    expect(screen.getByLabelText(/Allow external AI providers/)).not.toBeChecked();
    expect(screen.getByText(/Image bytes are never sent/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Enable for this project' }));
    expect(ai.qa.putSettings).toHaveBeenCalledWith({
      visual_qa_enabled: true,
      visual_qa_project_ids: [PROJECT_ID],
      version: 0,
    });
    expect(await screen.findByTestId('visual-status')).toHaveTextContent('enabled for this project');
  });

  it('disables the project again', async () => {
    const user = userEvent.setup();
    const settings = sampleQaSettings({
      visual_qa_enabled: true,
      visual_qa_project_ids: [PROJECT_ID],
      version: 3,
    });
    const ai = fakeQaAiApi({ getSettings: vi.fn().mockResolvedValue(settings) });
    await renderPm(`/ai/qa/visual?project=${PROJECT_ID}`, ai);
    await user.click(await screen.findByRole('button', { name: 'Disable for this project' }));
    expect(ai.qa.putSettings).toHaveBeenCalledWith({
      visual_qa_enabled: false,
      visual_qa_project_ids: [],
      version: 3,
    });
  });
});
