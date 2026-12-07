/**
 * One ApiClient per backend service (v0.5.2). Every client shares the same Cognito token provider and
 * unauthorized handler, so a single sign-in session authenticates the core API and the AI API.
 */
import type { ServiceConfig } from '../config/services';
import { ApiClient, type TokenProvider } from './apiClient';

export interface ServiceClients {
  core: ApiClient;
  /** Absent when no AI API URL is configured. */
  ai?: ApiClient;
}

export function createServiceClients(
  services: Pick<ServiceConfig, 'coreApiUrl' | 'aiApiUrl'>,
  getToken: TokenProvider,
  onUnauthorized?: () => void,
): ServiceClients {
  return {
    core: new ApiClient(services.coreApiUrl, getToken, onUnauthorized),
    ...(services.aiApiUrl ? { ai: new ApiClient(services.aiApiUrl, getToken, onUnauthorized) } : {}),
  };
}
