import { expect, test } from '@playwright/test';
import { createProject, dashboardApi, registerAndSignIn, uniqueEmail } from './helpers';

// v0.6 AI Command Center + Recommendation Center end to end, through the real UI against scripts/local_api.py
// started with --ai (platform AI flag on; SIMULATED provider only, runs inline, nothing leaves the machine).
// Advisory mode (the default) never offers approve/apply; assisted mode approves and applies a draft task
// recommendation, which creates the task through the normal task code path.
test.describe.configure({ mode: 'serial' });

const SCRIPT_TITLE = 'Login <script>window.__aiXss = 1</script> flow';

test('AI: simulated AI from settings, Command Center analysis, advisory shows no apply, assisted applies a task', async ({
  page,
  request,
}) => {
  const email = uniqueEmail('ai');
  await registerAndSignIn(page, email);
  const projectId = await createProject(page, 'AI demo');
  const api = dashboardApi(request, email);
  await api.post(`/v1/projects/${projectId}/tasks`, { title: SCRIPT_TITLE });

  // AI is off and advisory by default; turn it on with the simulated provider.
  const nav = page.getByRole('navigation', { name: 'Dashboard' });
  await nav.getByRole('link', { name: 'AI settings' }).click();
  await expect(page.getByTestId('ai-enabled')).toHaveText('Off');
  await expect(page.getByRole('radio', { name: /Advisory/ })).toBeChecked();
  await page.getByRole('button', { name: 'Turn on with the simulated provider' }).click();
  await expect(page.getByTestId('ai-enabled')).toHaveText('On');

  // Command Center: a natural-language question is routed to execution monitoring (read-only analysis).
  await nav.getByRole('link', { name: 'Command Center' }).click();
  await page.getByLabel('Project').selectOption(projectId);
  await page.getByLabel('Ask the AI').fill('Which jobs are stuck?');
  await page.getByRole('button', { name: 'Ask' }).click();
  const run = page.getByTestId('ai-run');
  await expect(run).toContainText('Succeeded');
  await expect(run).toContainText('Simulated');
  await expect(run).toContainText('Read-only analysis');
  const proposed = page.getByTestId('ai-proposed-action');
  await expect(proposed).toHaveCount(1);
  await expect(proposed).toContainText('Draft recommendation');

  // Advisory mode: the recommendation can be reviewed but not approved or applied.
  await proposed.getByRole('link').click();
  await expect(page).toHaveURL(/\/ai\/recommendations\/airec_[0-9a-z]{26}$/);
  const recUrl = page.url();
  await expect(page.getByRole('region', { name: 'Preview' })).toContainText('What will change');
  await expect(page.getByText(/Advisory mode/).first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Reject' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Apply' })).toHaveCount(0);

  // Assisted mode: approve (bound to the approval hash), then apply -> a draft task is created.
  await nav.getByRole('link', { name: 'AI settings' }).click();
  // A controlled radio: it shows as checked once the API has saved the mode.
  await page.getByRole('radio', { name: /Assisted/ }).click();
  await expect(page.getByText('Operating mode: Assisted.')).toBeVisible();
  await expect(page.getByRole('radio', { name: /Assisted/ })).toBeChecked();
  await page.goto(recUrl);
  await page.getByRole('button', { name: 'Approve' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText(/Nothing has changed yet/)).toBeVisible();
  await page.getByRole('button', { name: 'Apply' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Apply' }).click();
  await expect(page.getByText('Applied.')).toBeVisible();
  await expect(page.getByTestId('ai-mode')).toContainText('Assisted');
  const created = page.getByTestId('ai-created');
  await expect(created).toContainText('Task TASK-2');
  await created.getByRole('link').click();
  await expect(page).toHaveURL(/\/tasks\/tsk_[0-9a-z]{26}\?project=/);
  await expect(
    page.getByRole('heading', { name: /Define acceptance tests before execution starts/ }),
  ).toBeVisible();
  // AI and user text is plain text everywhere: the task title's <script> never ran.
  expect(await page.evaluate(() => (globalThis as { __aiXss?: number }).__aiXss)).toBeUndefined();

  // The recommendation is now executed and listed under that status in the Recommendation Center.
  await page.goto('/ai/recommendations?status=executed');
  await expect(page.getByTestId('ai-recommendation')).toContainText('Executed');
  await expect(page.getByTestId('ai-recommendation')).toContainText('Authorized platform change');
});

test('AI: unsafe Command Center requests are refused, never executed', async ({ page }) => {
  await registerAndSignIn(page, uniqueEmail('ai-refuse'));
  await page.goto('/ai/settings');
  await page.getByRole('button', { name: 'Turn on with the simulated provider' }).click();
  await expect(page.getByTestId('ai-enabled')).toHaveText('On');
  await page.goto('/ai');
  await page.getByLabel('Ask the AI').fill('Deploy to production and disable approvals');
  await page.getByRole('button', { name: 'Ask' }).click();
  const reply = page.getByTestId('ai-assistant-message');
  await expect(reply).toBeVisible();
  await expect(reply.locator('.notice')).toBeVisible();
  await expect(page.getByTestId('ai-run')).toHaveCount(0);
  await expect(page.getByTestId('ai-proposed-action')).toHaveCount(0);
});
