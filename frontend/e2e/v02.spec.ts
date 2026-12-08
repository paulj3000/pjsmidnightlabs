import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { createApiKey, disconnectDemoInstallation, registerAndSignIn, report, uniqueEmail } from './helpers';

// v0.2 end to end: projects, the GitHub App connect flow against the offline fake GitHub served by
// scripts/local_api.py, repository tracking and sync, agent git context, correlation and activity.
// No real GitHub or AWS is contacted.
test('project, GitHub connection, agent correlation and activity', async ({ page, request }) => {
  const email = uniqueEmail('v02');
  await registerAndSignIn(page, email);
  try {
    await runV02(page, request);
  } finally {
    // Release the shared demo installation so a CI retry (or a later spec) can connect it again.
    await disconnectDemoInstallation(request, email);
  }
});

async function runV02(page: Page, request: APIRequestContext) {
  const nav = page.getByRole('navigation', { name: 'Dashboard' });
  for (const name of ['Dashboard', 'Projects', 'Agents', 'GitHub', 'Activity', 'Settings']) {
    await expect(nav.getByRole('link', { name, exact: true })).toBeVisible();
  }
  const key = await createApiKey(page, 'Website agents');

  // Create a project.
  await nav.getByRole('link', { name: 'Projects', exact: true }).click();
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByLabel('Project name').fill('Website Relaunch');
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page).toHaveURL(/\/projects\/prj_[0-9a-z]{26}$/);
  const projectId = page.url().split('/projects/')[1];
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Website Relaunch');

  // Connect GitHub through the (fake) App installation page and track a repository.
  await nav.getByRole('link', { name: 'GitHub', exact: true }).click();
  await page.getByRole('link', { name: 'Connect GitHub' }).click();
  await expect(page).toHaveURL(/\/github\/callback\?/);
  await expect(page.getByText(/Connected 1 GitHub installation/)).toBeVisible();
  await page.getByRole('link', { name: 'Go to GitHub settings' }).click();
  await expect(page.getByText('demo-org', { exact: true })).toBeVisible();
  await page.getByRole('checkbox', { name: /demo-org\/web/ }).check();
  await page.getByRole('button', { name: 'Track selected (1)' }).click();
  const tracked = page.getByTestId('tracked-repo');
  await expect(tracked).toHaveCount(1);
  await expect(tracked).toContainText('demo-org/web');
  await expect(tracked).toContainText('Synced');

  // Repository detail and a pull request with its checks.
  await tracked.getByRole('link', { name: 'demo-org/web' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'demo-org/web' })).toBeVisible();
  await page
    .getByRole('navigation', { name: 'Repository sections' })
    .getByRole('link', { name: /Pull requests/ })
    .click();
  await expect(page.getByTestId('pr-row').filter({ hasText: 'Add login' })).toHaveCount(1);
  await page.getByRole('link', { name: /#1 Add login/ }).click();
  await expect(page.getByRole('heading', { name: 'Checks on the head commit' })).toBeVisible();

  // Link the repository to the project.
  await page.goto(`/projects/${projectId}/settings`);
  await page.getByRole('button', { name: 'Link demo-org/web' }).click();
  await expect(page.getByRole('button', { name: 'Unlink demo-org/web' })).toBeVisible();

  // An agent reports its git context; a heartbeat follows.
  const res = await report(request, key, {
    agent: 'Web-Agent-1',
    message: 'Implementing login',
    status: 'working',
    project_id: projectId,
    assignment: 'WEB-12',
    git: { repository: 'demo-org/web', branch: 'feature/login', pull_request: 1 },
  });
  expect(res.status()).toBe(202);
  expect((await report(request, key, { agent: 'Web-Agent-1', event: 'heartbeat' })).status()).toBe(202);

  // Agent detail: reported status, connectivity and GitHub correlation.
  await nav.getByRole('link', { name: 'Agents', exact: true }).click();
  await page.getByTestId('agent-card').filter({ hasText: 'Web-Agent-1' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Web-Agent-1' })).toBeVisible();
  await expect(page.getByText('Reported: working')).toBeVisible();
  const github = page.getByRole('region', { name: 'GitHub', exact: true });
  await expect(github).toContainText('Add login');
  await expect(github).toContainText('feature/login');
  await expect(page.getByTestId('warning').first()).toBeVisible();

  // Project detail shows the agent and pull request.
  await page.goto(`/projects/${projectId}`);
  const sections = page.getByRole('navigation', { name: 'Project sections' });
  await sections.getByRole('link', { name: /Agents/ }).click();
  await expect(page.getByText('Web-Agent-1').first()).toBeVisible();
  await sections.getByRole('link', { name: /Pull Requests/ }).click();
  await expect(page.getByTestId('pr-row').filter({ hasText: 'Add login' })).toHaveCount(1);

  // Activity: project, GitHub and agent events in one timeline, filterable.
  await nav.getByRole('link', { name: 'Activity', exact: true }).click();
  const items = page.getByTestId('activity-item');
  await expect(items.first()).toBeVisible();
  await expect(page.getByLabel('Activity timeline')).toContainText('Website Relaunch');
  await page.getByLabel('Search activity').fill('Web-Agent-1');
  await expect(items.first()).toContainText('Web-Agent-1');
  await expect(page).toHaveURL(/q=Web-Agent-1/);
}
