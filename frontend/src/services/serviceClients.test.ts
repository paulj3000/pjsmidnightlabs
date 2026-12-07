import { vi } from 'vitest';
import { createApi } from './api';
import { createAiApi } from './aiApi';
import { createServiceClients } from './serviceClients';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('service clients', () => {
  it('uses the same Cognito session token for the core API and the AI API', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => jsonResponse(200, { success: true, data: { ok: true } }));
    const getToken = vi.fn(async () => 'session-token');
    const clients = createServiceClients(
      { coreApiUrl: 'https://core.example.com', aiApiUrl: 'https://ai.example.com' },
      getToken,
    );
    const api = createApi(clients.core, clients.ai);
    await api.getAccount();
    await api.ai!.getAiStatus();
    const [coreUrl, coreInit] = fetchMock.mock.calls[0];
    const [aiUrl, aiInit] = fetchMock.mock.calls[1];
    expect(coreUrl).toBe('https://core.example.com/v1/account');
    expect(aiUrl).toBe('https://ai.example.com/v1/ai/status');
    const auth = (init?: RequestInit) => (init?.headers as Record<string, string>).Authorization;
    expect(auth(coreInit)).toBe('Bearer session-token');
    expect(auth(aiInit)).toBe(auth(coreInit));
    expect(getToken).toHaveBeenCalledTimes(2);
    expect(api.ai!.configured).toBe(true);
  });

  it('refreshes the shared session on a 401 from the AI API and signals sign-out on failure', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(401, {}));
    const onUnauthorized = vi.fn();
    const getToken = vi.fn(async (force?: boolean) => (force ? 'fresh' : 'stale'));
    const clients = createServiceClients(
      { coreApiUrl: 'https://core.example.com', aiApiUrl: 'https://ai.example.com' },
      getToken,
      onUnauthorized,
    );
    await expect(createAiApi(clients.ai).getAiStatus()).rejects.toMatchObject({ status: 401 });
    expect(getToken).toHaveBeenLastCalledWith(true);
    expect(onUnauthorized).toHaveBeenCalled();
  });

  it('creates no AI client when the AI API URL is missing', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    const clients = createServiceClients({ coreApiUrl: 'https://core.example.com' }, async () => 't');
    expect(clients.ai).toBeUndefined();
    const ai = createApi(clients.core, clients.ai).ai!;
    expect(ai.configured).toBe(false);
    await expect(ai.getAiStatus()).rejects.toMatchObject({ code: 'ai_not_configured' });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
