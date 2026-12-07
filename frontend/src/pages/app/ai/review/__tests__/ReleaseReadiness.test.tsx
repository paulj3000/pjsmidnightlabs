import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fakeAiApiWithReview, sampleReadiness } from '../../../../../test/aiReviewFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { fakeQaApi, sampleRelease } from '../../../../../test/qaFixtures';
import { renderReview } from './helpers';

describe('AI code review: release readiness and templates', () => {
  it('shows the deterministic gates as authoritative and the clamped AI recommendation as advisory', async () => {
    const user = userEvent.setup();
    const ai = fakeAiApiWithReview();
    const qa = fakeQaApi({
      listReleases: vi.fn().mockResolvedValue({
        data: { items: [sampleRelease({ rc_id: 'rc_01', name: 'v1.0' })] },
        pagination: { limit: 50, next_cursor: null },
      }),
    });
    await renderReview(`/ai/review/readiness?project=${PROJECT_ID}&rc=rc_01`, ai, { qa });
    const view = await screen.findByTestId('readiness');
    expect(within(view).getByTestId('gate-status')).toHaveTextContent('Blocked');
    expect(within(view).getByTestId('ai-recommendation')).toHaveTextContent('Do not release');
    expect(within(view).getByText(/which the quality gates do not allow/)).toBeInTheDocument();
    expect(within(view).getByTestId('simulated')).toBeInTheDocument();
    expect(within(view).getByText(/never records an approval/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Run AI readiness analysis' }));
    expect(ai.review.startReadiness).toHaveBeenCalledWith(PROJECT_ID, 'rc_01');
  });

  it('shows no AI analysis until one is requested', async () => {
    const ai = fakeAiApiWithReview({
      getReadiness: vi.fn().mockResolvedValue(sampleReadiness({ ai_advisory: null })),
    });
    const qa = fakeQaApi({
      listReleases: vi
        .fn()
        .mockResolvedValue({ data: { items: [] }, pagination: { limit: 50, next_cursor: null } }),
    });
    await renderReview(`/ai/review/readiness?project=${PROJECT_ID}&rc=rc_01`, ai, { qa });
    expect(await screen.findByText('No AI analysis yet.')).toBeInTheDocument();
  });

  it('lists workflow templates as guidance only', async () => {
    await renderReview('/ai/review/templates', fakeAiApiWithReview());
    const view = await screen.findByTestId('workflow-templates');
    expect(within(view).getAllByTestId('template')).toHaveLength(1);
    expect(within(view).getByText(/never runs a template automatically/)).toBeInTheDocument();
  });
});
