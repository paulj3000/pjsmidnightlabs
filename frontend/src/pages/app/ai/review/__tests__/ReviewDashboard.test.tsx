import { screen, within } from '@testing-library/react';
import { fakeAiApiWithReview, sampleReview } from '../../../../../test/aiReviewFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { renderReview } from './helpers';

describe('AI code review: dashboard', () => {
  it('shows counts, critical findings as plain text, history with the Simulated label and the off defaults', async () => {
    const ai = fakeAiApiWithReview();
    await renderReview('/ai/review', ai);
    const view = await screen.findByTestId('review-dashboard');
    expect(await within(view).findByTestId('count-critical')).toHaveTextContent('1');
    expect(within(view).getByTestId('count-stale')).toHaveTextContent('1');
    expect(within(view).getByTestId('count-invalid')).toHaveTextContent('1');
    expect(within(view).getByText(/Automatic reviews: off/)).toBeInTheDocument();
    expect(within(view).getByText(/Posting to GitHub: disabled/)).toBeInTheDocument();
    // AI text is rendered as text: no element is created from markup in it.
    expect(document.querySelector('img[src="x"], [onerror]')).toBeNull();
    expect(document.querySelector('a[href="https://evil.example"]')).toBeNull();
    expect(within(view).getByText(/<img src=x onerror=/)).toBeInTheDocument();
    const history = within(view).getAllByTestId('history-review');
    expect(within(history[0]).getByTestId('simulated')).toHaveTextContent('Simulated');
    expect(ai.review.getDashboard).toHaveBeenCalledWith(undefined, expect.anything());
  });

  it('explains when the AI API is not configured', async () => {
    await renderReview('/ai/review', fakeAiApiWithReview({}, false));
    expect(await screen.findByText('AI is not configured for this site')).toBeInTheDocument();
  });

  it('lists reviews and requests a new review from a supplied diff', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    const ai = fakeAiApiWithReview({
      createReview: vi.fn().mockResolvedValue(sampleReview()),
    });
    await renderReview('/ai/review/reviews', ai);
    expect(await screen.findAllByTestId('review-row')).toHaveLength(1);
    const form = screen.getByRole('form', { name: 'Request a review' });
    await within(form).findByRole('option', { name: 'Learning Adventure Island' });
    await user.selectOptions(within(form).getByLabelText('Project'), PROJECT_ID);
    await user.type(within(form).getByLabelText('Repository (owner/name)'), 'acme/web');
    await user.type(within(form).getByLabelText('Pull request number'), '1');
    await user.type(within(form).getByLabelText('Head commit SHA'), 'b'.repeat(40));
    await user.type(within(form).getByLabelText('Unified diff'), 'diff --git a/x b/x');
    await user.click(within(form).getByRole('button', { name: 'Request review' }));
    expect(ai.review.createReview).toHaveBeenCalledWith(
      expect.objectContaining({
        project_id: PROJECT_ID,
        kind: 'code',
        repository: 'acme/web',
        target: 'pull_request',
        pull_number: 1,
        head_sha: 'b'.repeat(40),
        source: { type: 'supplied', diff: 'diff --git a/x b/x' },
      }),
    );
    expect(await screen.findByTestId('review-detail')).toBeInTheDocument();
  });

  it('rejects a short commit SHA before calling the API', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    const ai = fakeAiApiWithReview();
    await renderReview('/ai/review/reviews', ai);
    const form = await screen.findByRole('form', { name: 'Request a review' });
    await within(form).findByRole('option', { name: 'Learning Adventure Island' });
    await user.selectOptions(within(form).getByLabelText('Project'), PROJECT_ID);
    await user.type(within(form).getByLabelText('Repository (owner/name)'), 'acme/web');
    await user.type(within(form).getByLabelText('Pull request number'), '1');
    await user.type(within(form).getByLabelText('Head commit SHA'), 'abc123');
    await user.click(within(form).getByRole('button', { name: 'Request review' }));
    expect(await within(form).findByText(/full 40-character SHA/)).toBeInTheDocument();
    expect(ai.review.createReview).not.toHaveBeenCalled();
  });
});
