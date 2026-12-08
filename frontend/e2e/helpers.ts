import { expect, type APIRequestContext, type Page } from '@playwright/test';

export const API = 'http://127.0.0.1:8787';
export const PASSWORD = 'CorrectHorse1!x';

export function uniqueEmail(prefix: string) {
  return `${prefix}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
}

export async function registerAndSignIn(page: Page, email: string) {
  await page.goto('/signup');
  await page.getByLabel('Email address').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
  await page.getByLabel('Confirm password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign up' }).click();
  await expect(page).toHaveURL(/\/confirm\?email=/);
  await page.getByLabel('Confirmation code').fill('123456');
  await page.getByRole('button', { name: 'Confirm account' }).click();
  await expect(page).toHaveURL(/\/signin\?confirmed=1/);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page).toHaveURL(/\/dashboard/);
}

export async function createApiKey(page: Page, name: string): Promise<string> {
  await page.getByRole('link', { name: 'API Keys' }).first().click();
  await page.getByLabel('Key name').fill(name);
  await page.getByRole('button', { name: 'Generate API key' }).click();
  const key = (await page.getByTestId('new-api-key').textContent())?.trim() ?? '';
  expect(key).toMatch(/^pml_live_[0-9a-z]{20}_[0-9A-Za-z]{43}$/);
  await page.getByRole('button', { name: 'I have saved this key' }).click();
  return key;
}

export async function report(
  request: APIRequestContext,
  apiKey: string,
  body: unknown,
  headers: Record<string, string> = {},
) {
  return request.post(`${API}/v1/report`, {
    headers: { 'Content-Type': 'application/json', 'X-API-Key': apiKey, ...headers },
    data: body,
  });
}

/** Creates a project through the Projects page and returns its id (the browser stays on the project). */
export async function createProject(page: Page, name: string): Promise<string> {
  await page
    .getByRole('navigation', { name: 'Dashboard' })
    .getByRole('link', { name: 'Projects', exact: true })
    .click();
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByLabel('Project name').fill(name);
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page).toHaveURL(/\/projects\/prj_[0-9a-z]{26}$/);
  return page.url().split('/projects/')[1];
}

/**
 * Dashboard API calls as a signed-in mock user (the same `dev:<userId>:<email>` bearer token the app's
 * mock auth sends; only scripts/local_api.py accepts it). Used to set up data the UI is then checked on.
 */
export function dashboardApi(request: APIRequestContext, email: string) {
  const token = `dev:mock-${email.toLowerCase().replace(/[^a-z0-9]/g, '-')}:${email}`;
  const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
  const call = async (method: 'GET' | 'POST' | 'PATCH' | 'PUT', path: string, data?: unknown) => {
    const res = await request.fetch(`${API}${path}`, { method, headers, data });
    return { status: res.status(), body: await res.json() };
  };
  const ok = async (method: 'POST' | 'PATCH', path: string, data: unknown) => {
    const res = await call(method, path, data);
    expect(res.status, JSON.stringify(res.body)).toBeLessThan(300);
    return res.body.data;
  };
  return {
    get: (path: string) => call('GET', path),
    /** Any call, without asserting success: `{ status, body }` (for checking refusals). */
    send: call,
    post: (path: string, data: unknown) => ok('POST', path, data),
    patch: (path: string, data: unknown) => ok('PATCH', path, data),
  };
}

/** The fake GitHub App's demo installation (scripts/local_api.py); one account can hold it at a time. */
export const DEMO_INSTALLATION = 1001;

/** Releases the shared demo installation so a later spec, or a CI retry, can connect it to another account. */
export async function disconnectDemoInstallation(request: APIRequestContext, email: string) {
  const token = `dev:mock-${email.toLowerCase().replace(/[^a-z0-9]/g, '-')}:${email}`;
  await request.fetch(`${API}/v1/github/installations/${DEMO_INSTALLATION}`, {
    method: 'DELETE',
    headers: { Authorization: `Bearer ${token}` },
  });
}
