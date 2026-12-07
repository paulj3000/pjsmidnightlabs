import { vi } from 'vitest';
import { createAiReviewApi } from './aiReviewApi';
import { createServiceClients } from './serviceClients';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('AI Code Review API', () => {
  it('calls the review routes on the AI API', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => jsonResponse(200, { success: true, data: { review_id: 'airev_1' } }));
    const clients = createServiceClients(
      { coreApiUrl: 'https://core.example.com', aiApiUrl: 'https://ai.example.com' },
      async () => 't',
    );
    const review = createAiReviewApi(clients.ai);
    await review.createReview({
      project_id: 'prj_1',
      kind: 'code',
      repository: 'acme/web',
      target: 'commit',
      head_sha: 'b'.repeat(40),
      source: { type: 'github' },
    });
    await review.getReportMarkdown('airev_1');
    await review.updateFinding('airev_1', 'aifnd_1', { status: 'acknowledged' });
    await review.proposeFromFinding('airev_1', 'aifnd_1', 'defect');
    await review.getDashboard('prj_1');
    await review.startReadiness('prj_1', 'rc_1');
    const calls = fetchMock.mock.calls.map(([url, init]) => [String(url), init?.method ?? 'GET', init?.body]);
    expect(calls[0].slice(0, 2)).toEqual(['https://ai.example.com/v1/ai/reviews', 'POST']);
    expect(calls[1][0]).toBe('https://ai.example.com/v1/ai/reviews/airev_1/report?format=markdown');
    expect(calls[2]).toEqual([
      'https://ai.example.com/v1/ai/reviews/airev_1/findings/aifnd_1/status',
      'POST',
      JSON.stringify({ status: 'acknowledged' }),
    ]);
    expect(calls[3][2]).toBe(JSON.stringify({ action: 'defect' }));
    expect(calls[4][0]).toBe('https://ai.example.com/v1/ai/review/dashboard?project_id=prj_1');
    expect(calls[5].slice(0, 2)).toEqual([
      'https://ai.example.com/v1/ai/projects/prj_1/releases/rc_1/readiness',
      'POST',
    ]);
    fetchMock.mockRestore();
  });

  it('rejects every call with ai_not_configured without an AI API', async () => {
    const review = createAiReviewApi(undefined);
    await expect(review.getDashboard()).rejects.toMatchObject({ code: 'ai_not_configured' });
    await expect(review.createReview({} as never)).rejects.toMatchObject({ code: 'ai_not_configured' });
  });
});
