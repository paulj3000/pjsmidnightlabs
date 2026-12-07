import { vi } from 'vitest';
import { createAiQaApi } from './aiQaApi';
import { createServiceClients } from './serviceClients';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('AI QA API', () => {
  it('reads/writes the QA settings and reads the dashboard on the AI API', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => jsonResponse(200, { success: true, data: {} }));
    const clients = createServiceClients(
      { coreApiUrl: 'https://core.example.com', aiApiUrl: 'https://ai.example.com' },
      async () => 't',
    );
    const qa = createAiQaApi(clients.ai);
    await qa.getSettings();
    await qa.putSettings({ visual_qa_enabled: true, version: 1 });
    await qa.getDashboard('prj 1');
    const calls = fetchMock.mock.calls.map(([url, init]) => [String(url), init?.method ?? 'GET', init?.body]);
    expect(calls[0].slice(0, 2)).toEqual(['https://ai.example.com/v1/ai/qa/settings', 'GET']);
    expect(calls[1]).toEqual([
      'https://ai.example.com/v1/ai/qa/settings',
      'PUT',
      JSON.stringify({ visual_qa_enabled: true, version: 1 }),
    ]);
    expect(calls[2][0]).toBe('https://ai.example.com/v1/ai/qa/projects/prj%201/dashboard');
  });

  it('rejects every call with ai_not_configured without an AI API', async () => {
    const qa = createAiQaApi(undefined);
    await expect(qa.getSettings()).rejects.toMatchObject({ code: 'ai_not_configured' });
    await expect(qa.getDashboard('p')).rejects.toMatchObject({ code: 'ai_not_configured' });
  });
});
