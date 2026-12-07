import { vi } from 'vitest';
import { createAiPmApi } from './aiPmApi';
import { createServiceClients } from './serviceClients';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('AI Project Manager API', () => {
  it('starts runs and reads/writes the report schedule on the AI API', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => jsonResponse(200, { success: true, data: { run_id: 'airun_1' } }));
    const clients = createServiceClients(
      { coreApiUrl: 'https://core.example.com', aiApiUrl: 'https://ai.example.com' },
      async () => 't',
    );
    const pm = createAiPmApi(clients.ai);
    await pm.startRun('pm.risks', { focus: 'x' }, 'prj_1');
    await pm.listRuns({ feature: 'pm.report', limit: 5 });
    await pm.getReportSchedule();
    await pm.putReportSchedule({ enabled: false, version: 2 });
    const calls = fetchMock.mock.calls.map(([url, init]) => [String(url), init?.method ?? 'GET', init?.body]);
    expect(calls[0]).toEqual([
      'https://ai.example.com/v1/ai/runs',
      'POST',
      JSON.stringify({ feature: 'pm.risks', input: { focus: 'x' }, project_id: 'prj_1' }),
    ]);
    expect(calls[1][0]).toBe('https://ai.example.com/v1/ai/runs?feature=pm.report&limit=5');
    expect(calls[2].slice(0, 2)).toEqual(['https://ai.example.com/v1/ai/pm/report-schedule', 'GET']);
    expect(calls[3]).toEqual([
      'https://ai.example.com/v1/ai/pm/report-schedule',
      'PUT',
      JSON.stringify({ enabled: false, version: 2 }),
    ]);
  });

  it('rejects every call with ai_not_configured without an AI API', async () => {
    const pm = createAiPmApi(undefined);
    await expect(pm.startRun('pm.risks', {})).rejects.toMatchObject({ code: 'ai_not_configured' });
    await expect(pm.getReportSchedule()).rejects.toMatchObject({ code: 'ai_not_configured' });
  });
});
