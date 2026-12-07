import { expect, test } from '@playwright/test';
import { createApiKey, registerAndSignIn, report, uniqueEmail } from './helpers';

test('register, create a key, report, and drill into agent messages', async ({ page, request }) => {
  await registerAndSignIn(page, uniqueEmail('owner'));
  await expect(page.getByText('No agents yet')).toBeVisible();

  const key = await createApiKey(page, 'Learning Adventure Island Orchestrator');
  await expect(page.getByRole('table')).toContainText('Learning Adventure Island Orchestrator');

  const minimal = await report(request, key, { agent: 'LAI-15', message: 'Agent started' });
  expect(minimal.status()).toBe(202);
  expect(await minimal.json()).toMatchObject({ success: true, status: 'accepted' });

  const withData = await report(request, key, {
    agent: 'LAI-15',
    message: 'Platforming QA completed',
    data: {
      project: 'Learning Adventure Island',
      ticket: 'LAI-JMP-06',
      status: 'released',
      steps: 107,
      refused: 2,
      turns: 61,
      outcome: 'success',
      details: { levels: ['1-1', '1-2'], flaky: null, passed: true },
    },
  });
  expect(withData.status()).toBe(202);
  expect(
    (
      await report(request, key, {
        agent: 'Stocks-03',
        message: 'Paper trading analysis completed',
        data: { symbols_analyzed: 150, candidates: 12 },
      })
    ).status(),
  ).toBe(202);

  await page.getByRole('link', { name: 'Dashboard' }).first().click();
  const summary = page.getByRole('region', { name: 'Summary' });
  await expect(summary).toContainText('Total agents');
  await expect(summary.getByTestId('stat').first()).toContainText('2');
  const table = page.getByRole('table');
  await expect(table).toContainText('LAI-15');
  await expect(table).toContainText('Stocks-03');
  await expect(table).toContainText('released');

  await page.getByRole('link', { name: 'Agents' }).first().click();
  await page.getByLabel('Search by agent name').fill('LAI');
  await expect(page.getByTestId('agent-card')).toHaveCount(1);
  await page.getByTestId('agent-card').filter({ hasText: 'LAI-15' }).click();

  await expect(page.getByRole('heading', { name: 'LAI-15' })).toBeVisible();
  const cards = page.getByTestId('message-card');
  await expect(cards).toHaveCount(2);
  const latest = cards.first();
  await expect(latest).toContainText('Platforming QA completed');
  await expect(latest).toContainText('Ticket');
  await expect(latest).toContainText('LAI-JMP-06');
  await expect(latest).toContainText('Steps');
  await expect(latest).toContainText('107');
  await latest.getByRole('button', { name: 'Raw JSON' }).click();
  await expect(latest.locator('pre')).toContainText('"ticket": "LAI-JMP-06"');

  await page.getByRole('link', { name: 'Messages' }).first().click();
  await expect(page.getByTestId('message-card')).toHaveCount(3);
  await page.getByLabel('Search message text').fill('paper trading');
  await expect(page.getByTestId('search-scope')).toContainText('entire message history');
  await expect(page.getByTestId('message-card')).toHaveCount(1);
});

test('rejects invalid requests and revoked keys', async ({ page, request }) => {
  await registerAndSignIn(page, uniqueEmail('revoker'));
  const key = await createApiKey(page, 'GitHub CI Pipeline');

  expect((await report(request, 'pml_live_bad', { agent: 'a', message: 'm' })).status()).toBe(401);
  expect((await report(request, key, { agent: 'a' })).status()).toBe(422);
  expect((await report(request, key, { agent: 'a', message: 'm', account_id: 'acct_x' })).status()).toBe(422);
  expect((await report(request, key, { agent: 'a', message: 'x'.repeat(40000) })).status()).toBe(413);

  const first = await report(
    request,
    key,
    { agent: 'CI', message: 'build 1' },
    { 'Idempotency-Key': 'build-1' },
  );
  const retry = await report(
    request,
    key,
    { agent: 'CI', message: 'build 1' },
    { 'Idempotency-Key': 'build-1' },
  );
  expect((await retry.json()).message_id).toBe((await first.json()).message_id);

  const row = page.getByRole('row', { name: /GitHub CI Pipeline/ });
  await row.getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('button', { name: 'Revoke key' }).click();
  await expect(page.getByText('No API keys yet')).toBeVisible();

  const revoked = await report(request, key, { agent: 'CI', message: 'after revoke' });
  expect(revoked.status()).toBe(401);
  expect((await revoked.json()).error.code).toBe('api_key_revoked');

  await page.getByRole('link', { name: 'Agents' }).first().click();
  await page.getByTestId('agent-card').filter({ hasText: 'CI' }).click();
  await expect(page.getByTestId('message-card')).toHaveCount(1);
});

test('accounts are isolated from each other', async ({ browser, request }) => {
  const a = await browser.newPage();
  await registerAndSignIn(a, uniqueEmail('alice'));
  const keyA = await createApiKey(a, 'Alice key');
  expect((await report(request, keyA, { agent: 'Alice-Secret-Agent', message: 'classified' })).status()).toBe(
    202,
  );

  const b = await (await browser.newContext()).newPage();
  await registerAndSignIn(b, uniqueEmail('bob'));
  await expect(b.getByText('No agents yet')).toBeVisible();
  await b.goto('/messages');
  await expect(b.getByText('No messages yet')).toBeVisible();
  await expect(b.locator('body')).not.toContainText('Alice-Secret-Agent');
});

test('submitted HTML is displayed as text, never executed', async ({ page, request }) => {
  let dialogFired = false;
  page.on('dialog', async (d) => {
    dialogFired = true;
    await d.dismiss();
  });
  await registerAndSignIn(page, uniqueEmail('xss'));
  const key = await createApiKey(page, 'XSS probe');
  const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  expect(
    (await report(request, key, { agent: 'Probe', message: payload, data: { html: payload } })).status(),
  ).toBe(202);
  await page.goto('/messages');
  const card = page.getByTestId('message-card').first();
  await expect(card).toContainText('<script>alert(2)</script>');
  await expect(card.locator('img')).toHaveCount(0);
  expect(dialogFired).toBe(false);
});

test('monitoring pages refresh automatically every 60 seconds', async ({ page, request }) => {
  await page.clock.install();
  await registerAndSignIn(page, uniqueEmail('refresh'));
  const key = await createApiKey(page, 'Refresh probe');
  await page.getByRole('link', { name: 'Agents' }).first().click();
  await page.getByLabel('Filter by project').waitFor();
  await expect(page.getByText('No agents yet')).toBeVisible();
  await page.getByLabel('Search by agent name').fill('Auto');
  // The search box is bound to the URL: let each change land before the next (a same-frame double edit races).
  await expect(page).toHaveURL(/[?&]q=Auto/);
  await page.getByLabel('Search by agent name').fill('');
  await expect(page).not.toHaveURL(/[?&]q=/);
  // Let the re-fetch triggered by clearing the search finish before reporting, so only the timer can reveal the agent.
  await expect(page.getByText('No agents yet')).toBeVisible();
  await page.waitForLoadState('networkidle');

  expect((await report(request, key, { agent: 'Auto-Refresh-Agent', message: 'hello' })).status()).toBe(202);
  await expect(page.getByText('No agents yet')).toBeVisible();
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId('agent-card').filter({ hasText: 'Auto-Refresh-Agent' })).toBeVisible();
  await expect(page.getByTestId('refresh-status')).not.toContainText('Updated');
  await expect(page.getByRole('button', { name: 'Refresh now' })).toHaveCount(0);
});
