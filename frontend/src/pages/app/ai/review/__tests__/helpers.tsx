import type { AiApi } from '../../../../../services/aiApi';
import type { PmlApi } from '../../../../../services/api';
import { fakeApi, renderApp, signedInMockAuth } from '../../../../../test/utils';

export async function renderReview(path: string, ai: AiApi | undefined, extra: Partial<PmlApi> = {}) {
  const api = fakeApi({ ...(ai ? { ai } : {}), ...extra });
  renderApp(path, { auth: await signedInMockAuth(), api });
  return api;
}
