import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  FINDING_ID,
  HEAD,
  INJECTED,
  REVIEW_ID,
  fakeAiApiWithReview,
  sampleFinding,
  sampleReview,
} from '../../../../../test/aiReviewFixtures';
import { renderReview } from './helpers';

const path = `/ai/review/reviews/${REVIEW_ID}`;

describe('AI code review: review detail', () => {
  it('shows the exact SHA, labels, verified references and code evidence as text', async () => {
    const review = sampleReview({ findings: [sampleFinding({ title: INJECTED })] });
    await renderReview(path, fakeAiApiWithReview({ getReview: vi.fn().mockResolvedValue(review) }));
    const view = await screen.findByTestId('review-detail');
    expect(within(view).getByTestId('reviewed-sha')).toHaveTextContent(HEAD);
    expect(within(view).getAllByTestId('simulated').length).toBeGreaterThan(0);
    expect(within(view).getByTestId('advisory')).toHaveTextContent('advisory');
    expect(within(view).getByText(/Reviewed from a supplied diff/)).toBeInTheDocument();
    const finding = within(view).getByTestId('review-finding');
    expect(within(finding).getByTestId('reference-verified')).toHaveTextContent('app/auth.py:12-13');
    expect(within(finding).getByTestId('code')).toHaveTextContent('if account is None:');
    expect(document.querySelector('img[src="x"], [onerror]')).toBeNull();
    expect(document.querySelector('a[href="https://evil.example"]')).toBeNull();
  });

  it('flags references that are not in the snapshot instead of showing them as valid', async () => {
    const bad = sampleFinding({
      file_path: null,
      line_start: null,
      line_end: null,
      location_verified: false,
      code_evidence: [],
      reference: { status: 'unknown_file', file_ref: 'file:f099', line_start: 400, line_end: 420 },
    });
    const review = sampleReview({ findings: [bad], references: { verified: 0, unknown_file: 1 } });
    await renderReview(path, fakeAiApiWithReview({ getReview: vi.fn().mockResolvedValue(review) }));
    const finding = await screen.findByTestId('review-finding');
    expect(within(finding).getByTestId('reference-invalid')).toHaveTextContent(/Unverified reference/);
    expect(within(finding).queryByTestId('reference-verified')).toBeNull();
    expect(within(finding).queryByRole('button', { name: 'Show source context' })).toBeNull();
    expect(screen.getByText(/cite locations that are not in the reviewed snapshot/)).toBeInTheDocument();
  });

  it('warns when the review is out of date', async () => {
    const review = sampleReview({
      staleness: {
        stale: true,
        reason: 'The pull request head is now eeeeeeeeeeee.',
        current_head_sha: 'e'.repeat(40),
      },
    });
    await renderReview(path, fakeAiApiWithReview({ getReview: vi.fn().mockResolvedValue(review) }));
    expect(await screen.findByText(/Out of date: The pull request head is now/)).toBeInTheDocument();
  });

  it('proposes corrective work as a pending recommendation and changes status with a reason', async () => {
    const user = userEvent.setup();
    const ai = fakeAiApiWithReview();
    await renderReview(path, ai);
    const finding = await screen.findByTestId('review-finding');
    await user.click(within(finding).getByRole('button', { name: 'Propose corrective task' }));
    expect(ai.review.proposeFromFinding).toHaveBeenCalledWith(REVIEW_ID, FINDING_ID, 'corrective_task');
    expect(
      await within(finding).findByText(/changes nothing until an owner approves it/),
    ).toBeInTheDocument();
    await user.selectOptions(within(finding).getByLabelText('Finding status'), 'dismissed');
    await user.type(within(finding).getByLabelText('Reason'), 'False positive');
    await user.click(within(finding).getByRole('button', { name: 'Save status' }));
    expect(ai.review.updateFinding).toHaveBeenCalledWith(REVIEW_ID, FINDING_ID, {
      status: 'dismissed',
      reason: 'False positive',
      expected_version: 1,
    });
  });

  it('loads the source context, the report and the verification ledger on request', async () => {
    const user = userEvent.setup();
    const ai = fakeAiApiWithReview({
      getFindingSource: vi.fn().mockResolvedValue({
        available: true,
        file_path: 'app/auth.py',
        sha: HEAD,
        lines: [{ line: 10, text: 'def login(user, password):', changed: false }],
      }),
    });
    await renderReview(path, ai);
    const finding = await screen.findByTestId('review-finding');
    await user.click(within(finding).getByRole('button', { name: 'Show source context' }));
    expect(await within(finding).findByTestId('source-context')).toHaveTextContent('def login');
    await user.click(screen.getByRole('button', { name: 'Show report' }));
    expect(await screen.findByTestId('report')).toHaveTextContent('**Simulated**');
    await user.click(screen.getByRole('button', { name: 'Show verification status' }));
    const ledger = await screen.findByTestId('verification');
    expect(within(ledger).getByText(/Not independently verified/)).toBeInTheDocument();
  });

  it('shows a failed review with its error', async () => {
    const review = sampleReview({
      status: 'failed',
      findings: [],
      error: { code: 'ai_output_invalid', message: 'The output cited data outside the context.' },
    });
    await renderReview(path, fakeAiApiWithReview({ getReview: vi.fn().mockResolvedValue(review) }));
    expect(await screen.findByText('The review failed')).toBeInTheDocument();
    expect(screen.getByText(/ai_output_invalid/)).toBeInTheDocument();
  });
});
