import { screen } from '@testing-library/react';
import { expect } from 'vitest';
import type { AiApi } from '../../../../../services/aiApi';
import { fakeApi, renderApp, signedInMockAuth } from '../../../../../test/utils';

export async function renderPm(path: string, ai: AiApi | undefined) {
  const api = fakeApi(ai ? { ai } : {});
  renderApp(path, { auth: await signedInMockAuth(), api });
  return api;
}

/** AI text is rendered as text: no element is created from markup in it. */
export function expectNoInjectedMarkup() {
  expect(document.querySelector('img[src="x"], [onerror]')).toBeNull();
  expect(document.querySelector('a[href="https://evil.example"]')).toBeNull();
  expect(screen.getAllByText(/<img src=x onerror=/).length).toBeGreaterThan(0);
}
