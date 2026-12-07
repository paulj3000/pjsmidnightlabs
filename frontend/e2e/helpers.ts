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
