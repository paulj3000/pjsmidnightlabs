import type { ApiErrorBody, Pagination } from '../types/api';

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: { field: string; issue: string }[],
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface ApiResult<T> {
  data: T;
  pagination?: Pagination;
}

export type TokenProvider = (forceRefresh?: boolean) => Promise<string | null>;

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  query?: Record<string, string | number | undefined | null>;
  body?: unknown;
  signal?: AbortSignal;
}

export class ApiClient {
  constructor(
    private baseUrl: string,
    private getToken: TokenProvider,
    private onUnauthorized?: () => void,
    private timeoutMs = 25_000,
  ) {}

  buildUrl(path: string, query?: RequestOptions['query']): string {
    const url = new URL(this.baseUrl + path);
    for (const [key, value] of Object.entries(query ?? {})) {
      if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, String(value));
    }
    return url.toString();
  }

  async request<T>(path: string, options: RequestOptions = {}, retried = false): Promise<ApiResult<T>> {
    const token = await this.getToken(retried);
    if (!token) {
      this.onUnauthorized?.();
      throw new ApiError(401, 'unauthorized', 'Your session has ended. Please sign in again.');
    }
    const timeout = AbortSignal.timeout(this.timeoutMs);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
    let response: Response;
    try {
      response = await fetch(this.buildUrl(path, options.query), {
        method: options.method ?? 'GET',
        headers: {
          Authorization: `Bearer ${token}`,
          ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
        signal,
        cache: 'no-store',
        credentials: 'omit',
      });
    } catch (error) {
      if ((error as Error).name === 'AbortError' && options.signal?.aborted) throw error;
      if ((error as Error).name === 'TimeoutError') {
        throw new ApiError(0, 'timeout', 'The request timed out. Check your connection.');
      }
      throw new ApiError(0, 'network_error', 'Unable to reach the Pjs Midnight Labs API.');
    }

    if (response.status === 401 && !retried) {
      // The access token may have just expired: refresh once and retry.
      return this.request<T>(path, options, true);
    }
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) {
      const body = payload as ApiErrorBody | null;
      if (response.status === 401) this.onUnauthorized?.();
      throw new ApiError(
        response.status,
        body?.error?.code ?? 'http_error',
        body?.error?.message ??
          (response.status === 401 ? 'Unauthorized' : `Request failed (${response.status}).`),
        body?.error?.details,
      );
    }
    const ok = payload as { data: T; pagination?: Pagination };
    return { data: ok.data, pagination: ok.pagination };
  }
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.details?.length) {
      return `${error.message} ${error.details.map((d) => `${d.field}: ${d.issue}`).join('; ')}`;
    }
    return error.message;
  }
  if (error instanceof Error) return error.message;
  return 'Unexpected error.';
}
