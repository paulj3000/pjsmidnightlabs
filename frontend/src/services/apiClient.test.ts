import { vi } from 'vitest';
import { ApiClient, ApiError, errorMessage } from './apiClient';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('ApiClient', () => {
  it('sends the bearer token and builds query strings', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(
        jsonResponse(200, { success: true, data: { ok: 1 }, pagination: { limit: 5, next_cursor: 'c' } }),
      );
    const client = new ApiClient('https://api.example.com', async () => 'token-1');
    const result = await client.request('/v1/messages', {
      query: { q: 'hello world', empty: '', none: undefined, limit: 5 },
    });
    expect(result.data).toEqual({ ok: 1 });
    expect(result.pagination?.next_cursor).toBe('c');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://api.example.com/v1/messages?q=hello+world&limit=5');
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer token-1');
    expect(init?.credentials).toBe('omit');
  });

  it('refreshes the session once on 401 and retries', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(401, { message: 'Unauthorized' }))
      .mockResolvedValueOnce(jsonResponse(200, { success: true, data: 'ok' }));
    const tokens = vi.fn(async (force?: boolean) => (force ? 'fresh' : 'stale'));
    const client = new ApiClient('https://api.example.com', tokens);
    expect((await client.request('/v1/account')).data).toBe('ok');
    expect(tokens).toHaveBeenLastCalledWith(true);
    expect((fetchMock.mock.calls[1][1]?.headers as Record<string, string>).Authorization).toBe(
      'Bearer fresh',
    );
  });

  it('signals unauthorized when the session cannot be refreshed', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(401, {}));
    const onUnauthorized = vi.fn();
    const client = new ApiClient('https://api.example.com', async () => 't', onUnauthorized);
    await expect(client.request('/v1/account')).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalled();
  });

  it('maps API error bodies', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(422, {
        success: false,
        error: { code: 'validation_error', message: 'Bad.', details: [{ field: 'name', issue: 'required' }] },
      }),
    );
    const client = new ApiClient('https://api.example.com', async () => 't');
    const error = await client.request('/v1/api-keys', { method: 'POST', body: {} }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe('validation_error');
    expect(errorMessage(error)).toBe('Bad. name: required');
  });

  it('reports network failures', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    const client = new ApiClient('https://api.example.com', async () => 't');
    await expect(client.request('/v1/account')).rejects.toMatchObject({ code: 'network_error' });
  });

  it('refuses to call the API without a session', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    const client = new ApiClient('https://api.example.com', async () => null);
    await expect(client.request('/v1/account')).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
